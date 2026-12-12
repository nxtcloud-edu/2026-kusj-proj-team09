# EC2 백엔드 환경 설치와 검증 (#9, #13, #38)

2026-12-12 기존 i-024cd28c383781dac에 환경 파일과 공식 us-east-1 RDS CA를 설치했다. AWS CLI 호출 주체는 kusj-dl-18이었다. 서비스는 설치 전후 모두 비활성이었고 nginx는 실행 중이었다.

## 새 개발자 설치 절차

Windows PowerShell 5.1, 로컬 Python 3, AWS CLI, OpenSSH 및 기존 팀 키를 사용한다. 팀에서 검증한 SSH 호스트 키가 known_hosts에 등록되어 있어야 한다. 저장소 루트에서 실행하며 첫 명령의 경로는 운영자가 제공한 파일로 바꾼다. 입력은 DB_HOST, DB_USER, DB_PASSWORD, DB_NAME을 각각 한 줄에 따옴표 없는 원본 값으로 정의한다.

```powershell
powershell -NoProfile -File infra/ec2/new-team-env.ps1 -SourceEnv C:\private\team-db.env
powershell -NoProfile -File infra/scripts/push-backend-env.ps1 -InstanceId i-024cd28c383781dac
```

생성기는 현재 Windows 사용자만 접근하는 ACL로 %USERPROFILE%\.kusj\backend.env를 만든다. 같은 이름의 파일이 있으면 중단한다. DATABASE_URL에는 사용자와 비밀번호를 각각 퍼센트 인코딩하고 스키마 db_18을 지정한다. DB_SSL_CA로 CA 경로를 전달한다. 여섯 변수의 이름과 공개 설정은 [환경 파일 예시](../ec2/backend.env.example)에 있다.

설치기는 SSH 표준 입력으로 환경 파일을 전달한다. EC2가 HTTPS로 내려받은 [AWS 지역 CA](https://truststore.pki.rds.amazonaws.com/us-east-1/us-east-1-bundle.pem)를 함께 설치한다. 기존 /etc/kusj(root:kusj 750)에서 두 파일의 내용을 먼저 비교하며 다른 파일이 있으면 중단한다. CA와 환경 파일을 각각 root:kusj 640으로 게시한다.

## 읽기 전용 재검증

```powershell
$dns = aws ec2 describe-instances --region us-east-1 --instance-ids i-024cd28c383781dac --query 'Reservations[0].Instances[0].PublicDnsName' --output text
Get-Content -Raw -Encoding UTF8 infra/ec2/verify-team-db.py | ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -i "$env:USERPROFILE/.ssh/kusj-dl-18-key.pem" "ec2-user@$dns" 'sudo -n -u kusj /usr/bin/python3.12 -'
```

클라이언트 인증 정보는 권한 0600인 Linux 메모리 파일을 통해 전달한다. [DB 검증 결과](5-shared-mysql.md)에 TLS, UTC, 계정 권한과 테이블 열을 기록했다.

| 항목 | 관측 결과 |
| --- | --- |
| 파일 | 서비스 사용자는 읽기만 가능하고 ec2-user는 일반 권한으로 읽을 수 없다. 로컬 파일 ACL은 현재 사용자만 허용한다. |
| CA SHA-256 | b1711d12bae51838581281e23b6cb97b1074016873b4dafc80ed14002462dd77 |
| Python | 기본 python3은 3.9.25. 배포 스크립트가 우선 선택하는 /usr/bin/python3.12는 3.12.13이며 venv 모듈이 있다. |
| EC2 보안 | IMDSv2 필수, 활성 swap 없음. 루트 EBS 암호화 꺼짐. 인바운드는 IPv4 TCP 80 전체 공개 및 TCP 22 단일 /32였다. |
| systemd | User/Group=kusj, PrivateTmp=yes, ProtectHome=yes, ProtectSystem=strict, NoNewPrivileges=yes. |
| nginx | 설정 검사 통과. 접근 로그는 IP·시간·메서드·경로·상태·응답 크기·소요 시간을 기록한다. 본문·쿼리·헤더는 접근 로그 형식에서 제외한다. 오류 로그 crit, API 요청/응답 버퍼링 off, proxy_max_temp_file_size 0. |
| AWS 연동 | 서비스 사용자에게 SafeRole-kusj-dl-18이 적용됐다. kusj-dl-18-detect-worker 호출 권한 DryRun은 204였다. kusj-dl-18-results는 us-east-1, 퍼블릭 액세스 차단 네 항목 활성, 기본 암호화 AES256이었다. |

이후 앱을 배포하고 Gateway의 /health 응답에서 db_connected=true를 확인했다. [실제 환경 검증 결과](../../docs/qa/deployed.md)
