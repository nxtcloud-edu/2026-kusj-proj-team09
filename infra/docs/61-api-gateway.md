# #61 API Gateway HTTP API (HTTPS 종단)

## 만든 것

브라우저(HTTPS)가 HTTP인 EC2를 직접 호출하면 혼합 콘텐츠로 막히므로, API Gateway HTTP API가 HTTPS를 종단하고 EC2의 Nginx(80)로 프록시한다.

| 항목 | 값 |
| :--- | :--- |
| API | `kusj-dl-18-api`, ID `mgzull8te6`, `us-east-1` |
| 기본 URL | `https://mgzull8te6.execute-api.us-east-1.amazonaws.com` |
| 통합 | `HTTP_PROXY`, 메서드 `ANY`, 대상 `http://<EC2 퍼블릭 DNS>:80/{proxy}`, 페이로드 형식 1.0 |
| 통합 타임아웃 | 30,000ms (HTTP API 최댓값) |
| 라우트 | `GET /{proxy+}`, `POST /{proxy+}`, `DELETE /{proxy+}` (아래 "ANY 대신 메서드별 라우트" 참고) |
| 스테이지 | `$default`, 자동 배포. **액세스 로그를 켜지 않았다** |
| CORS | 허용 Origin `https://main.dnll8yggcu2wb.amplifyapp.com` 하나, 메서드 `GET, POST, DELETE, OPTIONS`, 헤더 `Content-Type, X-Client-Id`, MaxAge 3600, 자격 증명 없음 |

## 재현

```powershell
powershell -NoProfile -File infra/scripts/setup-api-gateway.ps1        # 만들기. 같은 이름의 API가 있으면 재사용하고 설정을 다시 적용
powershell -NoProfile -File infra/scripts/update-api-integration.ps1   # EC2 공인 IP가 바뀐 뒤 통합 URI 갱신
```

