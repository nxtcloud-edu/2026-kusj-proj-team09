<#
.SYNOPSIS
  폴더를 zip 으로 묶어 Amplify 앱에 배포한다 (이슈 #63). 한 번 실행하면 재배포된다.
.DESCRIPTION
  폴더 -> zip -> create-deployment -> 업로드 URL로 PUT -> start-deployment -> 완료 대기 -> URL 출력.
  새 앱은 만들지 않고 기존 앱(dnll8yggcu2wb)과 브랜치(main)만 쓴다.
  -ApiBaseUrl 을 주면 배포용 복사본의 config.js 에 API_BASE_URL 을 설정한다.
  원본 폴더는 바꾸지 않는다. 시크릿을 넣지 않는다.
.PARAMETER Folder
  배포할 폴더. 기본은 레포 루트의 frontend.
.PARAMETER ApiBaseUrl
  HTTPS API Gateway 주소. 생략하면 config.js 에서 공개 API 주소만 읽는다.
.PARAMETER WhatIf
  파일 검증과 ZIP 생성까지만 수행한다. AWS를 호출하지 않는다.
#>
param(
    [string]$Folder = 'frontend',
    [string]$ApiBaseUrl = '',
    [string]$AppId = 'dnll8yggcu2wb',
    [string]$Branch = 'main',
    [string]$Region = 'us-east-1',
    [int]$TimeoutSeconds = 300,
    [switch]$WhatIf
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-Aws([string[]]$AwsArgs) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & aws @AwsArgs '--region' $Region 2>&1 } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw "AWS CLI failed ($($AwsArgs[1]), exit $LASTEXITCODE)." }
    return ($out | Out-String).Trim()
}

function Get-ApiBase([string]$Value) {
    # Accept an origin, optional stage path, or an already complete API base.
    # Check the original text before System.Uri can normalize ambiguous inputs.
    $uri = $null
    if ($Value -cnotmatch '^https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~-]+)*/?\z' -or
        $Value -match '/\.{1,2}(/|$)' -or
        -not [Uri]::TryCreate($Value, [UriKind]::Absolute, [ref]$uri) -or
        $uri.HostNameType -notin @('Dns', 'IPv4')) {
        throw 'Invalid API base. Supply an absolute HTTPS URL without credentials, query or fragment.'
    }
    $base = $uri.AbsoluteUri.TrimEnd('/')
    if (-not $uri.AbsolutePath.TrimEnd('/').EndsWith('/api/v1', [StringComparison]::Ordinal)) {
        if ($uri.AbsolutePath -match '/api(/|$)') { throw 'The API path must end in /api/v1.' }
        $base += '/api/v1'
    }
    return $base
}

if (-not (Test-Path -LiteralPath $Folder -PathType Container)) { throw 'Frontend folder is missing.' }
$src = (Resolve-Path -LiteralPath $Folder).Path
$sourceDir = Get-Item -LiteralPath $src -Force
for ($parent = $sourceDir; $null -ne $parent; $parent = $parent.Parent) {
    if ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked source paths are not allowed.' }
}
# Enumerate each approved directory individually, checking links before descending.
$assets = @('index.html', 'styles.css', 'about.html', 'about.css', 'waybill.png', 'js/waybill.js', 'config.js', 'js/api.js', 'js/app.js', 'js/file-processor.js',
            'js/mask-controller.js', 'js/mask-editor.js', 'js/mask-exporter.js', 'js/state.js', 'js/storage-history.js')
