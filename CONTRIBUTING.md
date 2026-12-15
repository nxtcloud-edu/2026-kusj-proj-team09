# 기여 규칙

팀원과 AI 에이전트 모두 이 규칙을 따릅니다.

## 1. 브랜치 구조

| 브랜치 | 용도 | 만드는 곳 | 병합 대상 |
| :--- | :--- | :--- | :--- |
| `main` | 발표·배포용 안정 버전 | - | - |
| `dev` | 개발 통합 브랜치 | `main` | `main` (PR로만) |
| `feat/#이슈번호-설명` | 기능 개발 | `dev` | `dev` |
| `fix/#이슈번호-설명` | 버그 수정 | `dev` | `dev` |
| `docs/#이슈번호-설명` | 문서 수정 | `dev` | `dev` |
| `chore/#이슈번호-설명` | 설정, 빌드, 기타 | `dev` | `dev` |

설명은 영어 소문자와 하이픈으로 짧게 씁니다. 예: `feat/#32-post-jobs-api`

## 2. 병합 규칙

### 2.1 작업 브랜치 → `dev`

- **기본은 PR 병합입니다.** PR 본문에 `Closes #이슈번호`를 쓰고, 다른 팀원 1명 이상의 승인을 받은 뒤 병합합니다.
- **PR 없이 직접 병합은 아주 간단한 수정에만 허용합니다.** 아래 조건을 모두 만족해야 합니다.
  - 동작에 영향이 없는 변경: 오타, 문서 링크, 주석, 포맷팅
  - 변경 파일이 몇 개뿐이고 리뷰할 내용이 없음
  - API 계약(`docs/05-api.md`, `docs/06-lambda-contract.md`), DB 스키마, IAM·보안 설정, 의존성을 건드리지 않음
- 하나라도 애매하면 PR로 올립니다.

### 2.2 `dev` → `main`

- **`main`에는 직접 커밋, 직접 push, 직접 병합을 허용하지 않습니다.**
- `main`에 들어갈 수 있는 것은 **`dev` → `main` PR**뿐입니다. 작업 브랜치를 `main`으로 바로 PR하지 않습니다.
- 급한 수정도 예외 없이 `dev`에 먼저 병합한 뒤 `dev` → `main` PR로 반영합니다.
- 보통 마일스톤(주차)이 끝날 때, 또는 발표·배포 전에 병합합니다.

### 2.3 흐름 요약

```mermaid
flowchart LR
    F["feat/#번호-설명<br/>fix/ · docs/ · chore/"] -- "PR (리뷰 1명 이상)" --> D[dev]
    T["아주 간단한 수정"] -. "직접 병합 (예외)" .-> D
    D -- "PR만 허용" --> M[main]
```

## 3. 작업 순서

1. 이슈를 확인하거나 새로 만듭니다.
2. 최신 `dev`에서 작업 브랜치를 만듭니다.
   ```bash
   git switch dev
   git pull
   git switch -c feat/#32-post-jobs-api
   ```
3. 커밋하고 push 합니다.
4. `dev`를 대상으로 PR을 엽니다. `main`이 대상으로 선택되지 않았는지 확인합니다.
5. 리뷰 승인 후 병합하고 작업 브랜치를 삭제합니다.

## 4. 커밋 메시지

```text
<타입>: <요약> (#이슈번호)
```

| 타입 | 용도 |
| :--- | :--- |
| `feat` | 기능 추가 |
| `fix` | 버그 수정 |
| `docs` | 문서 |
| `refactor` | 동작 변경 없는 코드 정리 |
| `test` | 테스트 |
| `chore` | 설정, 빌드, 기타 |

예: `feat: POST /jobs 업로드 검증 추가 (#32)`

## 5. PR 체크리스트

- [ ] 대상 브랜치가 `dev`인가 (`dev` → `main` PR이 아닌 경우)
- [ ] `Closes #이슈번호`를 적었는가
- [ ] API·Lambda 계약을 바꿨다면 `docs/`도 같은 PR에서 고쳤는가
- [ ] 실제 개인정보가 담긴 파일, `.env`, AWS 키, DB 비밀번호가 포함되지 않았는가
- [ ] 로그에 파일 내용, OCR 텍스트, 원본 파일명을 남기는 코드가 없는가

## 6. GitHub 설정

| 브랜치 | 설정 |
| :--- | :--- |
| `main` | PR 필수, 승인 1명 이상, force push·삭제 금지. 관리자도 우회 금지 |
| `dev` | force push·삭제 금지. 간단한 수정의 직접 병합을 허용하기 위해 PR 필수는 켜지 않음 |

GitHub 기본 브랜치 보호만으로는 "`main` PR의 출발 브랜치가 `dev`인지"를 강제할 수 없습니다. 리뷰어가 PR의 출발 브랜치를 확인합니다.

## 7. CI

PR과 `dev` push마다 GitHub Actions(`.github/workflows/ci.yml`)가 아래 잡을 실행합니다. 필수 체크로 지정할 때는 잡 이름 `lambda-worker`, `backend`를 씁니다.

| 잡 | 내용 |
| :--- | :--- |
| `lambda-worker` | Python 3.12, `ruff check`, `pytest` (모델 파일이 필요한 테스트는 skip) |
| `lambda-worker-py310` | 같은 검사를 Python 3.10에서 실행 (보조 잡, 필수 체크 대상 아님) |
| `backend` | `ruff check`(치명적 항목만), 컴파일·import 검사, `pytest`(테스트가 있을 때) |

PR 전에 로컬에서 같은 명령을 돌립니다.

```bash
# lambda-worker (저장소 루트에서)
pip install -r lambda-worker/requirements.txt -r lambda-worker/requirements-dev.txt
ruff check lambda-worker scripts
pytest lambda-worker -q

# backend (저장소 루트에서)
pip install -r ec2-backend/requirements.txt ruff pytest
ruff check ec2-backend --select E9,F63,F7,F82
python -m compileall -q ec2-backend
pytest ec2-backend -q   # 테스트가 없으면 종료 코드 5
```

CI는 AWS와 DB에 접속하지 않고 시크릿도 쓰지 않습니다. 배포는 수동입니다.