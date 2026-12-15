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
   - 프로세스 환경 변수 또는 저장소 루트의 `.env`에 접속 정보를 설정합니다. 같은 변수는 프로세스 환경, 루트 `.env`, `ec2-backend/.env` 순으로 우선합니다.
   - 개별 항목을 사용하는 예시는 다음과 같습니다. `DB_PORT`를 생략하면 3306을 사용합니다. 비밀번호는 URL 인코딩 없이 입력하며 `${...}`도 그대로 전달됩니다.

     ```dotenv
     DB_HOST=example-db.example.com
     DB_USER=example_user
     DB_PASSWORD='example-password'
     DB_NAME=example_db
     DB_PORT=3306
     ```

   - 기존 URL 방식은 `DATABASE_URL=mysql+pymysql://example_user:example-password@example-db.example.com:3306/example_db`처럼 설정합니다. `mysql://`도 지원합니다. URL 안의 사용자명과 비밀번호에 있는 예약 문자는 퍼센트 인코딩합니다. `DATABASE_URL` 값이 있으면 해당 URL을 우선 사용합니다.
   - 두 방식 모두 RDS 인증서 검증을 위해 DB 리전에 맞는 Amazon RDS CA 번들(PEM)을 백엔드 호스트에 설치하고 `DB_SSL_CA`에 백엔드가 읽을 수 있는 절대 경로를 설정합니다(예: `DB_SSL_CA=/etc/ssl/certs/rds-bundle.pem`). 인증서의 호스트 이름 검증을 위해 RDS 엔드포인트로 접속합니다. CA를 생략하면 연결은 암호화되지만 서버 인증서를 검증하지 않습니다.

4. 서버 실행
   ```bash
   uvicorn main:app --reload
   ```

5. 동작 확인
   - 헬스체크: `[http://127.0.0.1:8000/health](http://127.0.0.1:8000/health)`
   - Swagger 문서: `[http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)`
