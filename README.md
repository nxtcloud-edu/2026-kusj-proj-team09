# 하이브리드 개인정보 자동 마스킹 서비스

> 고려대학교 세종 AI 팀 프로젝트 · Team 09

한국어 문서와 이미지 속 개인정보(주민등록번호, 전화번호, 주소, 이름, 계좌번호, 얼굴 등)를 **원본을 서버에 두지 않고** 자동으로 가려 주는 웹 서비스입니다. 서버(AWS **EC2 · Lambda**, 프론트는 **Amplify**, 진입점은 **API Gateway**)는 개인정보 위치만 찾아 주고, 마스킹 합성은 사용자 브라우저에서 합니다. 모든 AI 추론은 외부 AI API 없이 Lambda 안에서 오픈소스 ONNX 모델로 수행하고, **S3 · RDS**는 선택 보관과 작업 기록에 씁니다.

## 목차

코드를 수정한 뒤 운영 환경에 반영하려면 [재배포 가이드](./docs/13-deploy-guide.md)에서 변경한 대상의 명령, 배포 확인 방법, 롤백 절차를 확인하세요.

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

- **원본 무저장**: 원본 파일은 브라우저 밖으로 나가지 않습니다. 서버는 EXIF를 뺀 분석용 사본을 메모리에서만 처리해 개인정보 영역의 좌표만 돌려주고, 결과 이미지를 만들거나 저장하지 않습니다.
- **페이지 단위 하이브리드 탐지**: 전자 PDF는 PDF 안의 글자 좌표를 그대로 쓰고, 스캔 PDF와 사진은 OCR, 개체명 인식(NER), 얼굴 탐지로 영역을 찾습니다.
- **즉시 반영되는 보정**: 마스킹 합성을 브라우저가 하므로 유형 켜고 끄기, 탐지 결과·텍스트 클릭(반자동), 브러시·박스(수동)가 서버 왕복 없이 바로 반영됩니다.

## 3. 타겟 사용자

| 사용자 | 시나리오 |
| :--- | :--- |
| 중고거래·커뮤니티 이용자 | 영수증, 보증서, 택배 송장의 성명·전화번호·상세 주소를 가려서 업로드 |
| 개인 서류 제출자 | 계약서, 주민등록등본, 통장 사본, 신분증 사본에서 주민번호 뒷자리·계좌번호·증명사진을 가려서 전송 |

## 4. 주요 기능

| 기능 | 설명 |
| :--- | :--- |
| 업로드 | PNG, JPEG, PDF 업로드. 원본은 브라우저에 두고 EXIF를 뺀 분석용 사본만 서버로 전송 |
| 자동 탐지 | 정규식, 앵커 키워드, NER, 얼굴·QR 탐지로 개인정보 영역 좌표를 계산 |
| 마스킹 유형 선택 | 주민번호, 전화번호, 생년월일, 이메일, 계좌번호, 카드번호, 이름, 주소, 얼굴, QR·바코드를 언제든 켜고 끄기 |
| 미리보기 | 원본 위에 마스킹을 즉시 합성해 표시, 유형별 건수 표시 |
| 반자동·수동 보정 | 탐지 결과·텍스트 클릭, 브러시와 박스, Undo/Redo |
| 다운로드 | 브라우저에서 원본 해상도로 합성한 결과 저장 |
| 작업 이력·보관·삭제 | 24시간 이내 작업 기록, 선택 시 결과물 24시간 보관, 즉시 삭제 |

전체 요구사항은 [01. 요구사항](./docs/01-requirements.md)에 있습니다.

## 5. 아키텍처

서버는 개인정보 영역의 **좌표만 계산**하고, 마스킹 합성과 결과 파일 생성은 **브라우저**가 합니다.

