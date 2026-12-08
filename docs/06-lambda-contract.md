# 06. Lambda 내부 계약

EC2 백엔드와 Lambda 워커 사이의 요청·응답 형식입니다. 1주차에 동결해 백엔드와 AI 워커가 서로 기다리지 않고 개발합니다. 백엔드는 이 형식대로 Mock 응답을 만들어 먼저 개발합니다.

## 1. 호출 방식

| 항목 | 값 |
| :--- | :--- |
| 호출 | `lambda:InvokeFunction`, `InvocationType=RequestResponse` (동기) |
| 타임아웃 | Lambda 60초. boto3 클라이언트 `read_timeout`은 이보다 길게 (예: 75초), 자동 재시도 끔 |
| 페이로드 | 요청·응답 각각 6MB 이하. 업로드 바이너리는 4MB 이하로 제한 |
| 작업 구분 | 요청의 `action` 필드 (`DETECT_AND_MASK`, `APPLY_EDITS`) |

## 2. `DETECT_AND_MASK`

업로드된 파일을 탐지·마스킹하고 `v1`으로 저장합니다.

**요청**

```json
{
  "action": "DETECT_AND_MASK",
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "file_type": "PDF",
  "file_base64": "<BASE64>",
  "options": {
    "mask_types": ["RRN", "PHONE", "NAME", "ADDRESS", "FACE"],
    "rrn_mode": "FULL"
  }
}
```

**응답 `body`**

```json
{
  "ok": true,
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "version": 1,
  "s3_object_key": "masked/550e8400-e29b-41d4-a716-446655440000/v1.pdf",
  "pipeline_mode": "HYBRID_PDF",
  "page_count": 2,
  "pages": [
    { "page": 1, "mode": "ELECTRONIC", "width": 595.0, "height": 842.0 },
    { "page": 2, "mode": "SCANNED", "width": 595.0, "height": 842.0 }
  ],
  "summary": { "masked_count": 7, "candidate_count": 2, "by_type": { "PHONE": 2 } },
  "detections": [],
  "text_boxes": []
}
```

- `detections`, `text_boxes` 형식은 [05. REST API 3.3](./05-api.md#33-post-apiv1jobs)과 같습니다.
- EC2는 `detections`, `text_boxes`를 클라이언트에 그대로 전달하고 저장하지 않습니다.
- `pages`, `summary`는 EC2가 RDS에 저장합니다.

## 3. `APPLY_EDITS`

사용자 보정 영역을 최신 결과물에 적용하고 다음 버전으로 저장합니다. Lambda가 S3에서 직접 읽으므로 파일을 Base64로 보내지 않습니다.

**요청**

```json
{
  "action": "APPLY_EDITS",
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "file_type": "PDF",
  "source_key": "masked/550e8400-e29b-41d4-a716-446655440000/v1.pdf",
  "target_version": 2,
  "edits": [
    { "page": 1, "shape": "RECT", "points": [[50.0, 60.0], [200.0, 90.0]] }
  ]
}
```

`edits` 형식은 [05. REST API 3.6](./05-api.md#36-post-apiv1jobsjob_idedits)과 같습니다. EC2가 개수 제한을 먼저 검사하고, Lambda는 페이지 범위와 도형 형식을 검사합니다.

**응답 `body`**

```json
{
  "ok": true,
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "version": 2,
  "s3_object_key": "masked/550e8400-e29b-41d4-a716-446655440000/v2.pdf",
  "applied_count": 1
}
```

적용 방식은 [04. 탐지·마스킹 파이프라인 7장](./04-detection-pipeline.md#7-보정-적용-apply_edits)을 참고하세요.

## 4. 오류 응답

```json
{ "ok": false, "job_id": "550e8400-...", "error_code": "CORRUPTED_FILE" }
```

| `error_code` | 상황 | EC2 응답 |
| :--- | :--- | :--- |
| `CORRUPTED_FILE` | 디코딩 실패, 손상된 PDF | 422 |
| `ENCRYPTED_PDF` | 암호 PDF | 422 |
| `TOO_MANY_PAGES` | 10페이지 초과 | 422 |
| `INVALID_EDITS` | 페이지 범위 초과, 도형 형식 오류 | 400 |
| `WORKER_ERROR` | 그 밖의 내부 오류 | 502 |

Lambda 자체가 실패하거나(`FunctionError`) 시간이 초과되면 EC2는 각각 `WORKER_ERROR`(502), `WORKER_TIMEOUT`(504)으로 응답하고 RDS를 `FAILED`로 갱신합니다.
