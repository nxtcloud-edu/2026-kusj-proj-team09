# 공유 MySQL 접속 검증 (#5)

2026-12-12 기존 팀 EC2의 서비스 사용자 kusj로 공유 RDS의 db_18에 접속했다.

| 검증 | 관측 결과 |
| --- | --- |
| TLS | 공식 us-east-1 RDS CA와 서버 호스트명 검증을 사용했다. TLSv1.3, TLS_AES_256_GCM_SHA384로 연결됐다. |
| UTC | 세션에 SET SESSION time_zone='+00:00'을 적용한 뒤 같은 연결에서 @@session.time_zone이 +00:00이며 NOW()=UTC_TIMESTAMP()임을 확인했다. |
| 스키마 | DATABASE()가 db_18을 반환했다. SHOW COLUMNS FROM db_18.masking_jobs에서 16개 열을 확인했다. |
| 계정 권한 | SHOW GRANTS FOR CURRENT_USER()에 전역 USAGE 및 db_18.*의 ALL PRIVILEGES가 있었다. 해당 스키마에서 테이블 정의 변경도 가능하다. |

확인한 열은 job_id, client_id, file_type, pipeline_mode, page_count, detected_count, detected_by_type, status, error_code, s3_object_key, result_saved_at, created_at, updated_at, completed_at, expires_at, deleted_at이다. 현재 계정과 해당 테이블의 메타데이터만 조회했다.

[EC2 검증 절차](9-env-injection.md)
