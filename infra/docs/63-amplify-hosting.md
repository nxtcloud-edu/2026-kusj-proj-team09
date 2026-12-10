# #63 Amplify 프론트 호스팅과 CLI 배포 스크립트

## 만든 것

기존 Amplify 앱을 재사용하고, 폴더를 zip으로 올려 배포하는 스크립트와 임시 확인 페이지를 만들었다. 새 앱과 새 브랜치는 만들지 않았다.

- 앱: `dnll8yggcu2wb` (`us-east-1`), 브랜치 `main`
- 기본 URL: `https://main.dnll8yggcu2wb.amplifyapp.com`
- 스크립트: `infra/scripts/deploy-frontend.ps1`
- 임시 페이지: `infra/amplify-placeholder/` (`frontend/`가 생기기 전 배포 확인용). `index.html`이 `window.isSecureContext`, `crypto.randomUUID` 존재, `config.js`의 API 주소를 화면에 표시한다.

## 재현

```powershell
# frontend/ 가 생긴 뒤 (레포 루트에서)
powershell -NoProfile -File infra/scripts/deploy-frontend.ps1

# 임시 페이지로 확인
powershell -NoProfile -File infra/scripts/deploy-frontend.ps1 -Folder infra/amplify-placeholder

# API Gateway 주소를 config.js 로 주입 (#61 이후)
powershell -NoProfile -File infra/scripts/deploy-frontend.ps1 -ApiBaseUrl https://<api-id>.execute-api.us-east-1.amazonaws.com
```

스크립트 순서: 폴더 복사 → (`-ApiBaseUrl`이 있으면 복사본의 `config.js` 덮어쓰기) → zip(경로 구분자 `/`) → `create-deployment` → 업로드 URL로 `PUT` → `start-deployment` → `get-job` 폴링(최대 300초) → URL 출력. 원본 폴더는 바꾸지 않는다. 폴더에 `index.html`이 없거나 앱·브랜치가 없으면 중단한다.

## API 주소 설정 방식

프론트는 `index.html`에서 `config.js`를 먼저 읽고 `window.APP_CONFIG.apiBaseUrl`을 쓴다. 값은 빌드 도구 없이 배포 때 주입한다. 시크릿은 넣지 않는다(API 주소는 공개 값이다). `frontend/`에도 같은 규약의 `config.js`를 두면 된다.

## 완료 조건 확인 결과

| 조건 | 결과 |
| :--- | :--- |
| 기본 URL에서 화면이 열림 | 충족. `curl`로 HTTP 200, 임시 페이지 내용 확인. 실제 `frontend/` 화면은 아직 없어 임시 페이지로 확인했다 |
| `isSecureContext === true`, `crypto.randomUUID` 존재 | 충족. Edge 헤드리스(`--dump-dom`)가 렌더한 DOM에서 둘 다 `true`, 제목 `secure=true randomUUID=true` |
| 스크립트 한 번으로 재배포 | 충족. 같은 명령을 세 번 실행해 모두 `SUCCEED`. `-ApiBaseUrl` 주입도 배포된 `config.js`로 확인했고, 다시 배포해 원래 값으로 돌렸다 |
| 이 URL이 CORS(#61, #12)의 허용 Origin | #12가 이 URL을 쓴다. #61은 다음 단계 |

## 임시 도메인 연결 조회 (읽기만 함)

앱에는 도메인 연결 `example.com`이 남아 있다.

- `domainStatus`: `FAILED`
- 사유: `route53:ListHostedZones` 권한 없음
- 서브도메인 설정: `www` → `main`, 검증 안 됨, 인증서 `AMPLIFY_MANAGED`

이 계정은 `DeleteDomainAssociation`이 허용되지 않아 지우지 못한다. 실패 상태로 남겨 두고 쓰지 않는다. 호스팅에는 영향이 없다.

## 앱 이름 변경

`update-app --name`이 성공했다. 이름을 `kusj-dl-18-probe-20799`에서 `kusj-dl-18-frontend`로 바꿨다. 원래 이름으로 되돌리려면 다음을 실행한다.

```powershell
aws amplify update-app --region us-east-1 --app-id dnll8yggcu2wb --name kusj-dl-18-probe-20799
```

## 한계

- `DeleteApp`, `DeleteBranch`, `DeleteDomainAssociation`이 거부되어 앱, 브랜치, `example.com` 연결을 지울 수 없다. 앱은 재사용만 한다.
- 커스텀 도메인은 쓰지 않는다(ACM, Route 53 불가). Amplify 기본 도메인이 바뀌면 S3 CORS(#12)와 API Gateway CORS(#61)의 허용 Origin을 함께 고쳐야 한다.
- 브랜치 `main`에 `enableAutoBuild`가 켜져 있으나 Git 저장소를 연결하지 않아 빌드는 일어나지 않는다. 배포는 이 스크립트로만 한다.
- Amplify 배포는 매번 새 zip 전체를 올린다. 부분 갱신은 없다.

## 만든 리소스, 정리

새로 만든 AWS 리소스는 없다. 배포 작업(job)이 3건 쌓였다(작업 번호 2~4). 앱 이름은 위 명령으로 되돌린다. 앱과 브랜치는 삭제 불가다.

## API 프록시(rewrite) 시험 결과

Amplify 200 rewrite(/api/<*> → API Gateway)를 시험했으나(GET, 4MB POST, 29초 응답 통과, 시험 뒤 원복) **채택하지 않았다.** 프론트가 rontend/config.js의 API Gateway 전체 주소를 직접 쓰기로 결정했기 때문이다(#102). 앱 customRules는 비어 있다.
