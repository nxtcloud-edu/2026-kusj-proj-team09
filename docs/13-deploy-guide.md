# 13. 수정한 코드 재배포하기

모든 명령은 **저장소 루트**(`infra/`, `frontend/`가 보이는 폴더)의 Windows PowerShell에서 실행합니다. 기존 팀 환경은 AWS `us-east-1`을 사용합니다. 새 개발 PC이거나 서버 환경 변수를 바꾸는 경우 아래의 **처음 준비할 때**를 먼저 확인하세요.

## 코드 수정 후 재배포

[팀 배포 검증 결과](qa/deployed.md) · [브라우저 테스트](qa/README.md) · [발표 자료](qa/presentation.html)

배포 대상은 현재 작업 폴더의 파일입니다. 먼저 `git status -sb`로 브랜치와 변경 파일을 확인하세요. 프론트에 새 파일을 추가했다면 `infra/scripts/deploy-frontend.ps1`의 `$assets` 목록도 확인하세요. `.\infra\scripts\deploy-frontend.ps1 -WhatIf`는 AWS 호출 없이 ZIP을 검사합니다. 통합 스크립트의 `-WhatIf`는 실행 계획을 보여 줍니다.

아래에서 수정한 대상의 **한 줄만** 실행합니다. 각 명령 끝에 `-WhatIf`를 붙이면 빌드·업로드·재시작 전에 실행 계획을 볼 수 있습니다.

```powershell
# frontend/ 수정 → Amplify
.\infra\scripts\deploy.ps1 -Target frontend

# ec2-backend/ 수정 → EC2에 복사하고 kusj-backend 재시작
.\infra\scripts\deploy.ps1 -Target backend

# lambda-worker/ 코드·모델·의존성 수정 → 새 ARM64 zip 빌드 후 함수 갱신
.\infra\scripts\deploy.ps1 -Target lambda -BuildLambda

# 세 구성 요소를 함께 배포 → Lambda, 백엔드, 프론트 순서
.\infra\scripts\deploy.ps1 -Target all -BuildLambda
```

```powershell
# 전체 배포 미리 보기
.\infra\scripts\deploy.ps1 -Target all -BuildLambda -WhatIf
```

Lambda 빌드에는 루트 `.venv`와 `lambda-worker/models/`의 NER·얼굴·OCR 모델이 필요합니다. 이미 검증한 zip을 올리려면 `-BuildLambda` 대신 `-ZipPath <zip경로>`를 사용하세요. 전체 배포 도중 실패하면 앞에서 완료한 단계는 그대로 적용됩니다. [Lambda 빌드 준비](../lambda-worker/README.md)

## 배포 결과 확인

```powershell
.\infra\scripts\status.ps1
Invoke-RestMethod 'https://mgzull8te6.execute-api.us-east-1.amazonaws.com/health'
```

