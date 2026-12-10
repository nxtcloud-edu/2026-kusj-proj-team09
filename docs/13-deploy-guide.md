# 13. 배포 가이드

프론트, 백엔드, Lambda를 처음 배포하는 사람을 위한 안내입니다. 아래 명령은 복사해서 그대로 실행할 수 있게 적었습니다. 모든 명령은 **레포 폴더 맨 위**(`infra/`가 보이는 곳)의 PowerShell에서 실행합니다.

> 구성은 [03. 시스템 아키텍처](./03-architecture.md), 계정 제약은 [10. 해커톤 AWS 제한 사항](./10-hackathon-aws-constraints.md)을 참고하세요.

## 1. 준비물

| 준비물 | 확인 명령 | 비고 |
| :--- | :--- | :--- |
| Windows PowerShell 5.1 이상 | `$PSVersionTable.PSVersion` | Windows 10 이상 기본 포함 |
| AWS CLI v2 | `aws --version` | 없으면 [설치 안내](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) |
| OpenSSH 클라이언트 (`ssh`, `scp`) | `ssh -V` | Windows 10 이상 기본 포함 |
| `tar` | `tar --version` | Windows 10 이상 기본 포함 |
| AWS 자격 증명 | `aws sts get-caller-identity` | 아래 1.1 |
| SSH 키 `kusj-dl-18-key.pem` | `Test-Path "$env:USERPROFILE\.ssh\kusj-dl-18-key.pem"` | 아래 1.2 |

### 1.1 AWS 자격 증명

팀장에게 받은 `kusj-dl-18` 사용자의 자격 증명으로 설정합니다. **이 레포에는 키 값이 없고 앞으로도 넣지 않습니다.** 받는 방법은 팀이 정합니다.

```powershell
aws configure
# AWS Access Key ID / Secret Access Key: 팀장에게 받은 값
# Default region name: us-east-1
# Default output format: json
aws sts get-caller-identity --query Arn --output text
```

마지막 명령이 `.../user/kusj-dl-18`로 끝나면 됩니다. 이 계정은 리전 `us-east-1`만 쓸 수 있고, 모든 스크립트가 `--region us-east-1`을 직접 붙입니다.

### 1.2 SSH 키

키 파일(`kusj-dl-18-key.pem`)도 팀장에게 받습니다. **OneDrive나 레포 폴더에 두지 말고** 아래처럼 사용자 폴더로 복사한 뒤 현재 사용자만 읽게 합니다. 이 권한을 안 맞추면 `ssh`가 `UNPROTECTED PRIVATE KEY FILE` 오류로 거부합니다.

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.ssh" | Out-Null
Copy-Item -LiteralPath "<받은 키 파일 경로>\kusj-dl-18-key.pem" "$env:USERPROFILE\.ssh\kusj-dl-18-key.pem"
icacls "$env:USERPROFILE\.ssh\kusj-dl-18-key.pem" /inheritance:r
icacls "$env:USERPROFILE\.ssh\kusj-dl-18-key.pem" /grant:r "$($env:USERNAME):(R)"
```

키 내용을 채팅, 이슈, 레포, 로그에 붙이지 않습니다.

### 1.3 EC2 접속 허용 (SSH 22번 포트)

EC2의 22번 포트는 등록된 공인 IP에서만 열려 있습니다. 집, 학교처럼 IP가 바뀌면 접속이 막히므로(`Connection timed out`) 현재 IP를 추가합니다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/setup-security-groups.ps1
```

### 1.4 스크립트 실행 정책

`이 시스템에서 스크립트를 실행할 수 없으므로 ... 로드할 수 없습니다` 오류가 나면 실행 정책이 막는 것입니다. 이 문서의 명령은 모두 `-ExecutionPolicy Bypass`를 붙여서, 시스템 설정을 바꾸지 않고 그 실행에만 적용합니다.

