# #5 공유 MySQL(nxt-kusj-dl-3tier) 전용 DB와 접속 점검

## 상황

이 계정은 RDS 인스턴스를 만들 수 없다(`rds:CreateDBInstance`가 허용 정책 없음으로 거부). 운영자가 공유 인스턴스를 쓰라고 안내했다. 우리는 그 안에 전용 DB와 전용 사용자만 만든다.

| 항목 | 값 |
| :--- | :--- |
| 엔드포인트 | `nxt-kusj-dl-3tier.c89gcme2mmcs.us-east-1.rds.amazonaws.com:3306` |
| 엔진 | MySQL 8.4 (`db.t4g.micro`), 퍼블릭 액세스 |
| 전용 DB | `kusj_dl_18` |
| 전용 사용자 | `kusj_dl_18_app` (`REQUIRE SSL`, `kusj_dl_18.*`에만 권한) |

## 상태

- 접속 점검 스크립트와 SQL 템플릿을 만들었다.
- **DB와 사용자는 아직 만들지 않았다.** 운영자의 관리 계정 비밀번호를 받지 못했다. 추측으로 로그인을 시도하지 않았다.
- 이 이슈는 관리 계정을 받아 DB를 만들고 EC2에서 접속을 확인한 뒤에 닫는다.

## 자격 증명 없이 확인한 것

`infra/scripts/check-shared-db.ps1`은 로그인을 하지 않고 서버가 먼저 보내는 초기 핸드셰이크 패킷만 읽는다.

```powershell
powershell -NoProfile -File infra/scripts/check-shared-db.ps1
```

```text
DNS   OK   ... -> <IP>
TCP   OK   port 3306 reachable
HELLO OK   server version: 8.4.11
SSL   OK   server advertises SSL capability: True
```

서버가 SSL 기능을 알리는 것까지만 확인한다. 실제 TLS 핸드셰이크와 `REQUIRE SSL` 동작은 자격 증명이 있어야 확인되므로 EC2에서 한다.

## 관리 계정을 받은 뒤 할 일

1. `infra/sql/create-database.sql`을 레포 밖에 복사하고 `<APP_PASSWORD>`를 무작위 강한 비밀번호로 바꾼다.
2. 관리 계정 비밀번호는 환경변수 `MYSQL_PWD`로만 넘긴다(명령행, 셸 히스토리에 쓰지 않는다).

   ```bash
   mysql --ssl-mode=REQUIRED -h nxt-kusj-dl-3tier.c89gcme2mmcs.us-east-1.rds.amazonaws.com -u <ADMIN_USER> < create-database.sql
   ```
3. 전용 사용자 비밀번호를 `%USERPROFILE%\.kusj\backend.env`의 `DATABASE_URL`에 넣고 #9의 스크립트로 EC2에 전달한다.
4. EC2에서 전용 사용자로 TLS 접속하고 `SHOW DATABASES`에 `kusj_dl_18`만 보이는지, 다른 DB 조회가 거부되는지 확인한다.
5. 사본 SQL 파일을 지운다.

접속 문자열 형식 예(값은 쓰지 않는다): `mysql+pymysql://kusj_dl_18_app:<비밀번호>@<엔드포인트>:3306/kusj_dl_18?ssl=true`. 최종 형식은 백엔드(#69)와 맞춘다.

## 공유 인스턴스 주의

- 같은 인스턴스를 다른 팀도 쓴다. 인스턴스 설정(파라미터 그룹, `SET GLOBAL`), 다른 DB, 다른 사용자 계정을 만들거나 바꾸지 않는다.
- `kusj_dl_18` 밖의 DB를 조회하는 쿼리를 백엔드에 넣지 않는다.
- 사용자 호스트가 `%`인 이유: EC2 공인 IP는 재시작 때 바뀌고 Elastic IP를 쓸 수 없다.

## 3306 공개 위험

- 엔드포인트가 인터넷에 열려 있어 **전용 사용자 비밀번호가 유일한 방어선**이다. 이 계정에서 보안 그룹은 우리 소유가 아니어서 바꿀 수 없다.
- 완화: 무작위 강한 비밀번호, `REQUIRE SSL`, 최소 권한(`kusj_dl_18.*`만), 비밀번호를 레포·이슈·채팅·로그에 남기지 않음, 주기적 교체.
- 저장 데이터는 작업 메타데이터만 둔다. 원본 파일명, OCR 텍스트, 좌표는 저장하지 않는다(`docs/07-database.md`).
- 서버 버전 정보와 SSL 지원 여부는 인증 전에 누구에게나 보인다. 이는 MySQL 기본 동작이다.

## 정리

AWS 리소스를 새로 만들지 않았다. DB를 만든 뒤 되돌리려면 관리 계정으로 `DROP USER 'kusj_dl_18_app'@'%'; DROP DATABASE kusj_dl_18;`을 실행한다. 다른 DB, 사용자를 건드리지 않도록 이름을 확인한다.
