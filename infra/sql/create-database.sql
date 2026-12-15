-- 공유 MySQL 8.4(nxt-kusj-dl-3tier)에 우리 팀 전용 DB와 전용 사용자를 만든다. (이슈 #5)
--
-- 실행 주체: 운영자가 준 관리 계정. 아직 받지 못했다. 받은 뒤에만 실행한다.
-- 규칙:
--   * 이 파일에는 실제 비밀번호를 쓰지 않는다. <APP_PASSWORD> 를 실행 직전에 로컬에서 바꾼다.
--     바꾼 사본은 레포 밖(%USERPROFILE%\.kusj\)에 두고 실행 후 지운다.
--   * 다른 DB, 다른 사용자, 인스턴스 설정(SET GLOBAL 등)을 건드리지 않는다.
--   * 전용 사용자는 kusj_dl_18 안에서만 권한을 갖는다. TLS 접속을 강제한다.
--   * 시각은 UTC 로 저장한다(백엔드가 연결 시 time_zone='+00:00' 을 건다).
--
-- 실행 예 (관리 계정 비밀번호는 환경변수 MYSQL_PWD 로 넘기고 명령행에 쓰지 않는다):
--   mysql --ssl-mode=REQUIRED -h nxt-kusj-dl-3tier.c89gcme2mmcs.us-east-1.rds.amazonaws.com -u <ADMIN_USER> < create-database.sql

CREATE DATABASE IF NOT EXISTS `kusj_dl_18`
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_0900_ai_ci;

-- '%' 는 EC2 공인 IP 가 재시작 때 바뀌므로 호스트를 고정하지 못해서 쓴다.
-- 방어선은 강한 비밀번호, REQUIRE SSL, 그리고 kusj_dl_18 한정 권한이다.
CREATE USER IF NOT EXISTS 'kusj_dl_18_app'@'%'
  IDENTIFIED BY '<APP_PASSWORD>'
  REQUIRE SSL;

-- 이미 있는 사용자라도 TLS 요구는 다시 건다(비밀번호는 바꾸지 않는다).
ALTER USER 'kusj_dl_18_app'@'%' REQUIRE SSL;

-- 이 DB 안에서 테이블, 인덱스를 만들고 데이터를 다루는 데 필요한 권한만 준다.
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP
  ON `kusj_dl_18`.* TO 'kusj_dl_18_app'@'%';

-- 확인용(결과에 다른 DB 권한이 없어야 한다)
SHOW GRANTS FOR 'kusj_dl_18_app'@'%';
