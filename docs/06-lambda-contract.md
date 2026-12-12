# 06. Lambda 내부 계약

EC2 백엔드와 Lambda 워커 사이의 요청·응답 형식입니다. 1주차에 동결해 백엔드와 AI 워커가 서로 기다리지 않고 개발합니다. 백엔드는 이 형식대로 Mock 응답을 만들어 먼저 개발합니다.

Lambda는 탐지만 하고 좌표를 반환합니다. 이미지를 수정하거나 S3에 저장하지 않습니다.

## 문서별 추천과 선택형 마스킹

워커가 페이지별로 문서 종류를 판단하면 `pages[].preset`에 코드만 담습니다. 앞 200자에서 제목을 찾거나 서로 다른 단서가 2개 이상인 단독 최고점을 선택합니다. 판단이 어려우면 키를 생략합니다. 프런트엔드에서 추천을 적용하면 현재 페이지에 마스크를 추가하고, 실행 취소로 이전 선택을 복구할 수 있습니다.

| 코드 | 문서 | 추가로 확인할 항목 |
|---|---|---|
| ID / FAMILY | 신분증 / 가족관계증명서 | 면허번호, 생년월일, 등록기준지 |
| SHIPPING | 택배 송장 | 반복 인쇄된 송장번호와 상세주소 |
| FINANCE / LEASE | 금융·급여 / 부동산 계약 | 급여, 보증금, 계약일 |
| RESUME / SCHOOL | 이력서 / 학교 서류 | 기관, 직위·학과, 학번, 사번 |
| MEDICAL / TRAVEL | 의료 / 여행·예약 | 진료일, 예약 일시. 진단명, 환자번호, 예약번호와 좌석은 직접 확인 |

신규 유형 중 `MEMBER_ID`(학번·사번·회원번호 등)와 `TRACKING`(송장번호·배송 분류번호)은 기본 선택합니다. `ORGANIZATION`, `OCCUPATION`, `MONEY`, `AGE`, `BODY_INFO`, `SCHEDULE`은 사용자가 선택하거나 추천을 적용할 때 가립니다. KoELECTRA의 수량·날짜·시간 후보는 단위와 주변 문구로 검증합니다. 표에서 라벨 아래의 값처럼 점수가 0.85 미만인 영역에는 확인 안내를 표시합니다. 점수는 실제 정답 확률을 의미하지 않습니다.

## 1. 호출 방식

| 항목 | 값 |
| :--- | :--- |
| 호출 | `lambda:InvokeFunction`, `InvocationType=RequestResponse` (동기) |
| 타임아웃 | Lambda 60초. boto3 클라이언트 `read_timeout`은 이보다 길게 (예: 75초), 자동 재시도 끔 |
| 페이로드 | 요청·응답 각각 6MB 이하. 분석용 파일은 4MB 이하 |
| 작업 구분 | `action` 필드. 현재는 `DETECT` 하나 |

## 2. `DETECT`

**요청**

```json
{
  "action": "DETECT",
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "file_type": "PDF",
  "file_base64": "<BASE64>"
}
```

**응답 `body`**

```json
{
  "ok": true,
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "pipeline_mode": "HYBRID_PDF",
  "page_count": 2,
  "pages": [
    { "page": 1, "mode": "ELECTRONIC", "width": 595.0, "height": 842.0 },
    { "page": 2, "mode": "SCANNED", "width": 595.0, "height": 842.0 }
  ],
  "summary": { "detected_count": 9, "by_type": { "PHONE": 2 } },
  "detections": [],
  "text_boxes": []
}
```

- `detections`, `text_boxes` 형식은 [05. REST API 3.3](./05-api.md#33-post-apiv1jobs)과 같습니다.
- 좌표 기준은 [05. REST API 1.3 좌표계](./05-api.md#13-좌표계)를 따릅니다. 이미지는 받은 파일의 픽셀, PDF는 회전이 적용된 화면 기준 포인트입니다.
- EC2는 `detections`, `text_boxes`를 클라이언트에 그대로 전달하고 저장하지 않습니다. `summary`, `pages`, `pipeline_mode`는 RDS에 저장합니다.

응답 크기: 10페이지 PDF에서 텍스트 박스가 페이지당 300개라도 JSON은 수백 KB 수준이라 6MB 제한에 걸리지 않습니다.

## 3. 오류 응답

```json
{ "ok": false, "job_id": "550e8400-...", "error_code": "CORRUPTED_FILE" }
```

| `error_code` | 상황 | EC2 응답 |
| :--- | :--- | :--- |
| `CORRUPTED_FILE` | 디코딩 실패, 손상된 PDF | 422 |
| `ENCRYPTED_PDF` | 암호 PDF | 422 |
| `TOO_MANY_PAGES` | 10페이지 초과 | 422 |
| `WORKER_ERROR` | 그 밖의 내부 오류 | 502 |

Lambda 자체가 실패하거나(`FunctionError`) 시간이 초과되면 EC2는 각각 `WORKER_ERROR`(502), `WORKER_TIMEOUT`(504)으로 응답하고 RDS를 `FAILED`로 갱신합니다.
