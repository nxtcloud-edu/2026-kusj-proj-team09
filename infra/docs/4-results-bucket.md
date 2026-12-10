# #4 S3 결과 보관 버킷

## 만든 것

사용자가 보관을 선택한 마스킹 결과물만 저장하는 버킷 `kusj-dl-18-results`(`us-east-1`)를 만들었다.

| 설정 | 값 |
| :--- | :--- |
| 퍼블릭 액세스 차단 | 4항목 모두 `true` |
| 기본 암호화 | SSE-S3 (`AES256`) |
| 버킷 정책 | `aws:SecureTransport=false`인 모든 요청 Deny (버킷과 객체 모두) |
| Lifecycle | `results/` 접두사 객체 1일 후 삭제, 미완료 멀티파트 업로드 1일 후 정리 |
| CORS | 설정하지 않음. #12에서 설정 |

기존 버킷 `kusj-dl-18-s3`는 변경하지 않았다. 위치 조회(`get-bucket-location`)만 했다.

## 재현

```powershell
powershell -NoProfile -File infra/scripts/setup-results-bucket.ps1
```

- 버킷이 있으면 생성을 건너뛰고, 나머지 설정은 같은 값으로 다시 적용한다.
- 만든 직후 약 1분은 태그가 없어 설정 변경이 거부되므로 10초 간격으로 최대 12번 재시도한다.
- 스크립트 끝에서 완료 조건 3개를 검사하고, 하나라도 어긋나면 실패한다.

## 완료 조건 확인 방법

1. 직접 URL: `curl -s -o NUL -w '%{http_code}' https://kusj-dl-18-results.s3.us-east-1.amazonaws.com/results/does-not-exist.txt`는 `403`을 반환한다.
2. HTTP 거부: `aws s3api list-objects-v2 --bucket kusj-dl-18-results --endpoint-url http://s3.us-east-1.amazonaws.com --region us-east-1`은 `AccessDenied ... explicit deny in a resource-based policy`로 실패한다. 서명된 요청이 평문 HTTP로 나가도 정책의 Deny가 응답한다.
3. Lifecycle: `aws s3api get-bucket-lifecycle-configuration --bucket kusj-dl-18-results --region us-east-1`이 `expire-results-1day`(`results/`, 1일)를 반환한다.

## 한계

- 존재하지 않는 키를 익명으로 요청해 403을 확인했다. 퍼블릭 차단과 정책 때문에 존재하는 키도 익명 접근은 같은 결과다.
- Lifecycle 삭제는 만료일 이후 비동기로 일어난다. 객체가 정확히 24시간 뒤에 사라진다는 보장은 없다(UTC 자정 기준으로 처리됨).
- Lifecycle은 `results/` 접두사에만 걸린다. 다른 접두사에 쓰면 자동으로 지워지지 않는다.

## 정리(삭제)

버킷을 지우려면 객체를 먼저 비워야 한다. 다른 팀 버킷에는 쓰지 않는다.

```powershell
aws s3 rm s3://kusj-dl-18-results --recursive --region us-east-1
aws s3api delete-bucket --bucket kusj-dl-18-results --region us-east-1
```

삭제 권한 여부는 실제로 시험하지 않았다. 거부되면 계정 관리자에게 요청한다.