### 1.5 처음 점검

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/status.ps1
```

EC2, API Gateway, Amplify, Lambda 상태가 나오면 준비가 끝난 것입니다(비밀 값은 출력되지 않습니다).

## 2. 한눈에 보기

| 구성 요소 | 배포 명령 | 결과 |
| :--- | :--- | :--- |
| 프론트 (Amplify) | `powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/deploy.ps1 -Target frontend` | `https://main.dnll8yggcu2wb.amplifyapp.com` |
| 백엔드 (EC2) | `powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/deploy.ps1 -Target backend` | `https://mgzull8te6.execute-api.us-east-1.amazonaws.com/health` |
| Lambda 워커 | `powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/deploy.ps1 -Target lambda -BuildLambda` | 함수 `kusj-dl-18-detect-worker`의 `CodeSha256`이 바뀜 |
| 전부 | `powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/deploy.ps1 -Target all -BuildLambda` | Lambda, 백엔드, 프론트 순서. 한 단계가 실패하면 거기서 멈춤 |
| 상태 보기 | `powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/status.ps1` | 한 화면 요약 |
| 미리 보기 | 위 `deploy.ps1` 명령 끝에 `-WhatIf` | 아무것도 바꾸지 않고 계획만 출력 |

처음 하는 사람은 먼저 `-WhatIf`로 무엇이 실행되는지 보세요.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/deploy.ps1 -Target all -WhatIf
```

> 이 계정은 팀원이 같이 씁니다. `deploy.ps1 -Target lambda`와 `-Target frontend`는 지금 운영 중인 함수와 사이트를 **덮어씁니다.** 다른 사람이 쓰는 중인지 확인하고 실행하세요.

## 3. 프론트 배포

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/deploy.ps1 -Target frontend
```

- 기본 폴더는 `frontend/`입니다. 다른 폴더는 `-FrontendFolder <폴더>`로 지정합니다. 폴더 맨 위에 `index.html`이 있어야 합니다.
- 내부 순서: 폴더를 zip으로 묶음 → Amplify에 업로드 → 배포 완료까지 대기 → URL 출력.
- 결과 URL은 항상 `https://main.dnll8yggcu2wb.amplifyapp.com`입니다. 같은 명령을 다시 실행하면 재배포됩니다. 보통 15초 안에 끝납니다.
- Amplify 앱(`dnll8yggcu2wb`)은 삭제 권한이 없어서 새로 만들지 않고 이 앱을 계속 씁니다.

### 3.1 프론트가 API 주소를 얻는 방법 (권장안)

현재 `frontend/js/api.js`는 `const API_BASE_URL = "/api/v1";`로 **상대 경로**를 씁니다. Amplify 도메인에서 이 경로는 Amplify로 가므로 그대로는 API에 닿지 않습니다. 두 방식을 시험했습니다.

| | (a) Amplify 200 rewrite | (b) `config.js`의 절대 URL + CORS |
| :--- | :--- | :--- |
| 방법 | Amplify가 `/api/<*>`를 API Gateway로 대신 전달 | 프론트가 `https://<api-id>.execute-api...`를 직접 호출 |
| 프론트 코드 수정 | **없음** (`API_BASE_URL = "/api/v1"` 그대로) | 필요 (아래) |
| CORS | 필요 없음(같은 출처) | 필요(API Gateway에 이미 설정됨) |
| 시험 | 아래 표 | 구현하지 않음 |

**권장: (a) Amplify 200 rewrite.** 프론트 코드를 바꾸지 않고, CORS 오류가 생길 수 없고, 로컬 개발(`/api/v1`을 프록시)과 배포 환경의 호출 경로가 같습니다.

(a) 시험 결과 (앱 `dnll8yggcu2wb`에 규칙을 임시로 넣고 확인한 뒤 원래대로 되돌렸습니다):

| 확인 | 결과 |
| :--- | :--- |
| `GET https://main.dnll8yggcu2wb.amplifyapp.com/api/health` | `200` `{"status":"ok","via":"api"}` |
| 4MB `POST /api/v1/upload` | `200` `{"bytes":4194304}` (본문이 그대로 전달됨) |
| 25초, 29초 걸리는 응답 | `200` (25.3초, 29.3초) |
| 35초 걸리는 응답 | `503` `{"message":"Service Unavailable"}` (API Gateway 30초 한도, 직접 호출과 같음) |
| `DELETE`, 쿼리 문자열(`?x=1`), `X-Client-Id` 헤더 | 그대로 전달됨 (`DELETE`는 백엔드의 `405`가 그대로 돌아옴) |
| 응답 헤더 | `apigw-requestid`, `Server: nginx`가 보이고 `X-Cache: Miss from cloudfront`. 캐시되지 않음(같은 `GET`을 3번 보내도 모두 Miss) |
| `/api` 밖 경로(`/`, `/index.html`) | 평소처럼 정적 사이트가 응답 |
| 프론트를 다시 배포한 뒤 | 규칙이 유지됨 |

