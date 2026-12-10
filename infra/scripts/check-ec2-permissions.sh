#!/usr/bin/env bash
# EC2(인스턴스 프로필 SafeInstanceProfile-kusj-dl-18, 안의 역할은 SafeRole-kusj-dl-18)에서 실행하는 권한 점검 (이슈 #7).
# 사용: EC2에서 bash check-ec2-permissions.sh   (로컬에서는 scp로 올린 뒤 ssh로 실행. 한글이 깨지므로 파이프로 보내지 않는다)
# 자격 증명 값은 출력하지 않는다. 12자리 계정 ID는 <ACCOUNT_ID>로 가려서 출력한다.
# 점검용 객체(results/_probe/...)는 끝에 반드시 지운다. Lambda 호출 페이로드는 빈 객체다(개인정보 없음).
set -uo pipefail

REGION="${AWS_REGION:-us-east-1}"
FUNCTION="${LAMBDA_FUNCTION_NAME:-kusj-dl-18-detect-worker}"
BUCKET="${RESULT_BUCKET:-kusj-dl-18-results}"
KEY="results/_probe/$(cat /proc/sys/kernel/random/uuid).txt"
WORK="$(mktemp -d)"
export AWS_DEFAULT_REGION="$REGION"
CLEANUP_NEEDED=0

mask() { sed -E 's/[0-9]{12}/<ACCOUNT_ID>/g' | tr '\n' ' ' | cut -c1-300; }
row()  { printf '%-34s %-5s %s\n' "$1" "$2" "$3"; }

cleanup() {
  if [ "$CLEANUP_NEEDED" = 1 ]; then
    aws s3api delete-object --bucket "$BUCKET" --key "$KEY" >/dev/null 2>&1
    if aws s3api head-object --bucket "$BUCKET" --key "$KEY" >/dev/null 2>&1; then
      echo "WARNING: probe object remains: s3://$BUCKET/$KEY"
    fi
  fi
  rm -rf "$WORK"
}
trap cleanup EXIT

printf '%-34s %-5s %s\n' "점검 항목" "결과" "상세"

# 1. 호출 주체
OUT=$(aws sts get-caller-identity --query Arn --output text 2>&1); RC=$?
if [ $RC -eq 0 ] && echo "$OUT" | grep -q 'assumed-role/SafeRole-kusj-dl-18/'; then
  row "sts:GetCallerIdentity" "PASS" "$(echo "$OUT" | mask)"
else
  row "sts:GetCallerIdentity" "FAIL" "$(echo "$OUT" | mask)"
fi

# 2. Lambda 호출 (lambda:InvokeFunction)
START_MS=$(( ($(date +%s) - 5) * 1000 ))
echo '{}' > "$WORK/payload.json"
OUT=$(aws lambda invoke --function-name "$FUNCTION" --payload "fileb://$WORK/payload.json" --log-type Tail \
      --query '[StatusCode,FunctionError,LogResult]' --output text "$WORK/resp.json" 2>&1); RC=$?
if [ $RC -eq 0 ]; then
  STATUS=$(echo "$OUT" | awk '{print $1}'); FERR=$(echo "$OUT" | awk '{print $2}')
  row "lambda:InvokeFunction" "PASS" "StatusCode=$STATUS FunctionError=$FERR (응답 본문은 기록하지 않음)"
  # 호출 응답의 Tail 로그에서 RequestId만 뽑는다.
  REQ=$(echo "$OUT" | awk '{print $3}' | base64 -d 2>/dev/null | grep -o 'RequestId: [0-9a-f-]*' | head -1 | awk '{print $2}')
else
  REQ=""
  row "lambda:InvokeFunction" "FAIL" "$(echo "$OUT" | mask)"
fi

# 3. S3: Presigned POST 업로드, HeadObject, Presigned GET, DeleteObject
echo "probe $(date -u +%FT%TZ)" > "$WORK/probe.txt"
python3 - "$BUCKET" "$KEY" "$WORK/post.json" <<'PY' 2>"$WORK/presign.err"
import json, sys, boto3
bucket, key, out = sys.argv[1:4]
s3 = boto3.client("s3", region_name="us-east-1")
r = s3.generate_presigned_post(bucket, key, Fields={"Content-Type": "text/plain"},
                               Conditions=[["content-length-range", 0, 1024], {"Content-Type": "text/plain"}], ExpiresIn=120)
