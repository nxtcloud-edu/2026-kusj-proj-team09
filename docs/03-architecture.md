# 03. 시스템 아키텍처

## 1. 구성도

해커톤 AWS 제한([10](./10-hackathon-aws-constraints.md))에 맞춘 구성 A입니다. 프론트는 Amplify, API 진입점은 API Gateway HTTP API이며, 그 뒤에 EC2(Nginx + FastAPI)와 Lambda를 둡니다. 리전은 `us-east-1`만 사용할 수 있습니다. 아래 그림은 GitHub에서 mermaid로 바로 보입니다. 같은 내용을 렌더링한 SVG와 원본(`.mmd`)은 [docs/images/](./images/)에 있습니다.

### 1.1 전체 구성

노란색은 IAM 역할이 붙는 실행 주체, 붉은색은 인터넷에 열린 DB입니다. 점선은 선택 기능(보관)입니다.

```mermaid
flowchart LR
    U["사용자 브라우저<br/>원본은 메모리에만 보관"]

    subgraph AWS["AWS · us-east-1"]
        A["Amplify Hosting<br/>정적 프론트 · HTTPS"]
        G["API Gateway HTTP API<br/>HTTPS 종단 · 통합 타임아웃 30초"]
        subgraph VPC["기본 VPC · Public Subnet 하나"]
            N["EC2 t3.small<br/>Nginx 80 → FastAPI 8000<br/>IAM: SafeInstanceProfile"]
        end
        L["Lambda zip · ARM64 · 3008MB<br/>OCR · NER · 얼굴 탐지 (좌표만 반환)<br/>IAM: SafeRole · S3 코드 없음"]
        S[("S3 결과 버킷<br/>SSE-S3 · results/ 1일 삭제")]
    end
    R[("공유 MySQL 8.4 (운영자 제공)<br/>전용 DB · 3306 퍼블릭 · TLS")]

    U -- "① 정적 파일" --> A
    U -- "② HTTPS 분석용 사본" --> G
    G -- "③ HTTP 프록시 80" --> N
    N -- "④ Invoke 동기" --> L
    N -- "작업 메타데이터" --> R
    N -. "Presigned 서명 · HeadObject · 삭제" .-> S
    U -. "⑤ Presigned POST · GET (보관 선택 시)" .-> S

    classDef iam fill:#fff4d6,stroke:#b8860b;
    classDef warn fill:#fde8e8,stroke:#c0392b;
    class N,L iam;
    class R warn;
```

SVG: [architecture.svg](./images/architecture.svg) (원본 [architecture.mmd](./images/architecture.mmd))

> 공식 AWS 아이콘은 쓰지 않았습니다. 아이콘 팩은 별도로 내려받아 도구에 연결해야 하고, 레포에 넣을 이미지의 크기와 재배포 조건을 확인하는 비용이 커서, 텍스트로 다시 만들 수 있는 mermaid 원본을 기준으로 삼았습니다. 발표용 그림이 필요하면 이 구성도를 보고 아이콘을 얹어 새로 만듭니다.

### 1.2 흐름 ①: 업로드, 탐지, 보정·합성, 다운로드

브라우저가 4MB 이하 분석용 사본만 보내고, 탐지는 동기로 끝납니다. 보정과 합성, 다운로드는 서버 요청 없이 브라우저 안에서 일어납니다.

```mermaid
sequenceDiagram
    autonumber
    participant B as "브라우저"
    participant G as "API Gateway"
    participant E as "EC2 Nginx + FastAPI"
    participant D as "공유 MySQL"
    participant L as "Lambda"

    Note over B: 원본을 메모리에 보관<br/>분석용 사본 생성 (EXIF 제거, 4MB 이하)
    B->>G: POST /api/v1/jobs (분석용 사본, HTTPS)
    G->>E: HTTP 프록시 (30초 안에 응답해야 함)
    E->>E: 매직 바이트 · 크기 검사 (RAM)
    E->>D: INSERT status=PROCESSING
    E->>L: DETECT 동기 호출 (Base64)
    L->>L: 탐지 · 마스킹 다각형 계산 (메모리만)
    L-->>E: 탐지 결과 · 좌표
    E->>D: UPDATE status=COMPLETED (건수만)
    E-->>B: 탐지 결과 · 좌표
    Note over B: 미리보기 · 유형 끄기/켜기 · 보정<br/>(서버 요청 없음)
    Note over B: 다운로드: 원본 해상도로 합성 후 파일 저장
```

SVG: [flow-detect.svg](./images/flow-detect.svg)

