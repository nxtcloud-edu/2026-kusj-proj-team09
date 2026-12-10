# #9 DB 접속 정보를 EC2 `.env`로 주입

> **상태: 준비만 끝났다.** DB 사용자 비밀번호가 아직 없고(#5), 백엔드 코드도 EC2에 없다(#38). 그래서 "서비스가 `.env`로 DB에 접속해 `/health`가 `db_connected: true`" 완료 조건은 확인하지 못했다.

Secrets Manager와 SSM Parameter Store를 쓸 수 없어서 환경 변수 파일을 EC2에 직접 올린다. 비밀번호는 레포, 이슈, PR, 채팅, 로그에 남기지 않는다.

## 구성 요소

| 파일 | 역할 |
| :--- | :--- |
| `infra/ec2/backend.env.example` | 키 이름 목록(값 없음): `DATABASE_URL`, `CORS_ALLOW_ORIGINS`, `AWS_REGION=us-east-1`, `LAMBDA_FUNCTION_NAME`, `S3_BUCKET` |
| `infra/ec2/kusj-backend.service` | systemd 단위. `EnvironmentFile=/etc/kusj/backend.env`, 사용자 `kusj`, `uvicorn main:app --host 127.0.0.1 --port 8000 --no-access-log` |
| `infra/scripts/push-backend-env.ps1` | 로컬 `%USERPROFILE%\.kusj\backend.env`를 EC2 `/etc/kusj/backend.env`로 올린다. 값은 출력하지 않는다 |

`S3_BUCKET`은 현재 `ec2-backend/main.py`가 읽는 이름이다. 이슈 본문의 `RESULT_BUCKET`과 다르므로 백엔드와 이름을 맞춰야 한다(결정 필요). 코드가 `CORS_ALLOW_ORIGINS`를 읽는지도 아직 확인하지 않았다.

## 절차

1. `infra/ec2/backend.env.example`을 `%USERPROFILE%\.kusj\backend.env`로 복사하고 값을 채운다(레포 밖). `KEY=value` 형식이며 따옴표와 `export`를 쓰지 않는다.
2. 비밀번호는 팀 안의 안전한 경로로 직접 전달한다. 이슈, PR, 채팅에 쓰지 않는다.
3. 올린다.

   ```powershell
   powershell -NoProfile -File infra/scripts/push-backend-env.ps1 -InstallUnit
   ```

   - `DATABASE_URL`이 비어 있으면 중단한다(`-AllowEmptyDatabaseUrl`로 우회 가능).
   - 서비스 사용자와 그룹 `kusj`가 없으면 만들고, `/etc/kusj`를 `root:kusj 750`, `backend.env`를 `root:kusj 640`으로 설치한다.
   - `-InstallUnit`은 `/etc/systemd/system/kusj-backend.service`만 설치하고 서비스를 시작하지 않는다.
4. 백엔드 배포(#38) 때 코드는 `/opt/kusj/backend`, 가상환경은 `/opt/kusj/venv`에 두고 `sudo systemctl enable --now kusj-backend`로 시작한다.

## 비밀번호가 새지 않게 한 방법

- 값은 `scp`로 비공개 임시 경로(`/tmp/kusj-env-<uuid>`)에 올린 뒤 `sudo install`로 옮기고 임시 파일을 지운다. 명령행 인자, 환경 변수 문자열, 셸 히스토리에 값이 나타나지 않는다.
- 스크립트는 키 이름만 출력한다. 검증에서 값이 아닌 줄 형식이 틀리면 줄 내용을 보여 주지 않고 중단한다.
- 실패하면 올라간 임시 파일을 원격에서 지운다.
- systemd는 `EnvironmentFile`을 읽으므로 `ps`에 값이 나타나지 않는다. 유닛 파일에도 값이 없다. `uvicorn --no-access-log`로 요청 경로도 남기지 않는다.

## 시험 결과

실제 비밀번호 없이 값이 비어 있는 시험용 파일(`AWS_REGION`, `LAMBDA_FUNCTION_NAME`, 빈 `DATABASE_URL`)로 확인했다.

| 확인 | 결과 |
| :--- | :--- |
| 설치된 권한 | `/etc/kusj` `root:kusj 750`, `/etc/kusj/backend.env` `root:kusj 640` |
| `ec2-user`가 파일을 읽을 수 있는가 | 읽을 수 없다 |
| `kusj` 사용자가 읽을 수 있는가 | 읽을 수 있다 |
| 줄 끝 | LF (CRLF 아님) |
| 임시 파일 | `/tmp`에 남지 않음 |
| `DATABASE_URL`이 비어 있을 때 | 플래그 없이는 중단 |

시험 후 `/etc/kusj/backend.env`는 삭제했다. 서비스 사용자 `kusj`와 `/etc/kusj`, 비활성 상태의 유닛 파일은 EC2에 남아 있다.

## 남은 일

- DB 사용자 비밀번호(#5) 전달과 실제 `backend.env` 작성
- 백엔드 배포와 서비스 시작(#38), `/health`의 `db_connected: true` 확인
- 환경 변수 이름 확정(`S3_BUCKET`/`RESULT_BUCKET`, `CORS_ALLOW_ORIGINS`)

## 정리

```bash
sudo rm -f /etc/kusj/backend.env /etc/systemd/system/kusj-backend.service
sudo systemctl daemon-reload
sudo userdel kusj
```
