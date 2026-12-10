# #10 Lambda 함수 `kusj-dl-18-detect-worker`

## 만든 것

탐지 워커 Lambda를 zip 방식으로 만들었다. 실제 탐지 코드(#25)가 없어서 `infra/lambda-placeholder/lambda_function.py`를 올렸다. 이 코드는 입력을 기록하거나 반환하지 않고 `{"ok": true, "placeholder": true}`만 반환한다.

| 항목 | 값 |
| :--- | :--- |
| 이름, 리전 | `kusj-dl-18-detect-worker`, `us-east-1` |
| 패키지 | Zip (컨테이너 이미지, 레이어 없음) |
| 런타임 | `python3.12`, 핸들러 `lambda_function.lambda_handler` |
| 아키텍처, 메모리, 시간 | `arm64`, 3,008MB, 60초 |
| 역할 | 기존 `SafeRole-kusj-dl-18` (새 역할 없음) |
| 환경 변수 | `ORT_NUM_THREADS=2`, `MODEL_DIR=/var/task/models` |
| Function URL | 없음 (구성 A에서는 EC2가 `lambda:InvokeFunction`으로 호출) |
| 로그 그룹 | `/aws/lambda/kusj-dl-18-detect-worker`, 보존 7일 |

## 재현

```powershell
# 함수 생성 (있으면 설정만 같은 값으로 갱신)
powershell -NoProfile -File infra/scripts/create-lambda-function.ps1
# 코드 배포는 #8의 스크립트
powershell -NoProfile -File infra/scripts/deploy-lambda.ps1 -ZipPath <zip 경로>
```

생성 직후 약 1분은 `ControlOnlyOwnResources`에 의해 수정, 조회가 거부된다. 스크립트가 10초 간격으로 최대 12번 재시도한다(시험에서 4번 재시도 후 통과).

## 완료 조건 확인

| 조건 | 결과 |
| :--- | :--- |
| 생성, `arm64`, 3,008MB, 60초, 환경 변수, 레이어 없음 | 충족. `get-function-configuration`에서 확인 |
| 테스트 호출 | 자리표시자로 호출만 확인. `StatusCode 200`, `FunctionError None`, 응답 `{"ok": true, "placeholder": true}`. 호출 페이로드는 빈 객체 `{}`였고 개인정보를 쓰지 않았다 |
| `DETECT` 호출 시 `docs/06` 구조의 탐지 결과 JSON | **미충족.** 탐지 코드(#25)가 없다 |
| EC2 인스턴스 프로필로 같은 호출 | **미확인.** 이 단계에서 EC2를 만들거나 시작하지 않았다(#7 점검 때 확인) |
| 로그 보존 기간 설정 | 가능. `logs create-log-group`, `put-retention-policy` 성공, `describe-log-groups`에서 `retentionInDays=7` 확인 |
| 두 번 실행 | 두 번째 실행은 설정 갱신만 하고 성공 |

## 결정이 필요한 것

- `MODEL_DIR`의 값. `docs`에 정의가 없어서 zip 안의 `models` 폴더를 가정하고 `/var/task/models`로 두었다. AI 담당(#25)이 실제 위치를 정하면 `-ModelDir`로 다시 실행한다.
- 런타임은 `python3.12`로 두었다. 탐지 코드의 Python 버전과 맞는지 #25에서 확인한다.
- 보존 기간 7일은 임의 값이다. 개인정보를 로그에 남기지 않는 것이 전제이며, 필요하면 `-LogRetentionDays`로 바꾼다.

## 한계

- 로그 그룹은 스크립트가 미리 만든다. Lambda 첫 호출 때 만들어지는 로그 그룹은 보존 기간이 영구라서 먼저 만들어 보존 기간을 걸었다.
- 메모리 3,008MB는 이 계정 한도(`docs/10`)에 맞춘 값이다.

## 정리

```powershell
aws lambda delete-function --region us-east-1 --function-name kusj-dl-18-detect-worker
aws logs delete-log-group --region us-east-1 --log-group-name /aws/lambda/kusj-dl-18-detect-worker
```

삭제 권한은 시험하지 않았다. 레이어는 만들지 않았다(레이어 삭제 불가).
