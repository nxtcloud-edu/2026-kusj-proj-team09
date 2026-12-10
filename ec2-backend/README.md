# EC2 Backend (FastAPI)

## 로컬 실행 방법

1. 가상환경 생성 및 활성화
   - Windows: `python -m venv venv && .\venv\Scripts\activate`
   - Mac/Linux: `python -m venv venv && source venv/bin/activate`

2. 패키지 설치
   ```bash
   pip install -r requirements.txt
   ```

3. 환경 변수 설정
   - `.env.example`을 복사해 `.env` 파일을 만들고 값을 채웁니다.

4. 서버 실행
   ```bash
   uvicorn main:app --reload
   ```

5. 동작 확인
   - 헬스체크: `[http://127.0.0.1:8000/health](http://127.0.0.1:8000/health)`
   - Swagger 문서: `[http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)`