# #3 기본 VPC EC2·RDS 보안 그룹

## 만든 것

기본 VPC(`vpc-01c8f793582c38b1d`, `us-east-1`)에 보안 그룹 2개를 만들었다. 새 VPC나 Subnet은 만들지 않았다.

| 이름 | ID | 인바운드 |
| :--- | :--- | :--- |
| `kusj-dl-18-ec2-sg` | `sg-09af8b9620ad4080d` | 80/tcp `0.0.0.0/0`, 22/tcp 관리자 공인 IP `/32` 한 건 |
| `kusj-dl-18-rds-sg` | `sg-075b2acb048e931aa` | 5432/tcp 소스가 `kusj-dl-18-ec2-sg`인 규칙 한 건 |

아웃바운드는 기본값(전체 허용)이다. 443은 열지 않았다.

## 80번을 `0.0.0.0/0`으로 연 이유

API Gateway HTTP API가 인터넷에서 EC2의 80번 포트로 퍼블릭 통합 호출을 한다. API Gateway의 출발 IP 대역은 고정할 수 없어서 소스를 좁힐 수 없다. 요청 검증은 EC2의 Nginx와 FastAPI에서 한다(구성 A).

## 기존 `kusj-dl-18-sg` 점검 (읽기만 함)

기존 그룹 `kusj-dl-18-sg`(`sg-0645582ffaedc5360`)는 수정하지 않았다. 80, 8080, 8000, 3000, 9080이 모두 `0.0.0.0/0`이다. 이 구성은 재사용하지 않고, 새 그룹을 EC2·RDS 구성의 기준으로 쓴다. 새 EC2에 새 그룹을 붙이는 일은 EC2 구성 이슈(#11)에서 한다.

## 재현

```powershell
powershell -NoProfile -File infra/scripts/setup-security-groups.ps1
# 22번에 열 IP를 직접 지정하려면
powershell -NoProfile -File infra/scripts/setup-security-groups.ps1 -AdminCidr 203.0.113.10/32
```

- 이미 있는 그룹과 규칙은 건너뛴다(여러 번 실행해도 안전).
- 공인 IP는 `https://checkip.amazonaws.com`으로 구한다. 구하지 못하면 22를 열지 않고 경고를 낸다.
- 만든 직후 약 1분은 태그가 붙지 않아 규칙 추가가 `ControlOnlyOwnResources`에 거부된다. 스크립트가 10초 간격으로 최대 12번 재시도한다.

## 검증 (완료 조건)

- 모든 리소스가 `us-east-1`의 `vpc-01c8f793582c38b1d`에 있다.
- 스크립트가 22, 5432 규칙에 `0.0.0.0/0`이 있으면 실패하도록 검사하며, 통과했다.
- 두 번째 실행에서 새로 만들어진 것이 없다.

## 관리자 IP 만료 계획

22번에 열린 IP는 만든 사람의 현재 공인 IP다. IP가 바뀌면 접속이 막히며, 스크립트를 다시 실행하면 새 IP 규칙이 추가된다. 이전 IP 규칙은 자동으로 지워지지 않는다. 필요 없어지면 아래 정리 명령으로 지운다. 이 계정에서는 RDS에 관리용 IP를 허용하지 않았다.

## 한계

- `ec2:CreateTags`가 `ControlOnlyOwnResources`로 명시 거부되어, 생성 시 태그 지정(`--tag-specifications`)을 쓸 수 없다. `username` 태그는 계정이 생성 후 자동으로 붙인다(약 1분 뒤).
- 공용 계정이라 팀원마다 공인 IP가 다르다. 22번은 스크립트를 실행한 사람의 IP만 열린다.

## 정리(삭제)

RDS 그룹을 먼저 지운다(EC2 그룹을 참조 중이다). 사용 중인 EC2나 RDS에 붙어 있으면 삭제되지 않는다.

```powershell
aws ec2 delete-security-group --region us-east-1 --group-id sg-075b2acb048e931aa
aws ec2 delete-security-group --region us-east-1 --group-id sg-09af8b9620ad4080d
```