### 1.3 흐름 ②: 선택 보관(Presigned POST), 다시 받기, 삭제

사용자가 보관을 선택한 경우에만 일어납니다. 파일 본체는 브라우저와 S3 사이를 직접 오가고 EC2는 서명과 확인만 합니다.

```mermaid
sequenceDiagram
    autonumber
    participant B as "브라우저"
    participant G as "API Gateway"
    participant E as "EC2 FastAPI"
    participant D as "공유 MySQL"
    participant S as "S3"

    Note over B: 보관을 선택한 경우에만
    B->>G: POST /jobs/{id}/result/upload-url
    G->>E: 프록시
    E-->>B: Presigned POST (키 고정 · 5분 · 크기와 암호화 조건)
    B->>S: 합성된 결과물 업로드 (CORS: Amplify Origin만)
    B->>G: POST /jobs/{id}/result/complete
    G->>E: 프록시
    E->>S: HeadObject (존재 · 크기 확인)
    E->>D: UPDATE s3_object_key, result_saved_at
    Note over B,S: 다시 받기
    B->>G: GET /jobs/{id}/result
    E-->>B: Presigned GET (attachment · 5분)
    B->>S: 결과물 받기
    Note over B,S: 삭제
    B->>G: DELETE /jobs/{id}
    E->>S: DeleteObject
    E->>D: UPDATE status=DELETED
    Note over S: 남은 객체는 1일 Lifecycle로 삭제
```

SVG: [flow-retain.svg](./images/flow-retain.svg)

### 1.4 IAM 경계

| 실행 주체 | 인스턴스 프로필 / 역할 | 경계 |
| :--- | :--- | :--- |
| EC2 | `SafeInstanceProfile-kusj-dl-18` | Lambda 호출, S3 서명·확인·삭제, 로그 |
| Lambda | `SafeRole-kusj-dl-18` | CloudWatch Logs 쓰기 |

- 새 역할을 만들 수 없어서 두 주체가 **같은 역할 `SafeRole-kusj-dl-18`**을 씁니다. EC2에서 `aws sts get-caller-identity`를 실행하면 `assumed-role/SafeRole-kusj-dl-18/<인스턴스 ID>`로 나옵니다([infra/docs/7-role-permissions.md](../infra/docs/7-role-permissions.md)). 그래서 IAM만으로는 EC2와 Lambda의 권한을 나눌 수 없습니다.
- **"Lambda는 코드로 S3에 접근하지 않는다"는 IAM이 아니라 코드 규칙입니다.** 역할이 같아서 IAM이 막아 주지 않으므로, `lambda-worker/`에 `boto3`와 S3 접근 코드를 넣지 않는 것을 테스트(`test_S3_boto3_코드가_없다`)로 강제합니다.

### 1.5 알려진 한계 (요약)

