<#
.SYNOPSIS
  결과 버킷에 CORS 를 설정한다 (이슈 #12). 여러 번 실행해도 안전하다(같은 설정을 덮어쓴다).
.DESCRIPTION
  허용 Origin 은 Amplify 기본 URL 하나, 메서드는 POST 만. Origin 에 * 를 쓰지 않는다.
  -Origin 을 생략하면 Amplify 앱(dnll8yggcu2wb)의 기본 도메인으로 https://main.<기본도메인> 을 만든다.
  Amplify 도메인이 바뀌면 이 스크립트를 -Origin 과 함께 다시 실행한다.
  선행: setup-results-bucket.ps1 (#4), deploy-frontend.ps1 (#63)
#>
param(
    [string]$Bucket = 'kusj-dl-18-results',
    [string]$Origin = '',
    [string]$AppId = 'dnll8yggcu2wb',
    [string]$Branch = 'main',
    [string]$Region = 'us-east-1'
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-Aws([string[]]$AwsArgs) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & aws @AwsArgs '--region' $Region 2>&1 } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw (($out | Out-String) -replace 'Encoded authorization failure message:[\s\S]*', '').Trim() }
    return ($out | Out-String).Trim()
}

if ($Bucket -notlike 'kusj-dl-18*') { throw '버킷 이름은 kusj-dl-18 로 시작해야 한다.' }
if (-not $Origin) {
    $domain = Invoke-Aws @('amplify', 'get-app', '--app-id', $AppId, '--query', 'app.defaultDomain', '--output', 'text')
    $Origin = "https://$Branch.$domain"
}
if ($Origin -notmatch '^https://[A-Za-z0-9.-]+$' -or $Origin.Contains('*')) { throw "허용 Origin 형식이 올바르지 않다: $Origin" }

$cors = @{
    CORSRules = @(@{
        AllowedOrigins = @($Origin)
        AllowedMethods = @('POST')
        AllowedHeaders = @('Content-Type')
        ExposeHeaders  = @('ETag')
        MaxAgeSeconds  = 3600
    })
} | ConvertTo-Json -Depth 5 -Compress

$f = [IO.Path]::GetTempFileName()
try {
    [IO.File]::WriteAllText($f, $cors, (New-Object Text.UTF8Encoding $false))
    # 버킷이 태그를 받기 전이면 거부될 수 있으므로 상한을 두고 재시도한다.
    for ($i = 1; $i -le 12; $i++) {
        try { Invoke-Aws @('s3api', 'put-bucket-cors', '--bucket', $Bucket, '--cors-configuration', "file://$f") | Out-Null; break }
        catch {
            if ($_.Exception.Message -match 'AccessDenied|explicit deny' -and $i -lt 12) { Write-Host "  대기 ($i/12)..."; Start-Sleep -Seconds 10 } else { throw }
        }
    }
} finally { Remove-Item $f -ErrorAction SilentlyContinue }

Write-Host "CORS 설정 완료. 허용 Origin: $Origin"
Invoke-Aws @('s3api', 'get-bucket-cors', '--bucket', $Bucket, '--output', 'json')
