# 탐지 데모 (로컬 전용, #104)

파일을 올리면 개인정보 탐지 결과를 문서 위에 그려 보여 주는 로컬 웹앱입니다. 실제 서비스(프론트 + 백엔드)가 연결되기 전에 탐지 품질을 눈으로 확인하고, 발표 라이브 데모의 백업으로 씁니다.

- 서버는 표준 라이브러리 `http.server`이고 **`127.0.0.1`에만** 바인딩합니다. 외부 공개 옵션은 없습니다.
- 화면은 단일 HTML(`static/index.html`) + 바닐라 JS + Canvas입니다. 외부 CDN, 폰트, 요청이 없습니다.
- 두 가지 모드
  - `--lambda`: 배포된 `kusj-dl-18-detect-worker`(us-east-1)를 호출합니다(`RequestResponse`, 재시도 끔, `read_timeout` 75초). **올린 파일이 AWS로 전송됩니다.** 화면 위에 항상 경고가 보입니다.
  - `--local`: `lambda-worker/lambda_function.lambda_handler`를 같은 프로세스에서 호출합니다. AWS가 필요 없고 모델 파일이 필요합니다(`MODEL_DIR`, 기본 `lambda-worker/models`).
  - 옵션을 주지 않으면 AWS 자격 증명이 있을 때 `--lambda`로 뜨고, 없으면 `--local` 안내를 출력합니다.

## 실행

레포 루트에서 실행합니다.

```powershell
py -3.12 -m venv .venv-demo
.\.venv-demo\Scripts\python -m pip install -r scripts/detect_demo/requirements.txt
# --local도 쓰려면 워커 의존성과 모델이 필요하다(lambda-worker/README.md)
.\.venv-demo\Scripts\python -m pip install -r lambda-worker/requirements.txt

.\.venv-demo\Scripts\python -m scripts.detect_demo --lambda      # 또는 --local, --port 8765
```

브라우저에서 `http://127.0.0.1:8765/`를 엽니다. 끝내려면 Ctrl+C.

- `--lambda`는 로컬 AWS 자격 증명(`aws login` 등)을 읽습니다. `aws login` 자격 증명을 읽으려면 `boto3[crt]`가 필요해서 `requirements.txt`에 넣어 두었습니다. 권한은 `lambda:InvokeFunction`만 씁니다.
- Python 3.10 가상환경(`lambda-worker`의 `.venv`)에서도 동작합니다.

## 화면

| 기능 | 설명 |
| :--- | :--- |
| 업로드 | 드래그 앤 드롭 또는 클릭. PNG·JPEG 10MB, PDF 4MB·10쪽까지 |
| 영역 보기 | 유형별 색 테두리, 라벨에 유형·탐지 방식(REGEX/ANCHOR/NER/FACE/CODE)·신뢰도 |
| 유형 체크박스 | 유형별 건수, 서버 재요청 없이 즉시 켜기·끄기 |
| 영역 클릭 | 그 영역만 켜기·끄기(꺼진 영역은 점선) |
| 칠한 결과 미리보기 | 켜진 영역의 `polygon`을 검은색(`#000`) 단색으로 채움. 블러·모자이크 없음 |
| 주민등록번호 뒷자리만 | RRN은 `parts.back`만 칠함 |
| 원본 보기 | 버튼을 누르고 있는 동안 표시를 모두 끔 |
| 텍스트 박스 표시 | 반자동 보정용 `text_boxes`(텍스트 내용 없음) |
| 쪽 이동, 처리 정보 | `pipeline_mode`, 쪽별 전자/스캔, 탐지 수, 응답 시간, 분석용 사본 크기 |
| 오류 | `ok:false`면 오류 코드와 설명(예: `ENCRYPTED_PDF` → 암호가 걸린 PDF) |

## 서버가 하는 일

1. 업로드 본문(파일 바이트)을 메모리로 받습니다(10MB 한도, 초과는 413).
2. 매직 바이트로 형식을 확인합니다(PNG, JPEG, PDF만).
3. 이미지는 서비스 브라우저와 같은 규칙으로 분석용 사본을 만듭니다(`docs/08` 3.2): EXIF 회전 반영 후 다시 인코딩(EXIF 제거), 4MB를 넘으면 장변 2,400px 이하 JPEG(품질 0.9). PDF는 원본 그대로(4MB 이하).
4. `DETECT`를 호출하고, 화면 표시용 쪽 이미지(이미지는 사본, PDF는 pypdfium2로 최대 10쪽 렌더링)와 함께 JSON으로 돌려줍니다.
5. 좌표 변환(`docs/05` 1.3): 이미지는 사본 픽셀 × (표시 너비 / `pages[0].width`), PDF는 회전 반영 pt × `scale`(= 렌더링 폭 / 쪽 너비 pt). JSON의 `display.pages[].scale`에 배율이 들어 있습니다.