- **백엔드(#38)**는 API Gateway의 `/health`가 HTTP 200이고 본문에 `{"status":"ok","db_connected":true}`가 있어야 합니다. `"stub":true`는 Nginx의 임시 응답입니다. `db_connected:false`는 FastAPI가 DB에 연결하지 못한 상태입니다.
- **프론트**는 Amplify 사이트를 새로 고침하고 변경한 화면과 API 요청을 확인합니다. 브라우저 개발자 도구의 Network 탭에서 API 요청 주소가 `frontend/config.js`의 Gateway 주소와 `/api/v1`을 사용하는지 확인하세요. [운영 프론트](https://main.dnll8yggcu2wb.amplifyapp.com)
- **Lambda**는 상태 출력에서 `kusj-dl-18-detect-worker`의 코드 해시를 배포한 zip과 대조하고, 프론트에서 합성 테스트 파일 한 건으로 탐지 결과를 확인합니다.

## 처음 준비할 때

1. **개발 PC**에 Windows PowerShell 5.1 이상, `aws login`을 지원하는 AWS CLI v2, Python, OpenSSH(`ssh`, `scp`), `tar`, `curl.exe`를 준비합니다. 스크립트 실행 정책 오류가 나면 현재 PowerShell 세션에만 `Set-ExecutionPolicy -Scope Process Bypass`를 적용합니다.
2. **AWS 로그인**은 아래 명령으로 브라우저에서 팀 계정 인증을 마칩니다. 두 번째 명령으로 배포 계정을 확인합니다. 세션이 만료되면 다시 로그인하세요.

   ```powershell
   aws login --region us-east-1
   aws sts get-caller-identity --region us-east-1 --query Arn --output text
   ```

3. **SSH**는 팀에서 전달받은 개인 키를 `$env:USERPROFILE\.ssh\kusj-dl-18-key.pem`에 두고 현재 사용자만 읽도록 설정합니다. `status.ps1`에서 EC2가 `running`인지 확인한 뒤 출력된 public DNS로 접속을 점검합니다. 백엔드를 포함한 드라이런도 키와 EC2 조회 권한이 필요할 수 있습니다.

   ```powershell
   $key = "$env:USERPROFILE\.ssh\kusj-dl-18-key.pem"
   icacls $key /inheritance:r
   icacls $key /grant:r "$($env:USERNAME):(R)"
   $ec2Dns = Read-Host 'status.ps1에 표시된 EC2 public DNS'
   ssh -i $key "ec2-user@$ec2Dns" 'systemctl is-active kusj-backend'
   ```

### 공유 MySQL과 서버 환경 파일 (#5 · #9)

기존 팀 EC2에는 DB 환경 파일과 RDS CA가 설치되어 있고 서비스 계정의 TLS 접속도 검증했습니다. **코드만 재배포할 때는 위의 대상별 명령만 실행하세요.** 새 개발 PC에서도 기존 서버를 재배포하는 데에는 환경 파일 생성이나 업로드가 필요하지 않습니다. [공유 DB 검증 기록](../infra/docs/5-shared-mysql.md)

서버 환경을 처음 설치하는 경우에는 저장소 루트의 비공개 `.env`에 아래 네 항목을 준비합니다. `DB_HOST`는 팀의 `us-east-1` RDS DNS 이름이고, DB 이름은 `db_18`입니다. 각 값을 한 줄에 따옴표나 URL 인코딩 없이 입력합니다. 실제 값은 Git, 명령행, 이슈 및 로그에서 제외합니다.

```dotenv
DB_HOST=<공유 RDS 엔드포인트 DNS>
DB_USER=<팀 DB 사용자>
DB_PASSWORD=<팀 DB 비밀번호>
DB_NAME=db_18
```

팀이 확인한 SSH 호스트 키가 로컬 `known_hosts`에 등록되어 있고, EC2의 `/etc/kusj`가 `root:kusj 750`으로 준비됐는지 확인합니다. 저장소 루트에서 다음 순서로 실행합니다.

```powershell
.\infra\ec2\new-team-env.ps1 -SourceEnv .env
.\infra\scripts\push-backend-env.ps1 -InstanceId i-024cd28c383781dac
```

1. 생성기는 사용자명·비밀번호를 인코딩해 `DATABASE_URL`을 조립하고, 현재 Windows 사용자만 읽을 수 있는 `%USERPROFILE%\.kusj\backend.env`에 운영 설정과 함께 저장합니다. 이미 파일이 있으면 생성을 중단합니다.
2. 설치기는 SSH 표준 입력으로 환경 파일을 전달하고 EC2에서 공식 리전 CA를 받습니다. systemd가 읽는 파일은 `/etc/kusj/backend.env`이고 인증서 경로는 `DB_SSL_CA=/etc/kusj/us-east-1-bundle.pem`입니다. 두 파일 모두 `root:kusj 640`으로 설치합니다. 이후 백엔드 배포 명령이 서비스 유닛 설치와 재시작을 담당합니다.
3. **설정을 바꿀 때** 기존 서버 파일과 내용이 다르면 설치기가 교체 전에 중단합니다. 기존 파일을 보존하고 담당자와 변경 대상·복구본을 확인한 뒤 교체하세요. 변경 뒤에는 서비스 계정으로 TLS 접속을 재검증하고 백엔드를 재시작한 후 Gateway의 `/health`를 확인합니다. [환경 설치 및 읽기 전용 DB 검증 명령](../infra/docs/9-env-injection.md)

DB 연결 확인 후 합성 파일로 작업 이력까지 점검하세요. 이력이 실패하면 `db_18`의 테이블과 팀 계정 권한을 확인합니다. [테이블 정의](../ec2-backend/schema.sql) · [백엔드 테스트와 검증 범위](./39-backend-tests.md)

## 실패 원인 찾기

| 증상 | 확인할 곳과 조치 |
| --- | --- |
| AWS 세션 만료 또는 `AccessDenied` | `aws login --region us-east-1` 후 호출 계정과 대상 리전을 확인합니다. |
| SSH `Permission denied (publickey)` 또는 시간 초과 | 키 경로와 ACL, EC2 실행 상태를 확인합니다. 접속 장소가 바뀌었다면 현재 공인 IP의 TCP 22 접근 허용 여부를 팀 인프라 담당자와 확인합니다. |
| EC2 중지·시작 후 Gateway가 502/503 | `status.ps1`이 표시한 EC2 DNS와 Gateway 통합 주소가 다르면 `.\infra\scripts\update-api-integration.ps1`을 실행한 뒤 다시 확인합니다. |
| `stub:true`, 502 또는 `db_connected:false` | SSH에서 `systemctl is-active kusj-backend`와 `curl -s http://127.0.0.1:8000/health`를 확인합니다. 서비스 시작 실패는 `sudo journalctl -u kusj-backend -n 30 --no-pager`로 확인합니다. 서버 환경 파일의 DB 이름·자격 증명, TCP 3306 연결, CA 경로와 읽기 권한을 점검하고 백엔드를 다시 배포합니다. |
| 브라우저에서만 CORS 오류 | Network 탭에서 실패한 요청의 목적지를 봅니다. Gateway의 허용 Origin은 운영 Amplify 주소이며 메서드는 `GET, POST, DELETE, OPTIONS`, 헤더는 `Content-Type, X-Client-Id`입니다. 결과 파일 업로드는 S3의 별도 CORS 규칙(`POST`)을 사용합니다. 도메인을 바꾸면 `setup-api-gateway.ps1 -Origin`과 `set-results-cors.ps1 -Origin`에 같은 새 HTTPS Origin을 전달하고 서버 환경 설정도 맞춥니다. |
| Lambda 빌드 실패 | 누락된 모델 또는 ARM64 휠을 빌드 출력에서 확인합니다. 압축 해제 한도는 250 MiB이므로 크기 초과 시 출력된 패키지별 크기를 확인합니다. |

## 직전 배포로 복구

- **백엔드**는 아래 명령으로 EC2의 직전 코드(`/opt/kusj/backend.prev`)를 복구합니다. 환경 변수나 CA도 변경했다면 정상 동작했던 설정을 별도로 복구하세요.
- **프론트**는 정상 버전의 `frontend/`를 준비해 `deploy.ps1 -Target frontend -FrontendFolder <폴더>`로 올립니다. **Lambda**는 보관한 정상 zip을 `deploy.ps1 -Target lambda -ZipPath <zip경로>`로 올립니다. 두 명령의 스크립트 경로는 모두 `.\infra\scripts\deploy.ps1`입니다.

```powershell
.\infra\scripts\deploy-backend.ps1 -Rollback
.\infra\scripts\status.ps1
```

복구 뒤에는 같은 `/health` 본문과 변경 대상의 기능을 다시 확인합니다.
