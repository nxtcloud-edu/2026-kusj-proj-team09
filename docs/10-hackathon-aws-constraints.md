# 10. 해커톤 AWS 제한 사항

해커톤 운영진이 제공한 AWS 계정의 권한 제한입니다. 과도한 과금과 다른 참가자 자원 삭제 같은 사고를 막으려고 둔 제한이며, 인프라 설계와 배포 작업은 이 문서를 먼저 확인합니다.

> 해커톤 심사는 서버가 죽지 않는지가 아니라, 서버가 죽을 만큼 사용자가 몰릴 아이디어인지를 봅니다. 서버 구성에 쓸 시간에 핵심 기능 하나를 더 다듬습니다.
>
> - "Make something people want." (Y Combinator)
> - "Premature optimization is the root of all evil." (도널드 커누스)
> - 참고: [당신은 구글이 아닙니다 (You Are Not Google)](https://news.hada.io/topic?id=20401)

## 1. 내 계정 정보

| 항목 | 값 |
| :--- | :--- |
| username | `kusj-dl-18` |
| EC2 인스턴스 프로필 | `SafeInstanceProfile-kusj-dl-18` |
| EC2 외 서비스용 IAM 역할 (예: Lambda) | `SafeRole-kusj-dl-18` |
| 기본 리전 | `us-east-1` (버지니아 북부) |
| 접근 방법 | AWS CLI (에이전트도 CLI로 접근) |

## 2. 제공하지 않는 권한

아래 분류의 AWS 서비스는 권한이 없습니다. 괄호 안은 해당하는 서비스 예시입니다.

| 분류 | 서비스 예시 |
| :--- | :--- |
| 회원가입 및 로그인 | Cognito |
| 도메인 | Route 53 |
| HTTPS 인증서 | ACM |
| CI/CD | CodeDeploy, CodeBuild, GitHub Actions, Access Key |
| 캐싱 | ElastiCache, CloudFront |
| 고가용성, 확장성 | ELB, ASG, DB Cluster |
| VPC | Private Subnet, Routing Table, VPC Endpoint |
| 분산 시스템 | EKS, MSK |
| 모니터링 | Grafana, Prometheus |
| Foundation Model 고급 기능 | Fine-tuning, Provisioned Throughput |

## 3. 사용 가능한 서비스와 조건

사용 가능한 서비스는 **EC2, Lambda, RDS, DynamoDB, S3, API Gateway, Amplify, SQS, SNS**입니다.

| 항목 | 조건 |
| :--- | :--- |
| 자원 관리 범위 | 내가 만든 리소스만 중지, 시작, 삭제할 수 있음 |
| 리전 | `us-east-1`만 사용 가능. 다른 리전은 활동 제한. 동작이 이상하면 리전부터 확인 |
| Bedrock | 미국 전 리전에서 사용 가능. 모델 추론 프로필(inference profile) ID는 `us`로 시작 |
| EC2 | 인스턴스 타입은 `t3.nano`~`t3.medium`. 생성 후 인스턴스 프로필을 `SafeInstanceProfile-kusj-dl-18`로 교체 |
| RDS | 엔진은 MySQL 또는 PostgreSQL. 템플릿은 Free Tier(샌드박스). 생성 시 EC2 연결은 하지 않고 퍼블릭 액세스 허용 |
| Lambda | 함수 생성 시 새 역할을 만들지 않고 기존 역할 `SafeRole-kusj-dl-18` 선택. 함수 이름은 `kusj-dl-18`로 시작. 최초 생성 직후 5초 정도 지연이 있으며, 새로고침하면 정상 접근 |
| S3 | 버킷 이름은 항상 `kusj-dl-18`로 시작 |
| Access Key | 발급 불가. 자원에 IAM 역할을 연결해서 사용 |
| Cloud9 | 인스턴스 타입은 `t2.micro`, `t3.small`, `m5.large` |

### 3.1 이름 규칙 요약

| 자원 | 규칙 | 예시 |
| :--- | :--- | :--- |
| S3 버킷 | `kusj-dl-18`로 시작 | `kusj-dl-18-results` |
| Lambda 함수 | `kusj-dl-18`로 시작 | `kusj-dl-18-detect-worker` |

### 3.2 권한 부여 방식

Access Key를 쓰지 않으므로 코드와 설정에 자격 증명을 넣지 않습니다. 실행 주체에 따라 역할을 연결합니다.

| 실행 주체 | 연결할 역할 |
| :--- | :--- |
| EC2 | `SafeInstanceProfile-kusj-dl-18` (인스턴스 프로필) |
| EC2 외 (예: Lambda) | `SafeRole-kusj-dl-18` |

## 4. 추가 권한 요청

필요한 권한이 더 있으면 999 채널로 문의합니다. 모든 요청이 승인되지는 않습니다.

## 5. 기존 설계와 어긋나는 부분

아래 항목은 [03. 시스템 아키텍처](./03-architecture.md) 등 기존 문서가 위 제한과 맞지 않을 수 있는 지점입니다. 이 문서는 제한만 기록하며, 설계 변경은 별도 PR로 합니다.

| 기존 문서 내용 | 제한과의 충돌 |
| :--- | :--- |
| 모든 리소스를 서울 리전(`ap-northeast-2`)에 고정 ([02](./02-privacy-compliance.md), [05](./05-api.md)) | 사용 가능한 리전은 `us-east-1`뿐 |
| RDS를 Private Subnet에 두고 EC2 보안 그룹에서만 접근 ([03](./03-architecture.md) 4절) | Private Subnet 권한이 없고 RDS는 퍼블릭 액세스로 생성 |
| Lambda 컨테이너 이미지 | 허용 서비스 목록에 컨테이너 레지스트리(ECR)가 없음. 사용 가능 여부 확인 필요 |
| 서비스별 IAM 최소 권한 역할 ([03](./03-architecture.md) 5절) | EC2와 Lambda가 `SafeInstanceProfile-kusj-dl-18`, `SafeRole-kusj-dl-18`만 사용 |
| CloudWatch 로그 기반 운영 | 모니터링 서비스 허용 목록에 없음. Lambda 기본 로그 외 사용 가능 여부 확인 필요 |
| HTTPS와 도메인 ([01](./01-requirements.md) NFR-4) | ACM, Route 53, CloudFront, ELB를 쓸 수 없음. 전 구간 HTTPS를 맞출 방법은 API Gateway 또는 Amplify 사용 등으로 별도 검토 필요 |