자세한 내용과 대응은 [4.1절](#41-알려진-한계)에 있습니다.

| 한계 | 내용 |
| :--- | :--- |
| API Gateway 30초 | 통합 타임아웃 최대 30초. 초과하면 `503 {"message":"Service Unavailable"}`(실측, 504 아님). 스캔 PDF 10쪽이 27.3초라 한도에 가깝다 |
| EC2 공인 IP 변동 | Elastic IP를 쓸 수 없어서 중지 후 시작하면 IP가 바뀜. `reboot`는 유지. 바뀌면 `infra/scripts/update-api-integration.ps1`을 실행 |
| 공유 MySQL의 3306 공개 | 인터넷에 열려 있어 전용 사용자 비밀번호와 TLS가 유일한 방어선. 다른 팀도 같은 인스턴스를 씀 |
| EC2 상시 가동 | AMI의 유휴 자동 종료 타이머를 비활성화했다. 꺼지지 않는 대신 쓰지 않을 때 직접 중지해야 비용이 멈춤 |
| EC2 직접 접근 | 공인 주소로 API Gateway를 거치지 않고 접근할 수 있음. 검증은 FastAPI가 담당 |

### 1.6 데이터가 머무는 곳

| 위치 | 무엇이 | 얼마나 |
| :--- | :--- | :--- |
| 브라우저 메모리 | 원본 파일, 분석용 사본, 마스킹 영역, 합성 결과 | 탭을 닫을 때까지 |
| EC2 RAM | 분석용 사본(검사와 Lambda 호출 동안) | 요청 처리 중. 디스크에 쓰지 않음(Nginx 업로드 스트리밍, 로그에 본문·쿼리 없음) |
| Lambda 메모리 | 탐지 중인 사본과 중간 결과 | 호출 하나가 끝날 때까지 |
| S3 | 보관을 선택한 마스킹 결과물만 | 24시간 Lifecycle (`results/`) |
| 공유 MySQL | 작업 메타데이터만 (상태, 건수, S3 키). 원본, OCR 텍스트, 좌표 없음 | 작업 기록 |

## 2. 서비스별 역할

| 서비스 | 역할 | 분리 이유 |
| :--- | :--- | :--- |
| Amplify | 정적 프론트엔드 호스팅 (기본 도메인 `*.amplifyapp.com`) | 인증서와 도메인 없이 HTTPS를 얻음. 삭제 권한이 없어 새로 만들지 않고 기존 앱을 재사용 |
| API Gateway | HTTP API. 브라우저의 HTTPS 요청을 받아 EC2 Nginx(80)로 프록시 | ACM, Route 53, ELB를 쓸 수 없어 HTTPS 종단을 맡김. 브라우저(HTTPS)가 HTTP인 EC2를 직접 부르면 혼합 콘텐츠로 차단됨 |
| 브라우저 | 원본 보관, 분석용 사본 생성, 미리보기, 보정, 마스킹 합성, 결과 파일 생성 | 원본이 기기 밖으로 나가지 않음. 유형 변경과 보정이 서버 왕복 없이 즉시 반영 |
| EC2 | Nginx 리버스 프록시, FastAPI 백엔드 | 업로드 검증, 작업 기록, Presigned URL 발급처럼 항상 응답해야 하는 제어 계층 |
| Lambda | zip 배포(ARM64) 개인정보 탐지 워커. 모델 파일을 zip에 포함 | OCR과 AI 추론은 요청 시점에만 CPU와 메모리를 씀. 무상태로 자동 확장하고, 실행이 끝나면 메모리가 격리된 채 사라짐. 코드에서 S3 등 저장소에 접근하지 않음 |
| S3 | 사용자가 보관을 선택한 마스킹 결과물 저장소 | 브라우저가 Presigned URL로 직접 올리고 받으므로 백엔드 대역폭을 쓰지 않음. 24시간 후 자동 삭제 |
| RDS (공유 MySQL) | 작업 기록, 상태, 보관 결과 키 | 사용자별 이력, 탐지 통계, 보관 여부를 관계형 데이터로 저장 |

## 3. 처리 흐름

### 3.1 탐지

```mermaid
sequenceDiagram
    participant B as 브라우저
    participant E as EC2 (FastAPI)
    participant D as RDS
    participant L as Lambda

    B->>B: 원본을 메모리에 보관, 분석용 사본 생성 (EXIF 제거, 4MB 이하)
    B->>E: POST /api/v1/jobs (분석용 사본)
    E->>E: 매직 바이트, 크기 검사 (RAM)
    E->>D: INSERT status=PROCESSING
    E->>L: DETECT (Base64)
    E->>E: 사본 바이트 참조 해제
    L->>L: 모든 유형 탐지, 마스킹 다각형 계산
    L-->>E: 탐지 결과, 텍스트 박스 좌표
    E->>D: UPDATE status=COMPLETED, 유형별 탐지 건수
    E-->>B: 탐지 결과, 텍스트 박스 좌표
```

Lambda 동기 호출 페이로드 상한은 6MB이고 Base64로 바꾸면 약 33% 커집니다. 그래서 서버로 보내는 파일을 4MB로 제한합니다. 이미지는 브라우저가 4MB 이하 사본을 만들어 보내고, PDF는 원본이 4MB 이하일 때만 받습니다.

### 3.2 미리보기, 보정, 다운로드 (브라우저 안에서만)

1. 브라우저가 원본 위에 켜진 유형의 다각형을 검은색으로 그려 미리보기를 보여줍니다.
2. 유형 켜기·끄기, 반자동·수동 보정은 브라우저 메모리의 영역 목록만 바꿉니다. 서버 요청이 없습니다.
3. 다운로드하면 원본 해상도로 다시 합성해 파일을 만듭니다. PDF는 페이지를 200 DPI 이미지로 렌더링해 칠한 뒤 새 PDF로 묶습니다.

상세는 [08. 프론트엔드 UX](./08-frontend-ux.md)를 참고하세요.

### 3.3 결과 보관 (선택)

```mermaid
sequenceDiagram
    participant B as 브라우저
    participant E as EC2 (FastAPI)
    participant D as RDS
    participant S as S3

    B->>E: POST /jobs/{id}/result/upload-url (형식, 크기)
    E-->>B: Presigned POST (키 고정, 크기·형식·암호화 조건)
    B->>S: 합성된 결과물 업로드
    B->>E: POST /jobs/{id}/result/complete
    E->>S: HeadObject (존재, 크기 확인)
    E->>D: UPDATE s3_object_key, result_saved_at
```

- 다시 받기: EC2가 `attachment` Presigned GET URL(5분)을 발급하고 브라우저가 S3에서 직접 받습니다.
- 삭제: EC2가 S3 객체를 지우고 RDS 상태를 `DELETED`로 바꿉니다.

## 4. 네트워크

| 리소스 | 배치 | 보안 그룹·정책 |
| :--- | :--- | :--- |
| Amplify | AWS 관리형 | 기본 도메인(`*.amplifyapp.com`)의 HTTPS를 그대로 사용 |
| API Gateway | AWS 관리형 | HTTP API 기본 도메인(`*.execute-api.us-east-1.amazonaws.com`). `GET`, `POST`, `DELETE /{proxy+}` → EC2 퍼블릭 DNS 80번 포트(`HTTP_PROXY`). 통합 타임아웃 30초. `ANY` 라우트는 `OPTIONS` 프리플라이트까지 백엔드로 보내 502가 되므로 쓰지 않고, CORS 프리플라이트는 API Gateway가 직접 응답하게 함 |
| EC2 | 기본 VPC의 Public Subnet. `t3.small`(허용 AMI `ami-011b8ec6f167df73e`, 키 `kusj-dl-18-key`, 프로필 `SafeInstanceProfile-kusj-dl-18`)을 새로 생성 | 인바운드 80(API Gateway 프록시), 관리자 IP 한정 22. 443은 열지 않음(TLS는 API Gateway가 종단) |
| RDS | 공유 인스턴스 `nxt-kusj-dl-3tier` (MySQL 8.4, 퍼블릭 액세스) | 우리가 만들지 않고 운영자가 안내한 공유 인스턴스에 전용 DB `kusj_dl_18`과 전용 사용자만 만듦. 3306은 인터넷에 열려 있고 TLS를 요구함. 인스턴스 설정과 다른 팀 DB는 건드리지 않음 |
| Lambda | AWS 관리형 VPC (기본) | VPC에 넣지 않아 NAT Gateway 비용과 Cold Start를 줄임. RDS와 S3에 접근하지 않음 |
| S3 | - | 퍼블릭 액세스 차단(요청 보호 정책은 아래 6절). 버킷 정책으로 `aws:SecureTransport=false` 요청 Deny |

> **폐기**: 이전 설계의 Private Subnet 배치(RDS를 EC2 보안 그룹에서만 접근)와 "RDS PostgreSQL을 직접 생성"은 폐기했습니다. 해커톤 계정에는 Private Subnet 권한과 RDS 생성 권한(`rds:CreateDBInstance`)이 없습니다 ([10. 해커톤 AWS 제한 사항](./10-hackathon-aws-constraints.md)). DB는 공유 MySQL 인스턴스이며 보호는 전용 사용자의 비밀번호와 TLS에 의존합니다 ([07. 5절](./07-database.md#5-공유-mysql-인스턴스와-접속-정보)).

### 4.1 알려진 한계

| 항목 | 내용 | 대응 |
| :--- | :--- | :--- |
| 통합 타임아웃 | HTTP API 통합 타임아웃은 최대 30초라 Lambda 타임아웃(60초)보다 짧음. 오래 걸리는 PDF는 API Gateway가 약 30초에 `503 {"message":"Service Unavailable"}`를 반환할 수 있음(실측, 504 아님) | 페이지 수 상한은 3주차 벤치마크 후 결정 ([09](./09-testing-and-demo.md#3-측정-항목)). 백엔드가 직접 내는 `WORKER_TIMEOUT`(504)과 API Gateway의 503을 구분해 기록 |
| EC2 IP 변동 | Elastic IP 할당이 막혀 있어 EC2를 중지했다가 시작하면 공개 IP·DNS가 바뀜(`reboot`는 유지됨, 실측). 중지하지 않고 운영 | 통합 URI를 갱신하는 스크립트(`infra/scripts/update-api-integration.ps1`)를 한 번 실행해 복구(실측으로 확인) |
| EC2 AMI 특성 | 허용 AMI `ami-011b8ec6f167df73e`(Amazon Linux 2023)는 4GB 스왑 파일이 켜져 있고, 루트 볼륨이 30GB(스냅샷 크기라 20GB 이하로 만들 수 없음)이며, 유휴 30분 뒤 인스턴스를 중지하는 `auto-shutdown.timer`가 있음 | `infra/scripts/configure-ec2.ps1`이 스왑을 끄고(`swapoff`, `/etc/fstab`, `/swapfile` 삭제) 타이머를 비활성화함. 둘 다 중지/시작 뒤에도 유지됨. 타이머를 되돌리려면 `sudo systemctl enable --now auto-shutdown.timer` ([infra/docs/11-ec2.md](../infra/docs/11-ec2.md)) |
| DB 노출 | 공유 RDS의 3306이 인터넷에 열려 있어 DB 사용자 비밀번호가 유일한 방어선이고, 다른 팀도 같은 인스턴스를 써서 접근할 수 있음 | 전용 사용자에게 `kusj_dl_18` 권한만 주고 TLS 요구. 비밀번호는 EC2 `.env`로만 전달. 민감 데이터는 저장하지 않음(원본, OCR 텍스트 없음) |
| EC2 직접 접근 | EC2 공개 주소로 API Gateway를 거치지 않고 접근할 수 있음 | MVP에서는 허용. 접근 통제는 FastAPI의 검증에 의존 |
| 계정 정책 지연 | 리소스 생성 후 약 1분간 수정·삭제·호출이 거부됨 | 배포 스크립트에 대기와 재시도를 넣음 |

## 5. IAM

해커톤 계정은 새 역할을 만들 수 없어 고정된 역할 두 개만 씁니다 ([10. 3.2절](./10-hackathon-aws-constraints.md#32-권한-부여-방식)). 서비스별 최소 권한 역할 분리는 하지 않으며, 제약 안에서 MVP로 구현합니다.

| 실행 주체 | 역할 | 필요한 동작 | 용도 |
| :--- | :--- | :--- | :--- |
| EC2 | `SafeInstanceProfile-kusj-dl-18` | `lambda:InvokeFunction` (워커 함수) | 탐지 호출 |
| EC2 | `SafeInstanceProfile-kusj-dl-18` | S3 `PutObject`, `GetObject`, `DeleteObject` (`results/*`) | Presigned POST·GET 서명, 업로드 확인(HeadObject), 즉시 삭제 |
| Lambda | `SafeRole-kusj-dl-18` | CloudWatch Logs 쓰기 | 로깅 |

- 두 실행 주체가 같은 역할 `SafeRole-kusj-dl-18`을 쓰는 것이 EC2에서 직접 확인되었고, 아래 동작은 모두 가능했습니다 ([infra/docs/7-role-permissions.md](../infra/docs/7-role-permissions.md)).
- 위 동작은 코드가 필요로 하는 범위이며, 두 역할이 실제로 허용하는 범위는 계정 정책을 따릅니다. 부족하면 999 채널에 요청합니다.
- **Lambda는 코드로 S3에 접근하지 않습니다.** 탐지 결과는 응답으로만 돌려줍니다. `SafeRole`에 S3 권한이 없으므로 모델 파일도 런타임에 내려받지 않고 zip 패키지에 포함합니다.
- DB 접속 정보는 Secrets Manager를 쓸 수 없어 EC2의 `.env`로 주입합니다 ([07. 데이터베이스](./07-database.md#5-공유-mysql-인스턴스와-접속-정보)). 자격 증명(Access Key)은 코드와 설정에 넣지 않습니다.

## 6. S3

### 6.1 객체 구조

```text
results/{job_id}.png    # 사용자가 보관한 결과물 (이미지)
results/{job_id}.jpg
results/{job_id}.pdf    # 사용자가 보관한 결과물 (PDF)
```

### 6.2 설정

| 항목 | 값 |
| :--- | :--- |
| 암호화 | SSE-S3 (`AES256`) 기본 암호화. Presigned POST 조건에도 `x-amz-server-side-encryption=AES256` 포함 |
| 퍼블릭 액세스 | 4개 항목 전체 차단 |
| 전송 | TLS 미사용 요청 Deny |
| Lifecycle | `results/` 접두사 1일 후 삭제 |
| CORS | 허용 출처는 Amplify 앱 기본 도메인 하나(`*` 금지)에서 `POST`(업로드)만 허용. 다운로드는 링크 이동이라 CORS가 필요 없음 |
| Presigned POST | 키 고정, `Content-Type` 고정, `content-length-range` 1B~20MB, 5분 만료 |
| Presigned GET | `attachment`, 5분 만료 |

S3 Lifecycle은 하루 단위로 동작해 실제 삭제가 24시간보다 늦을 수 있습니다. 서비스는 RDS `expires_at`을 기준으로 만료를 판단하고, 만료된 작업에는 URL을 발급하지 않습니다.
