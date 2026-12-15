<#
.SYNOPSIS
  결과 보관용 S3 버킷 kusj-dl-18-results 를 만들고 보안 설정을 적용한다 (이슈 #4). 여러 번 실행해도 안전하다.
.DESCRIPTION
  - 퍼블릭 액세스 차단 4항목
  - 기본 암호화 SSE-S3(AES256)
  - 버킷 정책: aws:SecureTransport=false 요청 Deny
  - Lifecycle: results/ 접두사 1일 후 삭제
  CORS 는 #12 (set-results-cors.ps1) 에서 설정한다.
  마지막에 완료 조건 3개(직접 URL 403, HTTP 거부, Lifecycle 확인)를 검사한다.
#>
param(
    [string]$Bucket = 'kusj-dl-18-results',
    [string]$Region = 'us-east-1',
    [int]$MaxRetry = 12,
    [int]$RetrySeconds = 10
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($Bucket -notlike 'kusj-dl-18*') { throw '버킷 이름은 kusj-dl-18 로 시작해야 한다.' }

function Invoke-Aws([string[]]$AwsArgs) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & aws @AwsArgs '--region' $Region 2>&1 } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw (($out | Out-String) -replace 'Encoded authorization failure message:[\s\S]*', '').Trim() }
    return ($out | Out-String).Trim()
}

# 생성 직후 약 1분은 태그가 없어 수정이 ControlOnlyOwnResources 에 거부된다. 상한을 두고 재시도한다.
function Invoke-AwsRetry([string[]]$AwsArgs) {
    for ($i = 1; $i -le $MaxRetry; $i++) {
        try { return Invoke-Aws $AwsArgs }
        catch {
            if ($_.Exception.Message -match 'AccessDenied|explicit deny|not authorized' -and $i -lt $MaxRetry) {
                Write-Host "  태그 반영 대기 ($i/$MaxRetry)..."; Start-Sleep -Seconds $RetrySeconds
            } else { throw }
        }
    }
}

# JSON 은 임시 파일로 넘겨 인자 따옴표 문제를 피한다.
function Write-TempJson([string]$Json) {
    $f = [IO.Path]::GetTempFileName()
    [IO.File]::WriteAllText($f, $Json, (New-Object Text.UTF8Encoding $false))
    return $f
}

# 1. 버킷 생성 (us-east-1 은 LocationConstraint 를 쓰지 않는다)
$exists = $true
try { Invoke-Aws @('s3api', 'head-bucket', '--bucket', $Bucket) | Out-Null } catch { $exists = $false }
if ($exists) { Write-Host "이미 있음: $Bucket" }
else {
    Invoke-Aws @('s3api', 'create-bucket', '--bucket', $Bucket) | Out-Null
    Write-Host "생성: $Bucket"
}

# 2. 퍼블릭 액세스 차단 4항목
Invoke-AwsRetry @('s3api', 'put-public-access-block', '--bucket', $Bucket, '--public-access-block-configuration',
    'BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true') | Out-Null

# 3. 기본 암호화 SSE-S3
$enc = '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
$f = Write-TempJson $enc
try { Invoke-AwsRetry @('s3api', 'put-bucket-encryption', '--bucket', $Bucket, '--server-side-encryption-configuration', "file://$f") | Out-Null } finally { Remove-Item $f -ErrorAction SilentlyContinue }

# 4. 버킷 정책: 비TLS 요청 Deny
$policy = @"
{"Version":"2012-10-17","Statement":[{"Sid":"DenyInsecureTransport","Effect":"Deny","Principal":"*","Action":"s3:*","Resource":["arn:aws:s3:::$Bucket","arn:aws:s3:::$Bucket/*"],"Condition":{"Bool":{"aws:SecureTransport":"false"}}}]}
"@
$f = Write-TempJson $policy
try { Invoke-AwsRetry @('s3api', 'put-bucket-policy', '--bucket', $Bucket, '--policy', "file://$f") | Out-Null } finally { Remove-Item $f -ErrorAction SilentlyContinue }

# 5. Lifecycle: results/ 1일 후 삭제 (미완료 멀티파트 업로드도 1일 뒤 정리)
$lc = '{"Rules":[{"ID":"expire-results-1day","Status":"Enabled","Filter":{"Prefix":"results/"},"Expiration":{"Days":1},"AbortIncompleteMultipartUpload":{"DaysAfterInitiation":1}}]}'
$f = Write-TempJson $lc
try { Invoke-AwsRetry @('s3api', 'put-bucket-lifecycle-configuration', '--bucket', $Bucket, '--lifecycle-configuration', "file://$f") | Out-Null } finally { Remove-Item $f -ErrorAction SilentlyContinue }

# ---- 완료 조건 확인 ----
Write-Host "`n== 설정 확인 =="
Invoke-Aws @('s3api', 'get-public-access-block', '--bucket', $Bucket, '--query', 'PublicAccessBlockConfiguration', '--output', 'json')
Invoke-Aws @('s3api', 'get-bucket-encryption', '--bucket', $Bucket, '--query', 'ServerSideEncryptionConfiguration.Rules[0].ApplyServerSideEncryptionByDefault.SSEAlgorithm', '--output', 'text')

Write-Host "`n== 완료 조건 1: 객체 URL 직접 접근 403 =="
$url = "https://$Bucket.s3.$Region.amazonaws.com/results/does-not-exist.txt"
$code = & curl.exe -s -o NUL -w '%{http_code}' $url
Write-Host "GET $url -> $code"
if ($code -ne '403') { throw "직접 접근이 403 이 아니다: $code" }

Write-Host "`n== 완료 조건 2: HTTP(비TLS) 요청 거부 =="
# 서명된 요청을 평문 HTTP 로 보낸다. 버킷 정책의 명시적 Deny 가 응답해야 한다.
$httpMsg = ''
try { Invoke-Aws @('s3api', 'list-objects-v2', '--bucket', $Bucket, '--max-items', '1', '--endpoint-url', "http://s3.$Region.amazonaws.com") | Out-Null }
catch { $httpMsg = $_.Exception.Message }
if ($httpMsg -notmatch 'AccessDenied') { throw 'HTTP 요청이 거부되지 않았다.' }
Write-Host ('HTTP 요청 거부됨: ' + (($httpMsg -replace '\s+',' ') -replace '^.*?(An error occurred)','$1'))

Write-Host "`n== 완료 조건 3: Lifecycle =="
Invoke-Aws @('s3api', 'get-bucket-lifecycle-configuration', '--bucket', $Bucket, '--output', 'json')
