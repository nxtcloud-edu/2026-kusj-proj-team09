# #8 Lambda zip 배포 스크립트

## 만든 것

`infra/scripts/deploy-lambda.ps1`: zip을 기존 Lambda 함수에 배포한다. ECR(컨테이너 이미지)과 레이어는 쓰지 않는다.

처리 순서:

1. 압축 해제 크기 검사. 250MB(`262,144,000` 바이트)를 넘으면 큰 항목 상위 10개를 출력하고 중단한다.
2. 함수 존재 확인(재시도 포함).
3. zip이 50MB 이하이면 `update-function-code --zip-file`로 직접 업로드, 초과이면 S3를 거친다.
4. `aws lambda wait function-updated-v2`로 완료 대기, 설정 요약 출력.

함수 생성은 이 스크립트가 하지 않는다(#10의 `create-lambda-function.ps1`).

## 사용법

```powershell
powershell -NoProfile -File infra/scripts/deploy-lambda.ps1 -ZipPath build\detect-worker.zip
# 다른 함수에 배포
powershell -NoProfile -File infra/scripts/deploy-lambda.ps1 -ZipPath x.zip -FunctionName kusj-dl-18-<이름>
```

| 인자 | 기본값 |
| :--- | :--- |
| `-FunctionName` | `kusj-dl-18-detect-worker` (`kusj-dl-18`로 시작해야 함) |
| `-StagingBucket` | `kusj-dl-18-results` |
| `-StagingPrefix` | `lambda-deploy/` (`results/`는 거부) |
| `-MaxRetry`, `-RetrySeconds` | 12번, 10초 |

생성 직후 약 1분은 태그가 없어 `ControlOnlyOwnResources`에 거부된다. 스크립트가 `AccessDenied` 계열 오류에서 대기하고 재시도하며, 상한(기본 약 2분)을 넘으면 오류를 그대로 낸다. 함수가 아예 없을 때도 같은 거부가 나므로 재시도를 다 쓴 뒤에 실패한다.

## S3 경유 시 사용하는 접두사 (결정 필요)

50MB 초과 zip은 결과 버킷 `kusj-dl-18-results`의 `lambda-deploy/` 접두사에 올렸다가 배포 후 스크립트가 지운다. 이 접두사에는 Lifecycle이 걸려 있지 않아서(`results/`에만 1일 규칙), 스크립트가 중간에 죽으면 객체가 남을 수 있다. 별도 버킷이나 `lambda-deploy/` 1일 Lifecycle 추가가 필요하면 결정이 필요하다. 이 이슈에서는 #4의 설정을 바꾸지 않았다.

## 완료 조건 확인 (`kusj-dl-18-detect-worker`로 시험)

시험 대상 함수는 #10 브랜치의 스크립트로 만든 것이다. 이 이슈의 선행 이슈 #3 외에 #10이 함께 있어야 재현할 수 있다.

| 조건 | 결과 |
| :--- | :--- |
| 샘플 zip 배포와 호출 | 충족. 407바이트 zip 배포 후 `invoke` 200, 응답 `{"ok": true, "placeholder": true}` |
| 같은 스크립트로 두 번째 배포 | 충족. 412바이트 zip으로 갱신, `CodeSha256`이 바뀌고 `LastUpdateStatus=Successful` |
| 250MB 초과 거부 | 충족. 더미 300MB 파일 zip(306KB)이 `압축 해제 크기 314,573,095 바이트`로 중단, 종료 코드 1, 함수는 바뀌지 않음 |
| 50MB 초과 S3 경유 | 충족. 무작위 60MB zip(62,924,691바이트)이 `s3://kusj-dl-18-results/lambda-deploy/...`를 거쳐 배포되고, 이후 해당 접두사에 객체가 남지 않음 |

시험 후 자리표시자 코드를 다시 배포했다(`CodeSize` 396, `invoke` 200).

## 한계

- 레이어 버전은 삭제 권한이 없어 이 스크립트에서 다루지 않는다.
- 크기 검사는 zip 항목의 압축 해제 크기 합계다. Lambda가 계산하는 `CodeSizeUnzipped`와 몇 바이트 차이가 날 수 있다.
- 한 번의 배포에서 zip 업로드는 `aws` CLI에 의존한다. 이 PC에서 `aws`가 PATH에 있어야 한다.

## 만든 리소스, 정리

이 이슈에서 새로 만든 영구 AWS 리소스는 없다. S3 임시 객체는 배포 후 삭제된다. 남은 객체가 있으면 다음으로 지운다.

```powershell
aws s3 rm s3://kusj-dl-18-results/lambda-deploy/ --recursive --region us-east-1
```
