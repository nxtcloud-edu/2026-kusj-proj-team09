# 03. 시스템 아키텍처

## 1. 구성도

```mermaid
flowchart LR
    U[사용자 브라우저] -- HTTPS --> N

    subgraph VPC["VPC (ap-northeast-2)"]
        subgraph PUB[Public Subnet]
            N[EC2<br/>Nginx + FastAPI]
        end
        subgraph PRI[Private Subnet]
            R[(RDS<br/>PostgreSQL)]
        end
    end

    N -- "작업 상태 기록" --> R
    N -- "Invoke (RequestResponse)" --> L[Lambda 컨테이너<br/>OCR · NER · 얼굴 탐지]
    L -- "Get/PutObject masked/*" --> S[(S3<br/>SSE-S3 · 1일 Lifecycle)]
    N -. "Presigned URL 서명 · 삭제" .-> S
    U -- "Presigned URL 미리보기·다운로드" --> S
```

## 2. 서비스별 역할

상시 대기하는 웹 제어 영역과 잠깐 고부하로 도는 연산 영역을 나눠 비용, 보안 격리, 확장성을 함께 확보합니다.

| 서비스 | 역할 | 분리 이유 |
| :--- | :--- | :--- |
| EC2 | Nginx 정적 서빙, FastAPI 백엔드 | 업로드 검증, 리사이징, 상태 조회처럼 항상 응답해야 하는 제어 계층 |
| Lambda | 컨테이너 기반 개인정보 탐지·마스킹 워커 | OCR과 AI 추론은 요청 시점에만 CPU와 메모리를 씀. 무상태로 자동 확장하고 실행이 끝나면 메모리가 격리된 채 사라짐 |
| S3 | 마스킹 결과 전용 암호화 저장소 | 원본 없이 `masked/` 결과만 보관. Presigned URL로 클라이언트에 직접 전송해 백엔드 대역폭을 쓰지 않음 |
| RDS | 작업 이력·상태·결과 키 관리 | 사용자별 이력, 상태, 버전, 마스킹 건수를 관계형 데이터로 일관되게 저장 |

## 3. 처리 흐름

### 3.1 자동 마스킹

```mermaid
sequenceDiagram
    participant B as 브라우저
    participant E as EC2 (FastAPI)
    participant D as RDS
    participant L as Lambda
    participant S as S3

    B->>E: POST /api/v1/jobs (file, mask_types)
    E->>E: 매직 바이트 검사, 4MB 초과 이미지 축소 (RAM)
    E->>D: INSERT status=PROCESSING
    E->>L: DETECT_AND_MASK (Base64)
    E->>E: 원본 바이트 참조 해제
    L->>L: 탐지, 선택 유형만 마스킹
    L->>S: PutObject masked/{job_id}/v1.*
    L-->>E: 탐지 결과, 텍스트 박스 좌표
    E->>D: UPDATE status=COMPLETED, version=1
    E-->>B: 결과 + 미리보기 Presigned URL
    B->>S: 미리보기 GET
```

Lambda 동기 호출 페이로드 상한은 6MB이고 Base64로 바꾸면 약 33% 커집니다. 그래서 바이너리 상한을 4MB로 두고, 이보다 큰 이미지는 EC2 메모리에서 장변 2,400px 이하 JPEG로 축소합니다. PDF는 축소하지 않고 4MB까지만 받습니다.

### 3.2 보정 적용

```mermaid
sequenceDiagram
    participant B as 브라우저
    participant E as EC2 (FastAPI)
    participant D as RDS
    participant L as Lambda
    participant S as S3

    B->>E: POST /api/v1/jobs/{id}/edits (base_version, edits)
    E->>D: 버전 확인 (불일치 시 409)
    E->>L: APPLY_EDITS (source_key, edits)
    L->>S: GetObject masked/{job_id}/v{n}.*
    L->>L: 영역 적용 (이미지 fillPoly, PDF Redaction)
    L->>S: PutObject masked/{job_id}/v{n+1}.*
    L-->>E: applied_count
    E->>D: UPDATE version=n+1
    E-->>B: 새 미리보기 Presigned URL
```

보정 대상은 원본이 아니라 이미 마스킹된 결과물입니다. PNG 결과물은 4MB를 넘을 수 있으므로 Base64로 주고받지 않고 Lambda가 S3에서 직접 읽습니다.

### 3.3 다운로드와 삭제

- **다운로드**: EC2가 최신 버전 키로 `attachment` Presigned URL(5분)을 발급하고, 브라우저가 S3에서 직접 받습니다.
- **삭제**: EC2가 `masked/{job_id}/` 아래 모든 버전을 삭제하고 RDS 상태를 `DELETED`로 바꿉니다.

## 4. 네트워크

| 리소스 | 배치 | 보안 그룹·정책 |
| :--- | :--- | :--- |
| EC2 | Public Subnet | 인바운드 443, 80(HTTPS 리다이렉트), 관리자 IP 한정 22 |
| RDS | Private Subnet | 5432를 EC2 보안 그룹에서만 허용 |
| Lambda | AWS 관리형 VPC (기본) | VPC에 넣지 않아 NAT Gateway 비용과 Cold Start를 줄임. RDS에는 직접 접속하지 않고 EC2가 DB 갱신을 전담 |
| S3 | - | 퍼블릭 액세스 4개 항목 전체 차단. 버킷 정책으로 `aws:SecureTransport=false` 요청 Deny |

## 5. IAM 최소 권한

| 주체 | 권한 | 대상 | 용도 |
| :--- | :--- | :--- | :--- |
| EC2 | `lambda:InvokeFunction` | 워커 함수 | 마스킹 호출 |
| EC2 | `s3:GetObject` | `masked/*` | Presigned URL 서명 |
| EC2 | `s3:DeleteObject`, `s3:ListBucket`(prefix `masked/`) | `masked/*` | 즉시 삭제 |
| EC2 | `secretsmanager:GetSecretValue` | DB 시크릿 | DB 접속 정보 |
| Lambda | `s3:PutObject` | `masked/*` | 결과 저장 |
| Lambda | `s3:GetObject` | `masked/*` | 보정 시 기존 결과물 읽기 |
| Lambda | CloudWatch Logs 쓰기 | 자기 로그 그룹 | 로깅 |

Lambda의 `s3:GetObject`는 마스킹이 끝난 결과물에만 해당하므로 원본 무저장 원칙과 충돌하지 않습니다.

## 6. S3

### 6.1 객체 구조

```text
masked/{job_id}/v1.png   # 자동 마스킹 결과
masked/{job_id}/v2.png   # 1차 보정 결과
masked/{job_id}/v3.png   # 2차 보정 결과
```

### 6.2 설정

| 항목 | 값 |
| :--- | :--- |
| 암호화 | SSE-S3 (`AES256`) 기본 암호화, 업로드 시에도 명시 |
| 퍼블릭 액세스 | 4개 항목 전체 차단 |
| 전송 | TLS 미사용 요청 Deny |
| Lifecycle | `masked/` 접두사 1일 후 삭제 |
| CORS | 서비스 도메인에서 `GET`만 허용 (PDF.js 로드와 Canvas 표시용) |
| Presigned URL | 미리보기 `inline`, 다운로드 `attachment`, 모두 5분 만료 |

S3 Lifecycle은 하루 단위로 동작해 실제 삭제가 24시간보다 늦을 수 있습니다. 서비스는 RDS `expires_at`을 기준으로 만료를 판단하고, 만료된 작업에는 URL을 발급하지 않습니다.
