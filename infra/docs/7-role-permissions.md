# #7 EC2, Lambda 역할 권한 점검

역할을 만들 수 없어서 기존 역할로 필요한 동작이 되는지 EC2에서 직접 시험해 기록한다. 이 문서의 산출물은 점검 결과다. 정책 JSON은 없다.

## 점검 방법

EC2 `kusj-dl-18-api`(`i-024cd28c383781dac`, 인스턴스 프로필 `SafeInstanceProfile-kusj-dl-18`)에 SSH로 올려 실행했다.

```powershell
# 로컬에서 (SSH 키는 %USERPROFILE%\.ssh\kusj-dl-18-key.pem)
scp -i $k infra/scripts/check-ec2-permissions.sh ec2-user@<EC2 공인 IP>:/tmp/
ssh -i $k ec2-user@<EC2 공인 IP> 'bash /tmp/check-ec2-permissions.sh; rm /tmp/check-ec2-permissions.sh'
```

파이프(`ssh ... 'bash -s' < 파일`)는 한글이 깨져서 쓰지 않는다. 스크립트는 자격 증명 값을 출력하지 않고 12자리 계정 ID를 `<ACCOUNT_ID>`로 가린다. Lambda 호출 페이로드는 빈 객체 `{}`이고 응답 본문은 기록하지 않는다. 점검용 객체는 `results/_probe/<uuid>.txt` 키에 만들고 마지막에 지운다(삭제 후 `results/_probe/` 목록이 비어 있음을 확인했다).

## 결과

| 점검 항목 | 결과 | 근거 |
| :--- | :--- | :--- |
| `sts:GetCallerIdentity`가 EC2의 역할로 나옴 | 가능 | `assumed-role/SafeRole-kusj-dl-18/<인스턴스 ID>` |
| `lambda:InvokeFunction`으로 `kusj-dl-18-detect-worker` 호출 | 가능 | `StatusCode=200 FunctionError=None` |
| S3 Presigned POST 업로드(`results/_probe/`) | 가능 | `HTTP 204`, 서버 쪽 암호화 AES256 |
| S3 `HeadObject` | 가능 | 크기, `AES256` 반환 |
| S3 Presigned GET | 가능 | `HTTP 200`, 올린 내용과 일치 |
| S3 `DeleteObject` | 가능 | 삭제 후 `HeadObject` 404 |
| Lambda 실행 로그가 CloudWatch Logs에 기록됨 | 가능 | 호출의 RequestId가 든 로그 이벤트가 `/aws/lambda/kusj-dl-18-detect-worker`에서 조회됨. EC2 역할로 로그 읽기도 가능 |

5개 동작(역할, Lambda 호출, S3 업로드·조회·삭제, 로그 기록) 모두 가능해서 999 채널에 요청할 항목은 없다.

## 발견한 사실

- `SafeInstanceProfile-kusj-dl-18`은 이름과 달리 안의 역할이 **`SafeRole-kusj-dl-18`**이다(Lambda 실행 역할과 같다). 이슈 #7 본문은 EC2 역할을 `SafeInstanceProfile`로 적었으나 실제 `GetCallerIdentity`는 `SafeRole-kusj-dl-18`로 나온다. EC2와 Lambda가 같은 권한을 갖는다.
- 그래서 Lambda 코드가 S3에 접근하지 못하게 막는 것은 IAM이 아니라 코드 규칙이다.
- EC2에서 `aws`와 `boto3`(Python 3.12)가 기본으로 깔려 있었다.
- CloudWatch Logs의 요청 ID 필터(`--filter-pattern`)는 호출 직후에 0건을 돌려줬다. 점검 스크립트는 호출 이후 이벤트를 받아 요청 ID를 `grep`한다.
- 이 점검에서 확인하지 않은 것: `s3:ListBucket`, `results/` 밖 접두사 접근, 다른 팀 버킷 접근 가능 여부(목록 권한이 있다면 위험). 확인은 하지 않았다.

## Lambda 코드 리뷰: S3, boto3 접근 없음

- `lambda-worker/` 코드에서 `boto3`, `botocore`, `s3://`, `get_object`, `put_object`를 `git grep`으로 찾았으나 테스트 파일 외에는 없다.
- `lambda-worker/tests/test_lambda_function.py`의 `test_S3_boto3_코드가_없다`가 코드와 `requirements.txt`에 대해 같은 규칙을 강제한다.
- 이슈의 "역할이 IAM으로 강제하지 못하므로 코드 규칙으로 보장" 항목은 이 테스트로 충족한다. 단, 테스트를 CI에서 돌리는지는 확인하지 않았다.

## 한계

- 점검 시점의 스냅샷이다. 계정 정책(`ControlOnlyOwnResources` 등)이나 역할이 바뀌면 다시 실행한다.
- EC2의 SSH 키와 프로필은 팀이 공유하는 계정 하나의 것이다.
- 점검 중 `kusj-dl-18-detect-worker`를 여러 번(5회 안팎) 호출했다(빈 페이로드). AI 담당이 코드를 갱신하는 중이면 응답이 다를 수 있다.

## 정리

점검용 객체는 스크립트가 지운다. 남은 경우:

```bash
aws s3 rm s3://kusj-dl-18-results/results/_probe/ --recursive --region us-east-1
```