한계: 응답 한도(30초)는 같고 중간 경유 한 단계가 늘어납니다. S3 업로드(Presigned POST)는 이 경로를 쓰지 않고 브라우저가 S3로 직접 보내므로, S3 CORS(허용 Origin은 Amplify 도메인 하나)는 그대로 필요합니다.

**채택하려면** 규칙을 한 번 켭니다(앱 설정이 바뀝니다. 팀 합의 후 실행). 이미 있는 다른 규칙은 유지되고, 켜기 전 상태는 `%USERPROFILE%\.kusj\amplify-rules-backup.json`에 저장됩니다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/set-amplify-rewrite.ps1 -Action Apply
powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/set-amplify-rewrite.ps1 -Action Show
# 되돌리기
powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/set-amplify-rewrite.ps1 -Action Remove
```

현재(이 문서 작성 시점) 앱에는 규칙이 **없습니다.** 규칙은 켜기 전에는 동작하지 않습니다.

**프론트 담당이 할 일(권장안 기준): 없음.** `API_BASE_URL = "/api/v1"`을 유지합니다. 다만 EC2 직접 주소나 API Gateway 주소를 코드에 하드코딩하지 않습니다.

**(b)를 쓰게 된다면** 프론트에서 필요한 변경은 두 가지입니다(이번에는 구현하지 않았습니다).

1. `index.html`에서 앱 스크립트보다 먼저 `<script src="config.js"></script>`를 넣습니다. 배포 때 `-ApiBaseUrl https://mgzull8te6.execute-api.us-east-1.amazonaws.com`을 주면 `deploy-frontend.ps1`이 배포용 복사본의 `config.js`를 `window.APP_CONFIG = { apiBaseUrl: '...' }`로 만들어 줍니다(`infra/amplify-placeholder/config.js` 참고).
2. `api.js`의 한 줄을 `const API_BASE_URL = ((window.APP_CONFIG && window.APP_CONFIG.apiBaseUrl) || "") + "/api/v1";`로 바꿉니다.

## 4. 백엔드 배포 (EC2)

### 4.1 환경 변수 파일 만들기 (처음 한 번)

DB 비밀번호 같은 값은 레포에 없고 Secrets Manager도 못 씁니다. 로컬 파일을 EC2로 올립니다.

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.kusj" | Out-Null
Copy-Item infra/ec2/backend.env.example "$env:USERPROFILE\.kusj\backend.env"
notepad "$env:USERPROFILE\.kusj\backend.env"
```

- `KEY=값` 한 줄씩. 따옴표와 `export`는 쓰지 않습니다. 키 목록은 `infra/ec2/backend.env.example`에 있습니다.
- 값(특히 `DATABASE_URL`의 비밀번호)은 팀 안의 안전한 경로로 받습니다. 이슈, PR, 채팅에 쓰지 않습니다.
- 올리기:

  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/push-backend-env.ps1 -InstallUnit
  ```

  EC2에 `/etc/kusj/backend.env`가 `root:kusj 640`으로 생기고 키 이름만 출력됩니다. `DATABASE_URL`이 비어 있으면 중단합니다.