```mermaid
flowchart LR
    U["사용자 브라우저<br/>원본 보관 · 마스킹 합성"]

    subgraph AWS["AWS us-east-1"]
        A["Amplify Hosting<br/>정적 프론트<br/>(기본 도메인, HTTPS)"]
        G["API Gateway HTTP API<br/>HTTPS 종단 (기본 도메인)<br/>통합 타임아웃 30초"]
        subgraph VPC["기본 VPC (Public Subnet만 사용)"]
            N["EC2 t3.small<br/>Nginx + FastAPI"]
            R[("공유 RDS MySQL 8.4<br/>전용 DB · 퍼블릭 · TLS")]
        end
        L["Lambda (zip, ARM64)<br/>OCR · NER · 얼굴 탐지<br/>(좌표만 반환)"]
        S[("S3<br/>보관 결과물<br/>SSE-S3 · 1일 Lifecycle")]
    end

    U -- "정적 파일 (HTTPS)" --> A
    U -- "HTTPS (분석용 사본)" --> G
    G -- "HTTP 프록시 (80)" --> N
    N -- "작업 기록" --> R
    N -- "Invoke (RequestResponse)" --> L
    N -. "Presigned URL 서명 · 삭제" .-> S
    U -- "Presigned POST 업로드 · GET 다운로드<br/>(보관을 선택한 경우)" --> S
```

| 구성 요소 | 역할 |
| :--- | :--- |
| 브라우저 | 원본 보관, 분석용 사본 생성, 미리보기, 보정, 마스킹 합성, 결과 파일 생성 |
| Amplify | 정적 프론트엔드 호스팅 (기본 도메인, HTTPS) |
| API Gateway | HTTPS 종단, EC2로 프록시 (통합 타임아웃 30초) |
| EC2 | 웹 서빙, 업로드 검증, 작업 관리 API, Presigned URL 발급 |
| Lambda | 개인정보 탐지와 마스킹 다각형 계산 (요청 시에만 실행, 저장소 권한 없음) |
| S3 | 사용자가 보관을 선택한 결과물만 암호화 저장, 24시간 후 자동 삭제 |
| RDS | 작업 이력, 상태, 탐지 통계, 보관 여부 |

자세한 처리 흐름과 권한 설계는 [03. 시스템 아키텍처](./docs/03-architecture.md)를 참고하세요.

## 6. 기술 스택

| 영역 | 기술 |
| :--- | :--- |
| 프론트엔드 | HTML, CSS, JavaScript, Canvas, PDF.js, pdf-lib |
| 백엔드 | Python, FastAPI, MySQL 8, boto3 |
| AI 워커 | RapidOCR (PP-OCRv5 한국어), KoELECTRA NER (INT8 ONNX), YuNet, OpenCV, pypdfium2, ONNX Runtime |
| 인프라 | AWS Amplify, API Gateway (HTTP API), EC2, Lambda (ARM64 zip), S3, RDS, Nginx. 리전 `us-east-1` ([10](./docs/10-hackathon-aws-constraints.md)) |

## 7. 설계 문서

| 문서 | 내용 |
| :--- | :--- |
| [01. 요구사항](./docs/01-requirements.md) | 기능·비기능 요구사항, 마스킹 유형 |
| [02. 개인정보 보호 설계](./docs/02-privacy-compliance.md) | 법적 리스크 대응, 데이터 보관 정책, RAM 처리 규칙 |
| [03. 시스템 아키텍처](./docs/03-architecture.md) | AWS 구성, 처리 흐름, 네트워크, IAM, S3 |
| [04. 탐지 파이프라인](./docs/04-detection-pipeline.md) | PDF 분기, 모델, 3단계 탐지, 좌표 매핑 |
| [05. REST API](./docs/05-api.md) | 엔드포인트, 오류 코드, 좌표계 |
| [06. Lambda 내부 계약](./docs/06-lambda-contract.md) | EC2 ↔ Lambda 요청·응답 |
| [07. 데이터베이스](./docs/07-database.md) | 스키마, 상태 전이 |
| [08. 프론트엔드 UX](./docs/08-frontend-ux.md) | 화면 흐름, 보정 도구, 마스킹 합성 |
| [09. 테스트와 발표](./docs/09-testing-and-demo.md) | 완료 기준, 테스트 데이터셋, 발표 포인트 |
| [10. 해커톤 AWS 제한 사항](./docs/10-hackathon-aws-constraints.md) | 제공 계정의 권한 제한, 기존 설계와 충돌하는 지점 |
| [13. 배포 가이드](./docs/13-deploy-guide.md) | 프론트·백엔드·Lambda 재배포, DB 연결 확인, 롤백 |

