---
inclusion: always
---

# 브랜치 규칙

이 레포에서 git 작업을 할 때는 [CONTRIBUTING.md](../../CONTRIBUTING.md)를 따른다. 핵심은 다음과 같다.

- 작업은 최신 `dev`에서 `feat|fix|docs|chore/#이슈번호-설명` 브랜치를 만들어 진행한다.
- 작업 브랜치는 `dev`로 PR을 열어 병합한다. PR을 만든 뒤 병합은 사용자의 리뷰·승인을 기다린다.
- PR 없이 `dev`에 직접 병합하는 것은 오타, 링크, 주석, 포맷팅처럼 동작에 영향 없는 아주 간단한 수정에만 한다. API 계약, DB 스키마, IAM·보안 설정, 의존성 변경은 항상 PR로 한다.
- `main`에는 직접 커밋, push, 병합하지 않는다. `main`으로 가는 변경은 `dev` → `main` PR만 허용한다. 작업 브랜치에서 `main`으로 PR을 열지 않는다.