$files = @{}
foreach ($subdir in @('', 'js')) {
    $dir = Join-Path $src $subdir
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { continue }
    foreach ($entry in Get-ChildItem -LiteralPath $dir -Force) {
        if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked frontend assets are not allowed.' }
        if ($entry.PSIsContainer -and !$subdir -and $entry.Name -ceq 'js') { continue }
        $name = if ($subdir) { "$subdir/$($entry.Name)" } else { $entry.Name }
        if ($entry.PSIsContainer -or $name -cnotin $assets) { throw 'The folder contains an unapproved frontend asset.' }
        $files[$name] = $entry.FullName
    }
}
if (!$files.ContainsKey('index.html')) { throw 'Missing index.html.' }
if ($PSBoundParameters.ContainsKey('ApiBaseUrl')) {
    $base = Get-ApiBase $ApiBaseUrl
} else {
    if (!$files.ContainsKey('config.js')) { throw 'Supply -ApiBaseUrl or a public config.js.' }
    $config = [IO.File]::ReadAllText($files['config.js'])
    $configPattern = '(?s)\A(?:\s*//[^\r\n]*(?:\r?\n|$))*\s*window\.APP_CONFIG\s*=\s*\{\s*(?:API_BASE_URL|"API_BASE_URL"|''API_BASE_URL'')\s*:\s*(["''])(?<url>[^"''\s]+)\1\s*\}\s*;?\s*\z'
    if ($config -cnotmatch $configPattern) { throw 'Supply -ApiBaseUrl or a config.js with a single API_BASE_URL.' }
    $base = Get-ApiBase $Matches.url
}

# 배포용 복사본을 만든다
$work = Join-Path ([IO.Path]::GetTempPath()) ("amplify-" + [guid]::NewGuid().ToString('N'))
$stage = Join-Path $work 'site'
New-Item -ItemType Directory -Path $stage | Out-Null
$zip = Join-Path $work 'site.zip'
try {
    foreach ($name in $files.Keys) {
        if ($name -eq 'config.js') { continue }
        $target = Join-Path $stage $name
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))
        [IO.File]::Copy($files[$name], $target)
        $content = [IO.File]::ReadAllText($target)
        if ($content -match '-----BEGIN [^-]*PRIVATE KEY-----|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|(?:aws_access_key_id|aws_secret_access_key|aws_session_token|client_secret|db_password|password|api_key|access_token)["'']?\s*[:=]\s*["'']?[^\s"'']') {
            throw 'Frontend asset contains credential material.'
        }
    }
    $settings = [ordered]@{ API_BASE_URL = $base }
    # The legacy placeholder still reads the original camel-case property.
    if ([IO.File]::ReadAllText((Join-Path $stage 'index.html')).Contains('window.APP_CONFIG.apiBaseUrl')) {
        $settings['apiBaseUrl'] = $base
    }
    $js = 'window.APP_CONFIG = ' + (ConvertTo-Json -InputObject $settings -Compress) + ";`n"
    [IO.File]::WriteAllText((Join-Path $stage 'config.js'), $js, (New-Object Text.UTF8Encoding $false))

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
    if ($WhatIf) { Write-Host 'Offline ZIP check passed.'; return }

    Invoke-Aws @('amplify', 'get-branch', '--app-id', $AppId, '--branch-name', $Branch, '--query', 'branch.branchName', '--output', 'text') | Out-Null
    $domain = Invoke-Aws @('amplify', 'get-app', '--app-id', $AppId, '--query', 'app.defaultDomain', '--output', 'text')

    $dep = Invoke-Aws @('amplify', 'create-deployment', '--app-id', $AppId, '--branch-name', $Branch, '--output', 'json') | ConvertFrom-Json
    $jobId = $dep.jobId
    Write-Host "배포 작업: $jobId"

    # 업로드 URL 은 임시 서명 URL 이다. 로그에 남기지 않는다.
    $code = & curl.exe -s -S -o NUL -w '%{http_code}' -X PUT --data-binary "@$zip" $dep.zipUploadUrl
    if ($LASTEXITCODE -ne 0 -or $code -ne '200') { throw 'ZIP upload failed.' }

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
    $tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
    if ([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($work)) -eq $tempRoot -and
        [IO.Path]::GetFileName($work) -match '^amplify-[0-9a-f]{32}$') {
        Remove-Item -LiteralPath $work -Recurse -Force
    }
}

Write-Host "`n배포 완료: https://$Branch.$domain"
