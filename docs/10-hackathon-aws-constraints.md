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
| RDS | 엔진은 MySQL 또는 PostgreSQL. 템플릿은 Free Tier(샌드박스). 생성 시 EC2 연결은 하지 않고 퍼블릭 액세스 허용. 단 이 계정은 인스턴스를 만들 수 없어 공유 인스턴스를 씀 ([6절](#6-실측-결과)) |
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

아래 항목은 기존 문서(서울 리전, Private Subnet, 컨테이너 Lambda 등)가 위 제한과 맞지 않던 지점입니다. 이슈 #62(구성 A 반영)에서 문서를 고쳤으며, 처리 결과를 함께 표시합니다. 근거는 [6절](#6-실측-결과)과 해당 문서에 있습니다.

| 기존 문서 내용 | 제한과의 충돌 | 상태 |
| :--- | :--- | :--- |
| 모든 리소스를 서울 리전(`ap-northeast-2`)에 고정 ([02](./02-privacy-compliance.md), [05](./05-api.md)) | 사용 가능한 리전은 `us-east-1`뿐 | 해소됨: `us-east-1` 사용, 서울 고정 폐기. **남음**: 국외 이전 서사와 운영 시 리전은 팀 결정 필요 ([02](./02-privacy-compliance.md)) |
| RDS PostgreSQL을 직접 만들어 Private Subnet에 두고 EC2 보안 그룹에서만 접근 | Private Subnet 권한이 없고 `rds:CreateDBInstance`가 거부됨 | 해소됨(변경): 공유 MySQL 8.4 인스턴스에 전용 DB를 만들어 사용 ([03](./03-architecture.md#4-네트워크), [07](./07-database.md#5-공유-mysql-인스턴스와-접속-정보)). **남음**: 3306이 인터넷에 열려 비밀번호가 유일한 방어선이고, 다른 팀이 같은 인스턴스를 씀 |
| Lambda 컨테이너 이미지 | ECR 접근이 `ControlOnlyOwnResources`로 명시적 거부됨 (실측) | 해소됨: zip 배포(ARM64, 압축 해제 250MB 이내, 모델 포함) ([04](./04-detection-pipeline.md)) |
| 서비스별 IAM 최소 권한 역할 | EC2와 Lambda가 `SafeInstanceProfile-kusj-dl-18`, `SafeRole-kusj-dl-18`만 사용 | 해소됨: 고정 역할 두 개로 변경. **남음**: 서비스별 권한 분리는 불가 ([03](./03-architecture.md#5-iam)) |
| CloudWatch 로그 기반 운영 | 모니터링 서비스 허용 목록에 없음. Lambda 기본 로그 외 사용 가능 여부 확인 필요 | 남음: 조회 가능 여부는 배포 후 확인하고, 불가하면 로컬 테스트로 대체 ([09](./09-testing-and-demo.md#31-cloudwatch-검증-방법)) |
| HTTPS와 도메인 ([01](./01-requirements.md) NFR-4) | ACM, Route 53, CloudFront, ELB를 쓸 수 없음 | 해소됨: Amplify와 API Gateway 기본 도메인이 TLS를 종단. 커스텀 도메인과 Let's Encrypt는 사용하지 않음 ([03](./03-architecture.md#4-네트워크)) |
| Secrets Manager로 DB 접속 정보 주입 | Secrets Manager, SSM Parameter 사용 불가 (실측) | 해소됨: EC2 `.env`로 주입 ([07](./07-database.md#5-공유-mysql-인스턴스와-접속-정보)) |
| EC2에서 Nginx로 직접 HTTPS 서비스 | 인증서를 발급할 수 없고, HTTPS 프론트가 HTTP EC2를 부르면 혼합 콘텐츠로 차단됨 | 해소됨: API Gateway HTTP API가 HTTPS를 종단. **남음**: 통합 타임아웃 30초, EC2 재시작 시 IP 변동 ([03](./03-architecture.md#41-알려진-한계)) |

## 6. 실측 결과

구성 A를 정하려고 이 계정에서 직접 확인한 결과입니다. 계정 정책은 바뀔 수 있으므로 배포 전에 다시 확인합니다.

| 항목 | 결과 |
| :--- | :--- |
| Lambda zip, ARM64, 3,008MB, 60초 | 생성 가능. 압축 해제 한도 250MB |
| Lambda 컨테이너(ECR) | 불가 (명시적 거부) |
| Lambda 생성 직후 수정·삭제·호출 | 약 1분 거부 (태그 부여 후 허용) |
| Lambda Function URL | 가능 |
| API Gateway HTTP API 통합 타임아웃 | 최대 30초. 초과하면 **`503 {"message":"Service Unavailable"}`**(약 30.6초, 504 아님) |
| API Gateway HTTP API 구성 | 생성 가능. `HTTP_PROXY` 통합, CORS 단일 Origin 설정, 4MB POST 통과. `ANY /{proxy+}`는 `OPTIONS` 프리플라이트가 백엔드로 가서 502가 되므로 `GET`, `POST`, `DELETE /{proxy+}`로 나눔 |
| Amplify 생성·zip 배포·HTTPS | 가능. **삭제 불가** |
| S3 암호화, Lifecycle, CORS, TLS 강제 정책, 퍼블릭 읽기, 웹사이트 호스팅 | 설정 가능 (웹사이트 호스팅은 HTTP만) |
| EC2 `t3.small` | 생성 가능 (허용 AMI + 프로필 + 키, 인스턴스 생성 시 `Name` 태그 지정 가능) |
| EC2 허용 AMI `ami-011b8ec6f167df73e` | Amazon Linux 2023. 4GB 스왑 파일이 켜져 있어 끄는 단계가 필요. 루트 볼륨은 스냅샷 크기 30GB라 20GB 이하 불가. 유휴 30분 뒤 인스턴스를 중지하는 `auto-shutdown.timer`가 있어 비활성화함(되돌리기: `sudo systemctl enable --now auto-shutdown.timer`) |
| EC2 `reboot` / 중지 후 시작 | `reboot`는 공인 IP 유지. 중지 후 시작은 공인 IP·DNS가 바뀜(`3.82.103.105` → `18.212.39.164`). 통합 URI 갱신 스크립트 한 번으로 복구. Nginx 자동 기동, 스왑 꺼짐, 타이머 비활성은 모두 유지됨 |
| EC2 `t3.medium`, `t3.large` | 거부 |
| Elastic IP | 불가 |
| Secrets Manager, SSM Parameter, ACM, Route 53 | 불가 |
| `rds:CreateDBInstance` | 허용 정책 없음으로 거부 |
| 공유 RDS `nxt-kusj-dl-3tier` | MySQL 8.4, 3306, 퍼블릭. 이 PC에서 TCP 연결 확인 |

위 결과에 따른 영향은 다음과 같습니다.

- 생성 직후 약 1분은 리소스에 태그가 붙지 않아 수정·삭제가 거부될 수 있으므로, 배포 스크립트에 대기와 재시도를 넣습니다.
- Amplify 앱은 삭제할 수 없으므로 새로 만들지 않고 기존 앱을 재사용합니다.
- `t3.medium`이 거부되어 EC2는 `t3.small`을 새로 만들어 씁니다(기존 `m5.large` 인스턴스는 쓰지 않음). 위 3절의 "`t3.nano`~`t3.medium`" 서술과 실측이 다르므로 실측을 따릅니다.
