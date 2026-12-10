# #12 S3 CORS (Amplify 도메인)

## 만든 것

결과 버킷 `kusj-dl-18-results`에 CORS 규칙 한 건을 설정했다.

| 항목 | 값 |
| :--- | :--- |
| 허용 Origin | `https://main.dnll8yggcu2wb.amplifyapp.com` 하나 (`*` 없음) |
| 허용 메서드 | `POST` |
| 허용 헤더 | `Content-Type` |
| 노출 헤더 | `ETag` |
| MaxAge | 3600초 |

Origin은 #63에서 확인한 Amplify 앱 기본 URL이다.

## 재현

```powershell
powershell -NoProfile -File infra/scripts/set-results-cors.ps1
# Amplify 도메인이 바뀐 경우
powershell -NoProfile -File infra/scripts/set-results-cors.ps1 -Origin https://<새 도메인>
```

-Origin을 생략하면 Amplify 앱의 기본 도메인에서 `https://main.<기본도메인>`을 만든다. 같은 설정을 덮어쓰므로 여러 번 실행해도 같다.

**Amplify 도메인이 바뀌면** 이 스크립트를 다시 실행하고, API Gateway CORS(#61)의 허용 Origin도 같이 고친다. 공통 `infra/README.md`는 이 이슈의 범위 밖이라 만들지 않았고, 이 문서가 기록 역할을 한다. README 정리는 별도로 한다.

## 검증 방법과 결과

브라우저로는 확인하지 못했다. 대신 `boto3`로 Presigned POST를 만들고 `curl`로 `Origin` 헤더를 붙여 보냈다. 이 방법은 브라우저가 보내는 요청과 S3의 CORS 판정을 같이 보지만, 브라우저 콘솔의 CORS 오류 유무는 실제로 보지 못했다.

Presigned POST 생성(`boto3`, 키 `results/cors-test/<uuid>.txt`, 조건 `content-length-range` 0~1024):

```python
r = s3.generate_presigned_post("kusj-dl-18-results", key,
        Fields={"Content-Type": "text/plain"},
        Conditions=[["content-length-range", 0, 1024], {"Content-Type": "text/plain"}], ExpiresIn=120)
```

| 요청 | 결과 |
| :--- | :--- |
| 허용 Origin으로 `POST` (본문은 문자열 `cors-test`) | `204`, `Access-Control-Allow-Origin: https://main.dnll8yggcu2wb.amplifyapp.com`, `Access-Control-Expose-Headers: ETag`, `x-amz-server-side-encryption: AES256` |
| 허용 Origin 프리플라이트(`OPTIONS`, `POST`, `content-type`) | `200`, `Access-Control-Allow-Origin`, `Access-Control-Allow-Methods: POST`, `Access-Control-Allow-Headers: content-type` |
| 다른 Origin(`https://evil.example.com`)으로 `POST` | 업로드는 되지만 `Access-Control-Allow-Origin` 헤더가 없다. 브라우저는 응답을 읽지 못한다 |
| 다른 Origin 프리플라이트 | `403 AccessForbidden` |
| 허용 Origin의 `PUT` 프리플라이트 | `403 AccessForbidden` |

시험 객체는 `aws s3 rm`으로 지웠다(내용에 개인정보 없음).

## 한계

- 브라우저 콘솔 확인은 못 했다. #61의 API와 `frontend/` 업로드 코드가 생긴 뒤 한 번 더 확인한다.
- CORS는 브라우저만 막는다. `curl`로는 Origin과 무관하게 서명된 URL만 있으면 올릴 수 있다. 접근 통제는 Presigned POST의 서명과 조건이 한다.
- `Access-Control-Allow-Credentials: true`는 S3가 붙인다.
- 이 PC에는 `boto3`가 없어 임시 폴더(`%TEMP%\kusj-boto3`)에 설치했다. 레포에는 의존성을 추가하지 않았다. `aws login` 자격 증명은 `aws configure export-credentials`로 환경 변수에 풀어서 썼고, 시험 후 지웠다.

## 정리

새로 만든 리소스는 없고 버킷에 CORS 설정을 추가했다. 되돌리려면 다음을 실행한다.

```powershell
aws s3api delete-bucket-cors --bucket kusj-dl-18-results --region us-east-1
```