읽는 순서와 문서 변경 규칙은 [docs/README.md](./docs/README.md)에 있습니다.

## 8. 디렉토리 구조

```text
.
├── docs/                      # 설계 문서
├── scripts/
│   └── export_ner_onnx.py     # KoELECTRA ONNX 변환 및 INT8 양자화 (로컬 1회)
├── lambda-worker/
│   ├── build_zip.*            # ARM64 Lambda zip 빌드 스크립트 (이름과 위치는 #25에서 확정)
│   ├── models/ner/            # model_int8.onnx, tokenizer.json, id2label.json
│   ├── pii_detector.py        # 정규식 + 앵커 + NER 탐지
│   ├── lambda_function.py     # 탐지 라우터, 마스킹 다각형 계산, 좌표 반환
│   └── tests/
├── infra/
│   └── scripts/               # AWS CLI 배포·복구 스크립트 (프론트 배포, API Gateway 통합 URI 갱신 등)
├── ec2-backend/
│   ├── requirements.txt
│   ├── main.py                # FastAPI: 검증, RDS/Lambda 연동, Presigned URL
│   ├── db.py                  # MySQL 커넥션 풀, 쿼리
│   └── schema.sql
└── frontend/
    ├── index.html             # 업로드, 유형 선택, 미리보기·보정, 이력
    ├── app.js                 # API 통신, 분석용 사본, 마스킹 합성, PDF 생성
    └── styles.css
```

## 9. 일정

| 주차 | 마일스톤 | 목표 |
| :--- | :--- | :--- |
| 1주차 | 설계 동결 및 기반 구축 | API·Lambda 계약 확정, 기본 VPC·S3·RDS 구성, 모델·좌표 프로토타입, 테스트 문서셋 |
| 2주차 | 핵심 모듈 병렬 구현 | IAM 역할 확인, 탐지 모듈, 백엔드 API(Mock Lambda), 업로드·분석용 사본·미리보기 UI |
| 3주차 | AWS 통합 연동 및 합성 | Lambda 배포, HTTPS, 실제 Lambda 연동, 보정 에디터, 브라우저 합성·다운로드, 결과 보관 |
| 4주차 | 보안 검증 및 발표 준비 | 보안 점검, 오탐/미탐 개선, 예외 처리·부하 테스트, 통합 QA, 발표 리허설 |

세부 태스크는 [GitHub Issues](https://github.com/nxtcloud-edu/2026-kusj-proj-team09/issues)와 [Projects](https://github.com/nxtcloud-edu/2026-kusj-proj-team09/projects)에서 관리합니다.

## 10. 협업 방식

브랜치, PR, 커밋 규칙은 [CONTRIBUTING.md](./CONTRIBUTING.md)를 따릅니다. 핵심은 다음과 같습니다.

- 작업 브랜치(`feat|fix|docs|chore/#이슈번호-설명`)는 `dev`에서 만들고 `dev`로 PR을 열어 병합합니다. PR 없는 직접 병합은 아주 간단한 수정에만 허용합니다.
- `main`에는 직접 병합할 수 없고 `dev` → `main` PR만 허용합니다.
- API나 Lambda 계약을 바꿀 때는 `docs/`를 같은 PR에서 함께 고칩니다.
- 실제 개인정보가 담긴 파일, AWS 키, DB 비밀번호는 커밋하지 않습니다.
