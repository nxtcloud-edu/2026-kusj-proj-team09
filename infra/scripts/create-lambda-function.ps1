<#
.SYNOPSIS
  탐지 워커 Lambda 함수 kusj-dl-18-detect-worker 를 만든다 (이슈 #10). 여러 번 실행해도 안전하다.
.DESCRIPTION
  zip, ARM64, 3,008MB, 60초, 기존 역할 SafeRole-kusj-dl-18 (새 역할 없음), Function URL 없음, 레이어 없음.
  환경 변수: ORT_NUM_THREADS=2, MODEL_DIR.
  함수가 없으면 -CodeDir(기본 infra/lambda-placeholder)를 zip 으로 묶어 만들고, 있으면 설정만 같은 값으로 갱신한다.
  코드 갱신은 deploy-lambda.ps1(#8)을 쓴다.
  CloudWatch 로그 그룹 보존 기간 설정을 시도하고 결과를 출력한다(불가하면 경고만 낸다).
#>
param(
    [string]$FunctionName = 'kusj-dl-18-detect-worker',
    [string]$RoleName = 'SafeRole-kusj-dl-18',
    [string]$CodeDir = (Join-Path $PSScriptRoot '..\lambda-placeholder'),
    [string]$Runtime = 'python3.12',
    [string]$Handler = 'lambda_function.lambda_handler',
    [int]$MemoryMb = 3008,
    [int]$TimeoutSeconds = 60,
    [string]$ModelDir = '/var/task/models',
    [int]$LogRetentionDays = 7,
    [string]$Region = 'us-east-1',
    [int]$MaxRetry = 12,
    [int]$RetrySeconds = 10
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($FunctionName -notlike 'kusj-dl-18*') { throw '함수 이름은 kusj-dl-18 로 시작해야 한다.' }

function Invoke-Aws([string[]]$AwsArgs) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & aws @AwsArgs '--region' $Region 2>&1 } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw (($out | Out-String) -replace 'Encoded authorization failure message:[\s\S]*', '').Trim() }
    return ($out | Out-String).Trim()
}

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

$account = Invoke-Aws @('sts', 'get-caller-identity', '--query', 'Account', '--output', 'text')
$roleArn = "arn:aws:iam::${account}:role/$RoleName"

# 함수가 이미 있는지 확인. 없는 함수는 태그가 없어 AccessDenied 로 보일 수 있으므로 ResourceNotFound 와 함께 본다.
$exists = $false
try { Invoke-Aws @('lambda', 'get-function-configuration', '--function-name', $FunctionName, '--query', 'FunctionName', '--output', 'text') | Out-Null; $exists = $true }
catch { if ($_.Exception.Message -notmatch 'ResourceNotFound|AccessDenied|explicit deny') { throw } }

$envJson = (@{ Variables = [ordered]@{ ORT_NUM_THREADS = '2'; MODEL_DIR = $ModelDir } } | ConvertTo-Json -Compress)
$envFile = [IO.Path]::GetTempFileName()
[IO.File]::WriteAllText($envFile, $envJson, (New-Object Text.UTF8Encoding $false))

try {
    if (-not $exists) {
        if (-not (Test-Path (Join-Path $CodeDir "$($Handler.Split('.')[0]).py"))) { throw "$CodeDir 에 핸들러 파일이 없다." }
        $zip = Join-Path ([IO.Path]::GetTempPath()) ("lambda-" + [guid]::NewGuid().ToString('N') + '.zip')
        Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::CreateFromDirectory((Resolve-Path $CodeDir).Path, $zip)
        try {
            Invoke-Aws @('lambda', 'create-function', '--function-name', $FunctionName, '--runtime', $Runtime, '--role', $roleArn,
                '--handler', $Handler, '--zip-file', "fileb://$zip", '--architectures', 'arm64', '--memory-size', "$MemoryMb",
                '--timeout', "$TimeoutSeconds", '--environment', "file://$envFile", '--package-type', 'Zip',
                '--query', 'FunctionArn', '--output', 'text') | Out-Null
        } finally { Remove-Item $zip -ErrorAction SilentlyContinue }
        Write-Host "생성: $FunctionName"
    } else {
        Write-Host "이미 있음: $FunctionName (설정을 같은 값으로 갱신)"
        Invoke-AwsRetry @('lambda', 'update-function-configuration', '--function-name', $FunctionName, '--memory-size', "$MemoryMb",
            '--timeout', "$TimeoutSeconds", '--environment', "file://$envFile", '--query', 'LastUpdateStatus', '--output', 'text') | Out-Null
    }
} finally { Remove-Item $envFile -ErrorAction SilentlyContinue }

Invoke-AwsRetry @('lambda', 'wait', 'function-active-v2', '--function-name', $FunctionName) | Out-Null
Invoke-AwsRetry @('lambda', 'wait', 'function-updated-v2', '--function-name', $FunctionName) | Out-Null

# 로그 보존 기간: 로그 그룹이 없으면 만들고 보존 기간을 건다. 권한이 없으면 경고만 낸다.
$logGroup = "/aws/lambda/$FunctionName"
try {
    try { Invoke-AwsRetry @('logs', 'create-log-group', '--log-group-name', $logGroup) | Out-Null } catch { if ($_.Exception.Message -notmatch 'ResourceAlreadyExists') { throw } }
    Invoke-AwsRetry @('logs', 'put-retention-policy', '--log-group-name', $logGroup, '--retention-in-days', "$LogRetentionDays") | Out-Null
    Write-Host "로그 보존 기간 $LogRetentionDays 일 설정: $logGroup"
} catch {
    Write-Warning ("로그 보존 기간을 설정하지 못했다: " + (($_.Exception.Message -split "`n")[0]))
}

Write-Host "`n== 함수 설정 =="
Invoke-Aws @('lambda', 'get-function-configuration', '--function-name', $FunctionName, '--query',
    '{Name:FunctionName,State:State,Update:LastUpdateStatus,Pkg:PackageType,Runtime:Runtime,Arch:Architectures[0],Memory:MemorySize,Timeout:Timeout,Env:Environment.Variables,Layers:Layers}', '--output', 'json')
