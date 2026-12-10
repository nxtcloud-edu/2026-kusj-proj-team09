<#
.SYNOPSIS
  폴더를 zip 으로 묶어 Amplify 앱에 배포한다 (이슈 #63). 한 번 실행하면 재배포된다.
.DESCRIPTION
  폴더 -> zip -> create-deployment -> 업로드 URL로 PUT -> start-deployment -> 완료 대기 -> URL 출력.
  새 앱은 만들지 않고 기존 앱(dnll8yggcu2wb)과 브랜치(main)만 쓴다.
  -ApiBaseUrl 을 주면 배포용 복사본의 config.js 를 window.APP_CONFIG = { apiBaseUrl } 로 덮어쓴다.
  원본 폴더는 바꾸지 않는다. 시크릿을 넣지 않는다.
.PARAMETER Folder
  배포할 폴더. 기본은 레포 루트의 frontend.
.PARAMETER ApiBaseUrl
  API Gateway 주소. 비우면 config.js 를 건드리지 않는다.
#>
param(
    [string]$Folder = 'frontend',
    [string]$ApiBaseUrl = '',
    [string]$AppId = 'dnll8yggcu2wb',
    [string]$Branch = 'main',
    [string]$Region = 'us-east-1',
    [int]$TimeoutSeconds = 300
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-Aws([string[]]$AwsArgs) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & aws @AwsArgs '--region' $Region 2>&1 } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw (($out | Out-String) -replace 'Encoded authorization failure message:[\s\S]*', '').Trim() }
    return ($out | Out-String).Trim()
}

if (-not (Test-Path -LiteralPath $Folder -PathType Container)) { throw "폴더가 없다: $Folder" }
$src = (Resolve-Path -LiteralPath $Folder).Path
if (-not (Test-Path (Join-Path $src 'index.html'))) { throw "$src 에 index.html 이 없다." }
if ($ApiBaseUrl -and $ApiBaseUrl -notmatch '^https://[^\s''"]+$') { throw '-ApiBaseUrl 은 https:// 로 시작하는 주소여야 한다.' }

# 앱과 브랜치가 있는지 확인 (없으면 새로 만들지 않고 중단)
Invoke-Aws @('amplify', 'get-branch', '--app-id', $AppId, '--branch-name', $Branch, '--query', 'branch.branchName', '--output', 'text') | Out-Null
$domain = Invoke-Aws @('amplify', 'get-app', '--app-id', $AppId, '--query', 'app.defaultDomain', '--output', 'text')

# 배포용 복사본을 만든다
$work = Join-Path ([IO.Path]::GetTempPath()) ("amplify-" + [guid]::NewGuid().ToString('N'))
$stage = Join-Path $work 'site'
New-Item -ItemType Directory -Path $stage | Out-Null
$zip = Join-Path $work 'site.zip'
try {
    Copy-Item -Path (Join-Path $src '*') -Destination $stage -Recurse
    if ($ApiBaseUrl) {
        $js = "window.APP_CONFIG = { apiBaseUrl: '$ApiBaseUrl' };`n"
        [IO.File]::WriteAllText((Join-Path $stage 'config.js'), $js, (New-Object Text.UTF8Encoding $false))
    }

    # zip 경로 구분자를 '/' 로 고정한다 (PowerShell 5.1 Compress-Archive 는 '\' 를 쓴다)
    Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
    $fs = [IO.File]::Open($zip, 'Create')
    $za = New-Object IO.Compression.ZipArchive($fs, [IO.Compression.ZipArchiveMode]::Create)
    try {
        $root = (Resolve-Path $stage).Path.TrimEnd('\') + '\'
        foreach ($f in Get-ChildItem -Path $stage -Recurse -File) {
            $name = $f.FullName.Substring($root.Length).Replace('\', '/')
            [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($za, $f.FullName, $name, [IO.Compression.CompressionLevel]::Optimal)
        }
    } finally { $za.Dispose(); $fs.Dispose() }
    Write-Host ("zip 크기: {0:N0} 바이트" -f (Get-Item $zip).Length)

    $dep = Invoke-Aws @('amplify', 'create-deployment', '--app-id', $AppId, '--branch-name', $Branch, '--output', 'json') | ConvertFrom-Json
    $jobId = $dep.jobId
    Write-Host "배포 작업: $jobId"

    # 업로드 URL 은 임시 서명 URL 이다. 로그에 남기지 않는다.
    $code = & curl.exe -s -S -o NUL -w '%{http_code}' -X PUT --data-binary "@$zip" $dep.zipUploadUrl
    if ($code -ne '200') { throw "zip 업로드 실패: HTTP $code" }

    Invoke-Aws @('amplify', 'start-deployment', '--app-id', $AppId, '--branch-name', $Branch, '--job-id', $jobId, '--query', 'jobSummary.status', '--output', 'text') | Out-Null

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $status = ''
    do {
        Start-Sleep -Seconds 3
        $status = Invoke-Aws @('amplify', 'get-job', '--app-id', $AppId, '--branch-name', $Branch, '--job-id', $jobId, '--query', 'job.summary.status', '--output', 'text')
        Write-Host "  상태: $status"
    } while ($status -in @('PENDING', 'PROVISIONING', 'RUNNING') -and (Get-Date) -lt $deadline)
    if ($status -ne 'SUCCEED') { throw "배포가 성공하지 못했다: $status" }
} finally {
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host "`n배포 완료: https://$Branch.$domain"