개인정보 보호: 업로드와 사본은 메모리에서만 다루고 처리 후 참조를 지웁니다. 디스크에 쓰지 않습니다(테스트로 확인). 서버 로그에는 메서드, 경로, 상태 코드, 처리 시간만 남습니다(`--local`에서는 워커의 `error_class`/`error_code` 로그가 함께 나옴).

## 가상 데이터로 시험하기

`tests/dataset/files/`(#41 합성 데이터셋)의 파일을 올립니다. 실제 개인정보 파일은 쓰지 않습니다.

```powershell
# 서버를 띄운 뒤 API를 직접 호출해 JSON 확인
curl.exe -s -X POST --data-binary "@tests/dataset/files/05_hybrid_doc.pdf" -H "Content-Type: application/octet-stream" http://127.0.0.1:8765/api/detect -o out.json
```

기대 결과(`docs/12-detection-accuracy.md` 이후 배포본 기준): 송장 이미지 5건(이름·전화·주소·QR·바코드), 영수증 2건, 전자 계약 PDF 2건, 스캔 PDF 5건, 혼합 PDF 3건(1쪽 전자, 2쪽 스캔), 회전·CropBox PDF 2건, 신분증 모형 2건, 생년월일 문서 1건, 일반 날짜 문서 0건, 메신저 캡처 3건, EXIF 회전 사진 0건. 오류 파일은 `CORRUPTED_FILE`, `ENCRYPTED_PDF`, `TOO_MANY_PAGES`, 확장자 위조는 `UNSUPPORTED_FILE_TYPE`.

## 단위 테스트

```powershell
.\.venv-demo\Scripts\python -m pytest scripts/detect_demo -q
```

AWS 호출은 모킹합니다. 모델 파일은 필요 없습니다. CI는 `ruff check scripts`로 이 폴더를 검사하지만 이 테스트는 실행하지 않습니다(`lambda-worker` 잡은 `pytest lambda-worker`만 돌림). 의존성(boto3 등)이 달라서 별도 잡으로 두는 편이 낫고, 잡 추가는 CI 담당과 정합니다.

## 발표 시연 순서

1. `python -m scripts.detect_demo --lambda`로 띄우고 상단의 "AWS로 전송" 경고를 보여 줍니다(가상 데이터만 쓴다고 말함).
2. `01_shipping_label.png`를 끌어 놓아 이름·전화·주소(REGEX/NER)와 QR·바코드(CODE) 영역과 신뢰도를 보여 줍니다.
3. 유형 체크박스로 "주소만 끄기"를 하고, 영역 하나를 눌러 개별로 끄고, "칠한 결과 미리보기"로 검은 채우기를 보여 준 뒤 "원본 보기"를 눌러 비교합니다.
4. `05_hybrid_doc.pdf`를 올려 `HYBRID_PDF`(1쪽 전자, 2쪽 스캔)와 쪽 이동을 보여 주고, `06_rotated_cropbox.pdf`로 회전·CropBox 쪽에서도 영역이 맞는 것을 보여 줍니다.
5. `12_encrypted.pdf`로 오류 안내(`ENCRYPTED_PDF`)를 보여 주고, 처리 정보의 응답 시간(Cold/Warm)을 짚습니다. Lambda가 안 되면 `--local`로 같은 순서를 반복합니다.

## 알려진 한계

- 로컬 전용입니다. 배포·외부 공개는 하지 않습니다.
- `--lambda` 첫 호출은 Cold Start로 3~6초 걸립니다. 스캔 PDF는 쪽당 약 3초라 10쪽이면 30초 안팎입니다.
- 서버는 요청을 하나씩 처리합니다(단일 스레드). 여러 명이 동시에 쓰는 용도가 아닙니다.
- 이미지 분석용 사본은 Pillow로 만들어 브라우저 Canvas 인코딩과 바이트가 완전히 같지는 않습니다(규칙은 같음).
- 전자 PDF 영역의 세로 경계는 `--lambda`와 `--local`이 최대 0.6pt 다를 수 있습니다. 표준 14 글꼴을 대체하는 시스템 글꼴의 높이 정보가 Lambda(Linux)와 Windows에서 달라서입니다. 가로 위치는 같습니다.
- 칠한 결과는 화면 미리보기일 뿐이고 파일로 저장하지 않습니다.