json.dump(r, open(out, "w"))
PY
if [ -s "$WORK/post.json" ]; then
  ARGS=()
  while IFS= read -r line; do ARGS+=(-F "$line"); done < <(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); [print(k+"="+v) for k,v in d["fields"].items()]' "$WORK/post.json")
  URL=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["url"])' "$WORK/post.json")
  CODE=$(curl -s -o "$WORK/post.out" -w '%{http_code}' -X POST "${ARGS[@]}" -F "file=@$WORK/probe.txt;type=text/plain" "$URL")
  if [ "$CODE" = "204" ] || [ "$CODE" = "200" ]; then
    CLEANUP_NEEDED=1
    row "s3 Presigned POST 업로드" "PASS" "HTTP $CODE (키 $KEY)"
  else
    CLEANUP_NEEDED=1
    row "s3 Presigned POST 업로드" "FAIL" "HTTP $CODE $(head -c 200 "$WORK/post.out" | mask)"
  fi
else
  row "s3 Presigned POST 업로드" "FAIL" "서명 생성 실패: $(head -c 200 "$WORK/presign.err" | mask)"
fi

OUT=$(aws s3api head-object --bucket "$BUCKET" --key "$KEY" --query '[ContentLength,ServerSideEncryption]' --output text 2>&1); RC=$?
if [ $RC -eq 0 ]; then row "s3:HeadObject" "PASS" "ContentLength/SSE=$OUT"; else row "s3:HeadObject" "FAIL" "$(echo "$OUT" | mask)"; fi

GURL=$(aws s3 presign "s3://$BUCKET/$KEY" --expires-in 60 2>/dev/null)
if [ -n "$GURL" ]; then
  GCODE=$(curl -s -o "$WORK/get.out" -w '%{http_code}' "$GURL")
  if [ "$GCODE" = "200" ] && cmp -s "$WORK/get.out" "$WORK/probe.txt"; then
    row "s3 Presigned GET" "PASS" "HTTP 200, 내용 일치"
  else
    row "s3 Presigned GET" "FAIL" "HTTP $GCODE"
  fi
else
  row "s3 Presigned GET" "FAIL" "서명 URL 생성 실패"
fi

OUT=$(aws s3api delete-object --bucket "$BUCKET" --key "$KEY" 2>&1); RC=$?
if [ $RC -eq 0 ] && ! aws s3api head-object --bucket "$BUCKET" --key "$KEY" >/dev/null 2>&1; then
  CLEANUP_NEEDED=0
  row "s3:DeleteObject" "PASS" "삭제 후 HeadObject 404"
else
  row "s3:DeleteObject" "FAIL" "$(echo "$OUT" | mask)"
fi

# 4. Lambda 실행 로그가 CloudWatch Logs에 기록됨 (Lambda 실행 역할 SafeRole의 AWSLambdaBasicExecutionRole)
#    로그는 몇 초 늦게 나타난다. 이 점검은 EC2 프로필의 logs 읽기 권한도 함께 시험한다.
if [ -n "$REQ" ]; then
  FOUND=""; LOGERR=""
  for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
    # 요청 ID 필터 패턴은 색인이 늦어 0건이 나올 수 있어서, 호출 이후 이벤트를 받아 요청 ID가 있는지 grep 한다.
    OUT=$(aws logs filter-log-events --log-group-name "/aws/lambda/$FUNCTION" --start-time $START_MS --no-paginate \
          --query 'events[].message' --output text 2>&1); RC=$?
    if [ $RC -ne 0 ]; then LOGERR="$OUT"; break; fi
    N=$(echo "$OUT" | grep -c "$REQ"); if [ "$N" != "0" ]; then FOUND="$N"; break; fi
    sleep 5
  done
  if [ -n "$FOUND" ]; then
    row "CloudWatch Logs 기록(Lambda)" "PASS" "RequestId가 든 로그 이벤트 ${FOUND}건 (내용은 기록하지 않음)"
  elif [ -n "$LOGERR" ]; then
    row "CloudWatch Logs 기록(Lambda)" "N/A" "EC2 프로필로 로그를 읽지 못함: $(echo "$LOGERR" | mask)"
  else
    row "CloudWatch Logs 기록(Lambda)" "FAIL" "60초 안에 로그 이벤트가 보이지 않음"
  fi
else
  row "CloudWatch Logs 기록(Lambda)" "SKIP" "호출 실패로 RequestId 없음"
fi