### 4.2 코드 올리기

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/deploy.ps1 -Target backend
# 다른 폴더의 백엔드를 올릴 때
powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/deploy-backend.ps1 -SourceDir C:\work\my-backend
```

폴더 맨 위에 `main.py`(`app` 객체)와 `requirements.txt`가 있어야 합니다. 스크립트가 하는 일:

1. SSH로 접속 확인 → `.env`, `.venv`, `__pycache__`, `tests`, `.git`을 뺀 파일을 묶어 업로드.
2. 직전 버전을 `/opt/kusj/backend.prev`에 하나 보관하고 `/opt/kusj/backend`를 교체.
3. EC2의 시스템 Python 3.12로 가상환경(`/opt/kusj/venv`)을 만들고 `pip install -r requirements.txt`.
4. systemd 단위(`infra/ec2/kusj-backend.service`)를 설치(바뀐 경우만)하고 `kusj-backend`를 재시작.
5. EC2 안의 `127.0.0.1:8000/health`와 API Gateway `/health`를 확인. 백엔드가 응답하면 Nginx의 `/health`를 임시 응답에서 백엔드 프록시로 바꿉니다.

`/health`가 정상이 아니어도(예: `.env`가 없음, DB에 연결 못 함) **배포는 성공으로 칩니다.** 대신 서비스 상태와 서비스 로그 마지막 30줄(비밀번호, 접속 문자열은 `***`로 가림)을 출력하니 그 원인을 고치고 다시 실행하세요. 서비스가 계속 죽으면 systemd가 2분 안에 5번 시작에 실패한 뒤 재시작을 멈춥니다(무한 반복하지 않음). `.env`가 없으면 시작하지 않고 안내만 출력합니다.

> 지금의 `ec2-backend/`는 PostgreSQL을 전제로 해서 DB 연결이 되기 전까지 `/health`가 정상이 아닐 수 있습니다(MySQL 전환은 #69).

### 4.3 로그 보기, 재시작, 되돌리기

```powershell
# 접속 정보(DNS) 확인
powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/status.ps1
# 서비스 로그 마지막 50줄 (<DNS>는 위 출력의 public DNS)
ssh -i "$env:USERPROFILE\.ssh\kusj-dl-18-key.pem" ec2-user@<DNS> "sudo journalctl -u kusj-backend -n 50 --no-pager"
# Nginx 접속 로그 (본문과 쿼리 문자열은 남지 않음)
ssh -i "$env:USERPROFILE\.ssh\kusj-dl-18-key.pem" ec2-user@<DNS> "sudo tail -n 20 /var/log/nginx/access.log"
# 재시작
ssh -i "$env:USERPROFILE\.ssh\kusj-dl-18-key.pem" ec2-user@<DNS> "sudo systemctl restart kusj-backend"
# 직전 버전으로 되돌리기
powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/deploy-backend.ps1 -Rollback
# 백엔드를 내리고 Nginx를 임시 /health 응답으로 되돌리기
powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/deploy-backend.ps1 -Stop
```

`-Rollback`은 코드만 되돌리고 의존성은 다시 설치합니다.

## 5. Lambda 배포

zip 방식입니다(컨테이너 이미지와 레이어는 쓸 수 없음).

1. 빌드. 레포 `.venv`와 모델 파일이 먼저 필요합니다([lambda-worker/README.md](../lambda-worker/README.md)).

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/build_lambda_zip.ps1
   ```

   결과: `lambda-worker/build/lambda-worker.zip`(커밋하지 않음). 압축 해제 250MB를 넘으면 zip을 만들지 않고 패키지별 크기를 출력합니다.
