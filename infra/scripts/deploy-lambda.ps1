<#
.SYNOPSIS
  zip 파일을 기존 Lambda 함수에 배포한다 (이슈 #8). 컨테이너 이미지(ECR)와 레이어는 쓰지 않는다.
.DESCRIPTION
  1. 압축 해제 크기 검사: 250MB(262,144,000 바이트)를 넘으면 큰 항목 목록을 출력하고 중단한다.
  2. zip 이 50MB 이하이면 직접 업로드, 초과이면 S3 를 거쳐 업로드한다. S3 임시 객체는 배포 후 지운다.
  3. update-function-code, 완료 대기(function-updated).
  4. 함수 생성 직후 약 1분은 ControlOnlyOwnResources 에 의해 수정이 거부되므로 대기와 재시도(상한 있음)를 한다.
  함수 생성은 create-lambda-function.ps1(#10)이 한다. 이 스크립트는 함수가 없으면 중단한다.
.PARAMETER ZipPath
  배포할 zip 경로.
.PARAMETER FunctionName
  함수 이름. kusj-dl-18 로 시작해야 한다.
.PARAMETER StagingBucket, StagingPrefix
  50MB 초과 시 거치는 S3 위치. 접두사는 results/ 가 아니어야 한다(Lifecycle 대상 구분). 배포 후 객체를 지운다.
#>
param(
    [Parameter(Mandatory = $true)][string]$ZipPath,
    [string]$FunctionName = 'kusj-dl-18-detect-worker',
    [string]$Region = 'us-east-1',
    [string]$StagingBucket = 'kusj-dl-18-results',
    [string]$StagingPrefix = 'lambda-deploy/',
    [int]$MaxRetry = 12,
    [int]$RetrySeconds = 10
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$DirectLimit = 50MB                 # 직접 업로드 한도
$UnzippedLimit = 262144000          # CodeSizeUnzipped 한도(250MB)

if ($FunctionName -notlike 'kusj-dl-18*') { throw '함수 이름은 kusj-dl-18 로 시작해야 한다.' }
if ($StagingPrefix -like 'results/*') { throw 'StagingPrefix 는 results/ 가 아니어야 한다.' }
if (-not (Test-Path -LiteralPath $ZipPath -PathType Leaf)) { throw "zip 파일이 없다: $ZipPath" }
$zip = (Resolve-Path -LiteralPath $ZipPath).Path

function Invoke-Aws([string[]]$AwsArgs) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & aws @AwsArgs '--region' $Region 2>&1 } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw (($out | Out-String) -replace 'Encoded authorization failure message:[\s\S]*', '').Trim() }
    return ($out | Out-String).Trim()
}

# 생성 직후 태그가 붙기 전에는 AccessDenied 가 나므로 상한을 두고 재시도한다.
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

# 1. 압축 해제 크기 검사
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
$za = [IO.Compression.ZipFile]::OpenRead($zip)
try {
    $entries = @($za.Entries | Where-Object { $_.Name -ne '' })
    $unzipped = [long]0
    foreach ($e in $entries) { $unzipped += $e.Length }
    $top = $entries | Sort-Object Length -Descending | Select-Object -First 10
} finally { $za.Dispose() }
$zipSize = (Get-Item -LiteralPath $zip).Length
Write-Host ("zip 크기: {0:N0} 바이트, 압축 해제 크기: {1:N0} 바이트 (한도 {2:N0})" -f $zipSize, $unzipped, $UnzippedLimit)
if ($unzipped -gt $UnzippedLimit) {
    Write-Host '큰 항목 상위 10개:'
    foreach ($e in $top) { Write-Host ("  {0,14:N0}  {1}" -f $e.Length, $e.FullName) }
    throw ("압축 해제 크기가 250MB 한도를 {0:N0} 바이트 넘는다. 배포하지 않는다." -f ($unzipped - $UnzippedLimit))
}

# 2. 함수 존재 확인 (생성 직후 조회도 막힐 수 있어 재시도)
Invoke-AwsRetry @('lambda', 'get-function-configuration', '--function-name', $FunctionName, '--query', 'FunctionName', '--output', 'text') | Out-Null

# 3. 업로드
$s3Key = ''
try {
    if ($zipSize -le $DirectLimit) {
        Write-Host '직접 업로드'
        Invoke-AwsRetry @('lambda', 'update-function-code', '--function-name', $FunctionName, '--zip-file', "fileb://$zip", '--query', 'LastUpdateStatus', '--output', 'text') | Out-Null
    } else {
        $s3Key = $StagingPrefix.TrimEnd('/') + '/' + $FunctionName + '-' + [guid]::NewGuid().ToString('N') + '.zip'
        Write-Host "S3 경유 업로드: s3://$StagingBucket/$s3Key (배포 후 삭제)"
        Invoke-AwsRetry @('s3', 'cp', $zip, "s3://$StagingBucket/$s3Key", '--only-show-errors') | Out-Null
        Invoke-AwsRetry @('lambda', 'update-function-code', '--function-name', $FunctionName, '--s3-bucket', $StagingBucket, '--s3-key', $s3Key, '--query', 'LastUpdateStatus', '--output', 'text') | Out-Null
    }
    # 4. 완료 대기
    Invoke-Aws @('lambda', 'wait', 'function-updated-v2', '--function-name', $FunctionName) | Out-Null
} finally {
    if ($s3Key) { try { Invoke-Aws @('s3', 'rm', "s3://$StagingBucket/$s3Key", '--only-show-errors') | Out-Null } catch { Write-Warning "S3 임시 객체를 지우지 못했다: s3://$StagingBucket/$s3Key" } }
}

Write-Host "`n== 배포 결과 =="
Invoke-Aws @('lambda', 'get-function-configuration', '--function-name', $FunctionName, '--query',
    '{Name:FunctionName,State:State,Update:LastUpdateStatus,CodeSize:CodeSize,Runtime:Runtime,Arch:Architectures[0],Memory:MemorySize,Timeout:Timeout,Sha256:CodeSha256}', '--output', 'json')
