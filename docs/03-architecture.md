# 03. 시스템 아키텍처

## 1. 구성도

```mermaid
flowchart LR
    U["사용자 브라우저<br/>원본 보관 · 마스킹 합성"] -- "HTTPS (분석용 사본)" --> N

    subgraph VPC["VPC (ap-northeast-2)"]
        subgraph PUB[Public Subnet]
            N[EC2<br/>Nginx + FastAPI]
        end
        subgraph PRI[Private Subnet]
            R[(RDS<br/>PostgreSQL)]
        end
    end

    N -- "작업 기록" --> R
    N -- "Invoke (RequestResponse)" --> L["Lambda 컨테이너<br/>OCR · NER · 얼굴 탐지<br/>(좌표만 반환)"]
    N -. "Presigned URL 서명 · 삭제" .-> S[(S3<br/>보관 결과물<br/>SSE-S3 · 1일 Lifecycle)]
    U -- "Presigned POST 업로드 · GET 다운로드<br/>(보관을 선택한 경우)" --> S
```

## 2. 서비스별 역할

| 서비스 | 역할 | 분리 이유 |
| :--- | :--- | :--- |
| 브라우저 | 원본 보관, 분석용 사본 생성, 미리보기, 보정, 마스킹 합성, 결과 파일 생성 | 원본이 기기 밖으로 나가지 않음. 유형 변경과 보정이 서버 왕복 없이 즉시 반영 |
| EC2 | Nginx 정적 서빙, FastAPI 백엔드 | 업로드 검증, 작업 기록, Presigned URL 발급처럼 항상 응답해야 하는 제어 계층 |
| Lambda | 컨테이너 기반 개인정보 탐지 워커 | OCR과 AI 추론은 요청 시점에만 CPU와 메모리를 씀. 무상태로 자동 확장하고, 실행이 끝나면 메모리가 격리된 채 사라짐. 저장소 권한이 전혀 없음 |
| S3 | 사용자가 보관을 선택한 마스킹 결과물 저장소 | 브라우저가 Presigned URL로 직접 올리고 받으므로 백엔드 대역폭을 쓰지 않음. 24시간 후 자동 삭제 |
| RDS | 작업 기록, 상태, 보관 결과 키 | 사용자별 이력, 탐지 통계, 보관 여부를 관계형 데이터로 저장 |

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
| EC2 | Public Subnet | 인바운드 443, 80(HTTPS 리다이렉트), 관리자 IP 한정 22 |
| RDS | Private Subnet | 5432를 EC2 보안 그룹에서만 허용 |
| Lambda | AWS 관리형 VPC (기본) | VPC에 넣지 않아 NAT Gateway 비용과 Cold Start를 줄임. RDS와 S3에 접근하지 않음 |
| S3 | - | 퍼블릭 액세스 4개 항목 전체 차단. 버킷 정책으로 `aws:SecureTransport=false` 요청 Deny |

## 5. IAM 최소 권한

| 주체 | 권한 | 대상 | 용도 |
| :--- | :--- | :--- | :--- |
| EC2 | `lambda:InvokeFunction` | 워커 함수 | 탐지 호출 |
| EC2 | `s3:PutObject` | `results/*` | 브라우저 업로드용 Presigned POST 서명 |
| EC2 | `s3:GetObject` | `results/*` | 다운로드용 Presigned GET 서명, 업로드 확인(HeadObject) |
| EC2 | `s3:DeleteObject` | `results/*` | 즉시 삭제 |
| EC2 | `secretsmanager:GetSecretValue` | DB 시크릿 | DB 접속 정보 |
| Lambda | CloudWatch Logs 쓰기 | 자기 로그 그룹 | 로깅 |

Lambda는 S3 권한이 없습니다. 탐지 결과는 응답으로만 돌려줍니다.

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
| CORS | 서비스 도메인에서 `POST`(업로드)만 허용. 다운로드는 링크 이동이라 CORS가 필요 없음 |
| Presigned POST | 키 고정, `Content-Type` 고정, `content-length-range` 1B~20MB, 5분 만료 |
| Presigned GET | `attachment`, 5분 만료 |

S3 Lifecycle은 하루 단위로 동작해 실제 삭제가 24시간보다 늦을 수 있습니다. 서비스는 RDS `expires_at`을 기준으로 만료를 판단하고, 만료된 작업에는 URL을 발급하지 않습니다.