2. 배포.

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/deploy.ps1 -Target lambda
   # 빌드까지 한 번에
   powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/deploy.ps1 -Target lambda -BuildLambda
   # 다른 zip
   powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/deploy.ps1 -Target lambda -ZipPath C:\work\worker.zip
   ```

- zip이 50MB 이하이면 직접, 초과하면 결과 버킷(`lambda-deploy/` 접두사)을 거쳐 올리고 배포 후 지웁니다.
- 압축 해제 크기가 250MB(`262,144,000` 바이트)를 넘으면 큰 항목 10개를 보여 주며 거부합니다.
- 함수를 **새로 만든 직후 약 1분**은 수정·호출이 `AccessDenied`로 거부됩니다(태그가 붙기 전). 스크립트가 10초 간격으로 최대 12번 재시도하니 기다리면 됩니다.
- 함수 설정 확인: `status.ps1`(코드 해시, 메모리, 타임아웃, 환경 변수 키 이름).

## 6. 흔한 문제

| 증상 | 원인과 해결 |
| :--- | :--- |
| `스크립트를 실행할 수 없습니다` / `running scripts is disabled` | 실행 정책. 명령에 `-ExecutionPolicy Bypass`를 붙입니다(1.4). |
| `ssh`가 `UNPROTECTED PRIVATE KEY FILE` 또는 `Permission denied (publickey)` | 키 권한을 다시 맞춥니다(1.2의 `icacls` 두 줄). 키가 `kusj-dl-18-key.pem`인지 확인합니다. |
| `ssh`가 `Connection timed out` | 내 공인 IP가 22번 포트에 등록되지 않았습니다. 1.3을 실행합니다. EC2가 중지됐다면 `status.ps1`에서 확인합니다. |
| EC2를 중지했다가 시작한 뒤 API가 `503`/`500` | 공인 IP가 바뀌어 API Gateway가 옛 주소를 봅니다. `powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/update-api-integration.ps1`을 한 번 실행합니다(`status.ps1`이 불일치를 알려 줍니다). `reboot`는 IP가 안 바뀝니다. |
| 요청이 약 30초에 `503 {"message":"Service Unavailable"}` | API Gateway 통합 타임아웃 30초(504 아님). 백엔드가 직접 내는 `WORKER_TIMEOUT`은 `504`입니다. 처리 시간을 줄이거나 쪽수를 줄입니다. |
| 브라우저에서 CORS 오류 | 프론트가 API Gateway를 절대 URL로 부르는 경우입니다. 허용 Origin은 `https://main.dnll8yggcu2wb.amplifyapp.com` 하나입니다(3.1의 (a)를 쓰면 CORS 자체가 없습니다). Origin 주소가 다르면 `setup-api-gateway.ps1 -Origin`, S3는 `set-results-cors.ps1 -Origin`. |
| `413 Request Entity Too Large` | Nginx 본문 한도 5MB(`client_max_body_size`)를 넘었습니다. 서버로 보내는 파일은 4MB 이하여야 합니다. |
| `AccessDenied`, `UnauthorizedOperation`, `explicit deny ... ControlOnlyOwnResources` | 만든 지 1분 안의 리소스이거나, 이 계정에 권한이 없는 동작입니다. 1분 뒤 다시 하고, 계속되면 오류의 정책 이름을 적어 팀에 알립니다(우회하지 않습니다). |
| zip이 `250MB 한도`를 넘는다고 거부됨 | 큰 항목 목록에서 불필요한 패키지를 뺍니다. 레이어는 삭제 권한이 없어 만들지 않습니다. |
| `deploy-backend.ps1`가 `.env`가 없다고 경고하고 서비스를 시작하지 않음 | 4.1의 `push-backend-env.ps1`을 실행한 뒤 다시 배포합니다. |
| `/health`가 `502` | Nginx는 살아 있고 백엔드(`127.0.0.1:8000`)가 응답하지 않습니다. 4.3의 로그를 봅니다. 백엔드 배포 전에는 Nginx의 임시 `/health`(`{"status":"ok","stub":true}`)가 `200`을 줍니다. |
| `pip install` 실패 | 출력된 마지막 20줄의 패키지를 확인합니다. EC2 Python은 3.12이고 `x86_64`입니다. |

## 7. 비용과 정리

- EC2 `kusj-dl-18-api`는 자동 종료 타이머를 꺼 두어 **켜 두면 계속 과금됩니다.** 며칠 동안 안 쓸 때는 직접 중지합니다.

  ```powershell
  aws ec2 stop-instances --region us-east-1 --instance-ids i-024cd28c383781dac
  ```

  다시 쓸 때는 시작하고 **IP가 바뀌므로 통합 주소를 갱신**합니다.

  ```powershell
  aws ec2 start-instances --region us-east-1 --instance-ids i-024cd28c383781dac
  aws ec2 wait instance-status-ok --region us-east-1 --instance-ids i-024cd28c383781dac
  powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/update-api-integration.ps1
  powershell -NoProfile -ExecutionPolicy Bypass -File infra/scripts/status.ps1
  ```

  시작 후 상태 검사 통과까지 약 4분 걸립니다(실측 262초).
- 중지해도 볼륨 요금은 남습니다. 서비스를 완전히 정리하는 명령은 각 이슈 문서(`infra/docs/`)의 "정리" 항목에 있습니다.
- Lambda는 호출한 만큼만 과금됩니다. Amplify, API Gateway는 사용량 기반입니다.
- 이 계정은 팀원이 함께 쓰므로 `kusj-dl-18`로 시작하지 않는 리소스(다른 팀 것)는 건드리지 않습니다.