- EC2는 이름 태그 `kusj-dl-18-api`로 찾고 `-InstanceId`로 지정할 수도 있다.
- Origin은 Amplify 앱(`dnll8yggcu2wb`)의 기본 도메인에서 만든다. 도메인이 바뀌면 `-Origin`으로 다시 실행하고 S3 CORS(#12)도 함께 고친다.
- 생성 직후 수정이 거부될 수 있어 10초 간격 최대 12번 재시도한다(이번 실행에서는 재시도가 필요하지 않았다).

## ANY 대신 메서드별 라우트 (이슈 문구와 다른 점)

이슈는 `ANY /{proxy+}`를 적었다. 그렇게 만들면 `OPTIONS` 프리플라이트도 이 라우트에 걸려 백엔드로 전달된다. 백엔드가 없을 때는 프리플라이트가 `502`가 되었고(CORS 헤더만 붙은 채), 허용하지 않은 Origin도 `502`였다. 브라우저는 프리플라이트가 2xx여야 하므로 이는 동작하지 않는 구성이다.

`GET`, `POST`, `DELETE`를 따로 라우트로 두면 `OPTIONS`와 맞는 라우트가 없어서 API Gateway가 CORS 설정으로 프리플라이트에 직접 응답한다. 스크립트는 이 방식으로 만들고 이미 있는 `ANY` 라우트는 지운다.

## 검증 결과

| 조건 | 결과 |
| :--- | :--- |
| `https://mgzull8te6.execute-api.us-east-1.amazonaws.com/health` | `HTTP 200` `{"status":"ok","stub":true}` |
| 4MB `POST /api/v1/jobs`가 API Gateway를 통과 | 통과. Nginx까지 도달해 `502`(백엔드가 아직 없음). 413, 요청 한도 오류가 아니다 |
| 허용 Origin 프리플라이트 (`POST`, `content-type,x-client-id`) | `204`, `access-control-allow-origin: https://main.dnll8yggcu2wb.amplifyapp.com`, `allow-methods: DELETE,GET,OPTIONS,POST`, `allow-headers: content-type,x-client-id` |
| 비허용 Origin(`https://evil.example.com`) 프리플라이트 | `204`지만 `access-control-*` 헤더가 하나도 없다. 브라우저는 이를 CORS 실패로 처리한다 |
| 허용 Origin에서 허용하지 않은 메서드(`PUT`) 또는 헤더(`authorization`) | `204`, `access-control-*` 헤더 없음 |
| 실제 요청의 CORS 헤더 | 허용 Origin의 `GET /health`는 `access-control-allow-origin`이 붙고, 다른 Origin은 붙지 않는다 |
| 30초 초과 요청 | **`503`** `{"message":"Service Unavailable"}`, 30.6초에 종료. 504가 아니다(아래 참고) |
| EC2 `reboot` 후 IP | 같은 IP 유지(`3.82.103.105`, 같은 퍼블릭 DNS). 재부팅 후 Nginx가 자동으로 올라오고 API Gateway `/health`가 200 |
| IP 변경 후 스크립트 한 번으로 복구 | 충족. 실제 중지/시작으로 확인했다(아래 "중지/시작 시험"). 그 전에는 통합 URI를 잘못된 DNS로 바꾼 모의 시험도 했다 |

### 30초 초과 시험 방법

EC2에서 포트 8000에 35초 뒤 응답하는 임시 서버를 `timeout 120`으로 띄우고 `GET /api/v1/slow`를 호출했다. API Gateway를 거치면 30.6초에 `503`이고, Nginx를 직접 호출하면 35.4초에 `200 late`다(Nginx의 `proxy_read_timeout 35s`보다 짧은 응답). 시험 후 서버 프로세스와 파일을 지웠고 8000번에 리스너가 없음을 확인했다.

### 백엔드 `WORKER_TIMEOUT`과 구분

- API Gateway 통합 타임아웃: 상태 `503`, 본문 `{"message":"Service Unavailable"}`, 약 30초.
- 백엔드의 `WORKER_TIMEOUT`(504): 백엔드가 자기 오류 형식(`docs/05-api.md`)의 JSON으로 응답한다. 상태 코드가 다르므로(503과 504) 구분할 수 있다. 프론트는 `503`이면서 본문이 `{"message":"Service Unavailable"}`일 때 게이트웨이 타임아웃으로 취급하면 된다.
- 통합 타임아웃(30초)은 Lambda 타임아웃(60초)보다 짧다. 30초를 넘기는 PDF는 사용자에게 503으로 보인다. 페이지 상한은 #26 측정 뒤에 정한다.

### 중지/시작 시험 (실제)

대상은 `kusj-dl-18-api`(`i-024cd28c383781dac`) 한 대다.

| 단계 | 결과 | 경과 |
| :--- | :--- | :--- |
| 중지 전 | `running`, `3.82.103.105`, API Gateway `/health` 200 | 0초 |
| `stop-instances` → `stopped` | 완료 | 약 39초 |
| `start-instances` → `running` | 완료 | 약 61초 |
| 상태 검사 통과(`instance-status-ok`) | 완료 | 약 262초 |
| 새 공인 IP | `18.212.39.164` (`ec2-18-212-39-164.compute-1.amazonaws.com`)로 **바뀜** | |
| IP가 바뀐 상태에서 API Gateway `/health` | `503` (통합 URI가 옛 DNS를 가리킴) | 약 268초 |
| `update-api-integration.ps1` 한 번 실행 | `Integration updated: ...3-82-103-105... -> ...18-212-39-164...` | 수 초 |
| 복구 후 API Gateway `/health` | `200 {"status":"ok","stub":true}` | |

중지 상태에서 서비스는 약 4분 반(상태 검사 통과까지 포함) 내려가 있었고, 스크립트를 실행하면 바로 복구된다. 시작 직후에는 IP 변경 감지 자동화가 없으므로 중지/시작 뒤에는 스크립트를 직접 실행해야 한다.

중지/시작 뒤에도 유지된 설정(새 IP로 SSH 접속해 확인):

- Nginx: `active`, `enabled`로 자동 기동
- 스왑: `swapon --show` 비어 있고 `/swapfile`이 없으며 `/etc/fstab`에 활성 스왑 항목 없음
- 자동 종료 타이머 `auto-shutdown.timer`: `inactive`, `disabled`(비활성 유지). 되돌리기는 `infra/docs/11-ec2.md`의 "운영 주의"에 있다(`sudo systemctl enable --now auto-shutdown.timer`)
## 한계

- EC2 공인 IP로 API Gateway를 거치지 않고 직접 접근할 수 있다(보안 그룹이 80을 전체에 연다). MVP에서는 허용한다.
- 비허용 Origin은 서버가 거부하지 않고 CORS 헤더를 주지 않을 뿐이다. `curl`로는 어떤 Origin이든 요청을 보낼 수 있다.
- 액세스 로그를 켜지 않았다. 켜면 요청 ID, 경로, 상태 코드, 지연 시간만 남기도록 설정해야 한다. 지금은 필요 없다.
- 중지/시작 뒤 IP가 바뀌면 `update-api-integration.ps1`을 직접 실행해야 한다(자동 감지 없음). 인스턴스를 중지하지 않는 운영을 권장한다.
- API Gateway 요청 크기 한도는 10MB이며 4MB 업로드는 통과한다.

## 정리

```powershell
aws apigatewayv2 delete-api --region us-east-1 --api-id mgzull8te6
```

삭제 권한은 시험하지 않았다. 거부되면 계정 관리자에게 요청한다.
