# 백엔드 오프라인 검증 결과 (#36, #38, #39)

백엔드 테스트 **51개 통과, 실환경 RDS 테스트 1개 건너뜀**. pytest가 별도로 집계한 하위 사례 35개도 통과했다. 전체 실행 시간은 6.50초였다. Windows, Python 3.10.5, pytest 9.2.0, FastAPI 0.162.5, Starlette 1.7.0, python-multipart 0.0.32 환경에서 측정했다. 테스트 클라이언트와 OpenTelemetry 의존성에서 사용 중단 경고가 각각 1건 발생했다.

| 검증 대상 | 입력과 관찰 결과 |
|---|---|
| CORS | 허용 출처에서 `POST`와 `Content-Type, X-Client-Id`로 보낸 사전 요청은 200과 해당 출처를 반환했다. 출처 뒤에 다른 도메인을 붙이거나 미허용 헤더·메서드를 요청하면 400이었다. 미허용 출처의 일반 요청에도 허용 출처 헤더가 없었다. |
| 파일 검증 | 실행 파일을 PNG로 위장하면 415, 빈 파일·잘린 PNG/PDF·프레임 없는 JPEG는 422였다. 암호화 표식이 있는 합성 PDF와 11페이지 합성 PDF는 각각 422와 전용 오류 코드를 반환했다. 잘못된 multipart 요청은 400이었다. |
| 크기·임시 저장 | 4 MiB까지 통과하고 1바이트 초과 시 413이었다. 본문 길이를 누락하거나 실제보다 작게 선언해도 스트리밍 제한이 적용됐고 임시 파일의 디스크 전환 호출은 0회였다. |
| Lambda 실패 | SDK 읽기 타임아웃과 함수 실행 시간 초과는 504 및 `WORKER_TIMEOUT`, 함수 내부 오류·잘못된 응답은 502 및 `WORKER_ERROR`였다. 작업 실패 갱신 함수에 같은 오류 코드가 전달됐다. |
| 결과 보관 | S3 대역이 받은 POST 정책은 작업별 고정 키, MIME, AES256, 1바이트~20 MiB, 300초 만료였다. 완료 시 HeadObject의 크기·MIME·암호화를 확인했다. 확장자와 MIME 불일치, MIME 누락, 암호화 방식 불일치에서는 400을 반환하고 보관 메타데이터를 쓰지 않았다. |
| 로그 | 합성 파일명, 본문 표식, 클라이언트 ID, 경로·쿼리 입력, 예외 메시지가 감사 로그에 없는지 검사했다. 라우트 템플릿만 기록하며 처리 중 예외를 ASGI 서버로 다시 던지지 않는다. |

## 동시 요청과 호출 계약

한 ASGI 이벤트 루프에서 서로 다른 클라이언트 16개가 서로 다른 너비의 합성 이미지로 작업을 요청했다. 실제 EC2 호출 코드가 생성한 JSON을 SDK 대역이 저장소의 `lambda-worker/lambda_function.py`에 그대로 전달했다. 실제 핸들러가 Base64를 풀고 응답을 조립했다. 탐지 함수 안에서 16개 요청이 모두 도달할 때까지 기다려 동시 실행을 확인했다. 모델, 네트워크, DB 쓰기는 대역으로 교체했다.

**16건 모두 201, 서로 다른 작업 ID 16개, 생성·완료 기록 각각 16건**이었다. 응답의 이미지 너비와 기록의 클라이언트 ID가 요청별로 일치했다. pytest가 측정한 이 테스트의 호출 구간은 2.34초다. 실환경 처리량과 모델 추론 지연은 별도 측정이 필요하다.

요청은 `RequestResponse` 방식이며 `action=DETECT`, `job_id`, `file_type`(IMAGE/PDF), `file_base64`를 전달한다. 성공 응답에서 `pipeline_mode`, `page_count`, `pages`, `summary`, `detections`, `text_boxes`를 읽는다. 실패 응답은 `ok=false`와 `error_code`를 사용한다.

## 재현

백엔드 의존성과 pytest가 설치된 가상환경에서 저장소 루트를 작업 디렉터리로 사용한다. 아래 설정은 로컬 환경 파일 로딩과 실환경 테스트를 끄고 기본 CORS 및 로컬 탐지 대역을 선택한다.

```powershell
$env:PYTHON_DOTENV_DISABLED = '1'
$env:RUN_LIVE_DB_TEST = '0'
$env:AWS_EC2_METADATA_DISABLED = 'true'
$env:LAMBDA_FUNCTION_NAME = ' '
$env:CORS_ALLOW_ORIGINS = ' '
python -m pytest ec2-backend -q --durations=5 -p no:cacheprovider
```

## 배포 설정과 남은 실환경 확인

- 백엔드는 프로세스 환경, 루트 `.env`, 백엔드 `.env` 순으로 설정을 우선한다. `CORS_ALLOW_ORIGINS`가 비어 있으면 정확히 `https://main.dnll8yggcu2wb.amplifyapp.com`을 허용한다. 값을 지정하면 쉼표로 구분한 HTTPS 출처만 허용하고 와일드카드는 시작 시 거부한다.
- 배포 시 `LAMBDA_FUNCTION_NAME`에 실제 함수 이름이 있어야 한다. 비어 있으면 로컬 모의 결과를 반환한다. 함수와 버킷은 `AWS_REGION`(기본 `us-east-1`)과 `S3_BUCKET`을 확인한다. Lambda SDK 설정은 연결 10초, 읽기 75초, 자동 재시도 0회다.
- 배포 후 Amplify 브라우저에서 API 사전 요청과 합성 문서 처리를 확인한다. 실제 Lambda의 IAM 권한·콜드 스타트·탐지 결과·동시 지연, RDS의 TLS 연결과 상태 전이, S3의 실제 서명 검증·버킷 CORS·만료 및 삭제는 이번 실행 범위 밖이다. 프록시와 운영 로그의 민감 입력 비노출도 배포 환경에서 확인해야 한다.
