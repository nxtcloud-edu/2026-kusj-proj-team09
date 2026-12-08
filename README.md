# 하이브리드 개인정보 자동 마스킹 서비스

> 고려대학교 세종 AI 팀 프로젝트 · Team 09

한국어 문서와 이미지 속 개인정보(주민등록번호, 전화번호, 주소, 이름, 계좌번호, 얼굴 등)를 **원본을 저장하지 않고** 자동으로 가려 주는 웹 서비스입니다. AWS **EC2 · Lambda · S3 · RDS**를 역할별로 나눠 구성하고, 모든 AI 추론은 서울 리전 Lambda 안에서 오픈소스 ONNX 모델로 수행합니다.

## 목차

1. [배경과 문제](#1-배경과-문제)
2. [핵심 가치](#2-핵심-가치)
3. [타겟 사용자](#3-타겟-사용자)
4. [주요 기능](#4-주요-기능)
5. [아키텍처](#5-아키텍처)
6. [기술 스택](#6-기술-스택)
7. [설계 문서](#7-설계-문서)
8. [디렉토리 구조](#8-디렉토리-구조)
9. [일정](#9-일정)
10. [협업 방식](#10-협업-방식)

## 1. 배경과 문제

중고거래 영수증, 택배 송장, 부동산 계약서, 증명서, 신분증 사본을 공유하거나 온라인에 올릴 때 개인정보가 노출되기 쉽습니다. 기존 선택지에는 다음과 같은 한계가 있습니다.

| 구분 | 한계 |
| :--- | :--- |
| 기업용 비식별화 솔루션 | 공공·금융권 대량 문서용 고가 제품이라 개인이 가볍게 쓰기 어렵다. |
| 개인용 모자이크 앱 | 얼굴만 자동 탐지하거나 손으로 직접 문질러야 한다. 한국어 문서의 주민번호·주소·이름·전화번호를 자동으로 가려 주는 가벼운 웹 서비스가 없다. |
| 클라우드 업로드 불안 | 원본이 서버 디스크에 남거나 해외 AI API로 전송되어 유출될 수 있다는 우려가 크다. |

## 2. 핵심 가치

- **원본 무저장**: 원본 파일은 디스크와 S3에 기록하지 않고 Lambda 메모리 안에서만 마스킹한 뒤 즉시 파기합니다.
- **페이지 단위 하이브리드 마스킹**: 전자 PDF는 텍스트 자체를 Redaction으로 삭제하고, 스캔 PDF와 사진은 OCR, 개체명 인식(NER), 얼굴 탐지로 찾아 복구할 수 없는 단색으로 덮습니다.
- **사용자 보정**: AI가 놓친 영역은 미리보기에서 클릭(반자동)하거나 브러시·박스로 직접 칠해서(수동) 추가로 가립니다. 보정도 서버에서 실제로 적용합니다.

## 3. 타겟 사용자

| 사용자 | 시나리오 |
| :--- | :--- |
| 중고거래·커뮤니티 이용자 | 영수증, 보증서, 택배 송장의 성명·전화번호·상세 주소를 가려서 업로드 |
| 개인 서류 제출자 | 계약서, 주민등록등본, 통장 사본, 신분증 사본에서 주민번호 뒷자리·계좌번호·증명사진을 가려서 전송 |

## 4. 주요 기능

| 기능 | 설명 |
| :--- | :--- |
| 업로드 | PNG, JPEG, PDF 업로드 |
| 마스킹 유형 선택 | 주민번호, 전화번호, 생년월일, 이메일, 계좌번호, 카드번호, 이름, 주소, 얼굴, QR·바코드 중 선택 |
| 자동 마스킹 | 정규식, 앵커 키워드, NER, 얼굴·QR 탐지로 찾아 검은색 단색으로 마스킹 |
| 미리보기 | 페이지별 결과와 마스킹 영역, 유형별 건수 표시 |
| 반자동·수동 보정 | 탐지 후보·텍스트 클릭, 브러시와 박스, Undo/Redo |
| 다운로드 | 보정까지 반영된 최신 결과 다운로드 |
| 작업 이력·삭제 | 24시간 이내 작업 다시 열기, 즉시 삭제 |

전체 요구사항은 [01. 요구사항](./docs/01-requirements.md)에 있습니다.

## 5. 아키텍처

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

| 서비스 | 역할 |
| :--- | :--- |
| EC2 | 웹 서빙, 업로드 검증, 리사이징, 작업 관리 API |
| Lambda | 개인정보 탐지·마스킹, 보정 적용 (요청 시에만 실행, 무상태) |
| S3 | 마스킹 결과물만 암호화 저장, 24시간 후 자동 삭제 |
| RDS | 작업 이력, 상태, 버전 |

자세한 처리 흐름과 권한 설계는 [03. 시스템 아키텍처](./docs/03-architecture.md)를 참고하세요.

## 6. 기술 스택

| 영역 | 기술 |
| :--- | :--- |
| 프론트엔드 | HTML, CSS, JavaScript, Canvas, PDF.js |
| 백엔드 | Python, FastAPI, PostgreSQL, boto3 |
| AI 워커 | RapidOCR (PP-OCRv5 한국어), KoELECTRA NER (INT8 ONNX), YuNet, OpenCV, PyMuPDF, ONNX Runtime |
| 인프라 | AWS EC2, Lambda (ARM64 컨테이너), S3, RDS, ECR, Secrets Manager, Nginx, Let's Encrypt |

## 7. 설계 문서

| 문서 | 내용 |
| :--- | :--- |
| [01. 요구사항](./docs/01-requirements.md) | 기능·비기능 요구사항, 마스킹 유형 |
| [02. 개인정보 보호 설계](./docs/02-privacy-compliance.md) | 법적 리스크 대응, 데이터 보관 정책, RAM 처리 규칙 |
| [03. 시스템 아키텍처](./docs/03-architecture.md) | AWS 구성, 처리 흐름, 네트워크, IAM, S3 |
| [04. 탐지·마스킹 파이프라인](./docs/04-detection-pipeline.md) | PDF 분기, 모델, 3단계 탐지, 좌표 매핑 |
| [05. REST API](./docs/05-api.md) | 엔드포인트, 오류 코드, 좌표계 |
| [06. Lambda 내부 계약](./docs/06-lambda-contract.md) | EC2 ↔ Lambda 요청·응답 |
| [07. 데이터베이스](./docs/07-database.md) | 스키마, 상태 전이 |
| [08. 프론트엔드 UX](./docs/08-frontend-ux.md) | 화면 흐름, 보정 도구 |
| [09. 테스트와 발표](./docs/09-testing-and-demo.md) | 완료 기준, 테스트 데이터셋, 발표 포인트 |

읽는 순서와 문서 변경 규칙은 [docs/README.md](./docs/README.md)에 있습니다.

## 8. 디렉토리 구조

```text
.
├── docs/                      # 설계 문서
├── scripts/
│   └── export_ner_onnx.py     # KoELECTRA ONNX 변환 및 INT8 양자화 (로컬 1회)
├── lambda-worker/
│   ├── Dockerfile             # ARM64 Lambda 컨테이너
│   ├── models/ner/            # model_int8.onnx, tokenizer.json, id2label.json
│   ├── pii_detector.py        # 정규식 + 앵커 + NER 탐지
│   ├── lambda_function.py     # 자동 마스킹, 보정 적용, S3 저장
│   └── tests/
├── ec2-backend/
│   ├── requirements.txt
│   ├── main.py                # FastAPI: 검증, 리사이징, RDS/Lambda/S3 연동
│   ├── db.py                  # PostgreSQL 커넥션 풀, 쿼리
│   └── schema.sql
└── frontend/
    ├── index.html             # 업로드, 유형 선택, 미리보기·보정, 이력
    ├── app.js
    └── styles.css
```

## 9. 일정

| 주차 | 마일스톤 | 목표 |
| :--- | :--- | :--- |
| 1주차 | 설계 동결 및 기반 구축 | API·Lambda 계약 확정, VPC/S3/RDS 구성, 모델 프로토타입, 테스트 문서셋 |
| 2주차 | 핵심 모듈 병렬 구현 | IAM/ECR, 탐지·마스킹 모듈, 백엔드 API(Mock Lambda), 업로드·유형 선택·미리보기 UI |
| 3주차 | AWS 통합 연동 및 보정 | Lambda 배포, HTTPS, 실제 Lambda/S3 연동, 보정 API와 보정 에디터 |
| 4주차 | 보안 검증 및 발표 준비 | 보안 점검, 오탐/미탐 개선, 예외 처리·부하 테스트, 통합 QA, 발표 리허설 |

세부 태스크는 [GitHub Issues](https://github.com/nxtcloud-edu/2026-kusj-proj-team09/issues)와 [Projects](https://github.com/nxtcloud-edu/2026-kusj-proj-team09/projects)에서 관리합니다.

## 10. 협업 방식

- **브랜치**
  - `main`: 발표·배포용 안정 버전. 마일스톤이 끝날 때 `dev`에서 병합합니다.
  - `dev`: 개발 통합 브랜치.
  - `feat/#이슈번호-설명`, `fix/#이슈번호-설명`: `dev`에서 만들고 `dev`로 PR을 엽니다.
- **이슈**: 모든 작업은 Issue로 등록하고 영역 라벨과 마일스톤을 지정합니다.
- **PR**: 본문에 `Closes #이슈번호`를 적고 1명 이상 리뷰 후 병합합니다.
- **설계 변경**: API나 Lambda 계약을 바꿀 때는 `docs/`를 같은 PR에서 함께 고칩니다.
- **테스트 데이터**: 실제 개인정보가 담긴 파일은 절대 커밋하지 않습니다.
- **비밀 정보**: AWS 키, DB 비밀번호는 코드와 로그에 넣지 않고 환경 변수나 Secrets Manager로 주입합니다.
