<#
.SYNOPSIS
  Uploads the local backend env file to the EC2 as /etc/kusj/backend.env (issue #9). Never prints values.
.DESCRIPTION
  Local file: %USERPROFILE%\.kusj\backend.env (outside the repo; keys are listed in infra/ec2/backend.env.example).
  On the EC2 it creates the service user/group "kusj" if missing, creates /etc/kusj (root:kusj 750) and installs the file
  as root:kusj 640. The file is copied with scp to a private temp path first, so values never appear in a command line,
  process list, or shell history. Only key names and the final permissions are printed.
  Optionally installs the systemd unit (-InstallUnit) from infra/ec2/kusj-backend.service (does not start it).
#>
param(
    [string]$EnvFile = (Join-Path $env:USERPROFILE '.kusj\backend.env'),
    [string]$InstanceId = '',
    [string]$InstanceName = 'kusj-dl-18-api',
    [string]$KeyPath = (Join-Path $env:USERPROFILE '.ssh\kusj-dl-18-key.pem'),
    [string]$User = 'ec2-user',
    [string]$UnitPath = (Join-Path $PSScriptRoot '..\ec2\kusj-backend.service'),
    [string]$Region = 'us-east-1',
    [switch]$InstallUnit,
    [switch]$AllowEmptyDatabaseUrl
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-Aws([string[]]$AwsArgs) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & aws @AwsArgs '--region' $Region 2>&1 } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw (($out | Out-String) -replace 'Encoded authorization failure message:[\s\S]*', '').Trim() }
    return ($out | Out-String).Trim()
}

function Invoke-Native([string]$Exe, [string[]]$ArgList) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & $Exe @ArgList 2>&1 } finally { $ErrorActionPreference = $old }
    $code = $LASTEXITCODE
    $text = ($out | ForEach-Object { $_.ToString() }) -join "`n"
    if ($code -ne 0) { throw "$Exe failed ($code): $text" }
    return $text
}

if (-not (Test-Path $EnvFile)) { throw "Env file not found: $EnvFile (create it from infra/ec2/backend.env.example)" }
if (-not (Test-Path $KeyPath)) { throw "SSH key not found: $KeyPath" }

# Validate key names only. Values are never printed.
$keys = @()
$dbUrlSet = $false
foreach ($line in Get-Content -LiteralPath $EnvFile) {
    $l = $line.Trim()
    if (-not $l -or $l.StartsWith('#')) { continue }
    if ($l -notmatch '^[A-Za-z_][A-Za-z0-9_]*=') { throw 'Invalid line in env file (expected KEY=value, no quotes or export). Line content not shown.' }
    $k = $l.Substring(0, $l.IndexOf('='))
    $keys += $k
    if ($k -eq 'DATABASE_URL' -and $l.Length -gt 'DATABASE_URL='.Length) { $dbUrlSet = $true }
}
if (-not $dbUrlSet -and -not $AllowEmptyDatabaseUrl) { throw 'DATABASE_URL is empty. Fill it in, or pass -AllowEmptyDatabaseUrl to upload without it.' }
Write-Host ("Keys to upload: " + ($keys -join ', '))

if (-not $InstanceId) {
    $InstanceId = Invoke-Aws @('ec2', 'describe-instances', '--filters', "Name=tag:Name,Values=$InstanceName", 'Name=instance-state-name,Values=running',
        '--query', 'Reservations[0].Instances[0].InstanceId', '--output', 'text')
}
if (-not $InstanceId -or $InstanceId -eq 'None') { throw "No running instance named $InstanceName." }
$dns = Invoke-Aws @('ec2', 'describe-instances', '--instance-ids', $InstanceId, '--query', 'Reservations[0].Instances[0].PublicDnsName', '--output', 'text')

if ($keys -ccontains 'DB_SSL_CA') {
    if ($InstallUnit) { throw 'Install the service unit during application deployment.' }
    if ($Region -ne 'us-east-1' -or $User -ne 'ec2-user') { throw 'Unexpected team backend target.' }
    & python (Join-Path $PSScriptRoot '..\ec2\install-team-env.py') $dns --key $KeyPath --env-file $EnvFile
    if ($LASTEXITCODE -ne 0) { throw 'Team environment installation failed.' }
    return
}

$sshOpts = @('-i', $KeyPath, '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=15', '-o', 'BatchMode=yes', '-o', 'LogLevel=ERROR')
$remoteTmp = "/tmp/kusj-env-" + [guid]::NewGuid().ToString('N')

# Local copy with LF line endings so systemd reads it cleanly; removed in finally.
$localTmp = [IO.Path]::GetTempFileName()
try {
    $text = ([IO.File]::ReadAllText($EnvFile)) -replace "`r", ''
    [IO.File]::WriteAllText($localTmp, $text, (New-Object Text.UTF8Encoding $false))
    Invoke-Native 'scp' ($sshOpts + @($localTmp, "${User}@${dns}:$remoteTmp")) | Out-Null
} finally { Remove-Item $localTmp -ErrorAction SilentlyContinue }

$unitFlag = if ($InstallUnit) { '1' } else { '0' }
if ($InstallUnit) {
    if (-not (Test-Path $UnitPath)) { throw "Unit file not found: $UnitPath" }
    Invoke-Native 'scp' ($sshOpts + @($UnitPath, "${User}@${dns}:/tmp/kusj-backend.service")) | Out-Null
}

$remote = @"
set -euo pipefail
getent group kusj >/dev/null || sudo groupadd --system kusj
id kusj >/dev/null 2>&1 || sudo useradd --system --gid kusj --shell /sbin/nologin --home-dir /opt/kusj --no-create-home kusj
sudo install -d -m 750 -o root -g kusj /etc/kusj
sudo install -m 640 -o root -g kusj $remoteTmp /etc/kusj/backend.env
rm -f $remoteTmp
if [ '$unitFlag' = '1' ]; then
  sudo install -m 644 -o root -g root /tmp/kusj-backend.service /etc/systemd/system/kusj-backend.service
  rm -f /tmp/kusj-backend.service
  sudo systemctl daemon-reload
fi
sudo stat -c '%U:%G %a %n' /etc/kusj /etc/kusj/backend.env
"@
$remote = $remote -replace "`r`n", "`n"
# Send the remote script as a file (piping through PowerShell appends a CR to the last line).
$scriptTmp = [IO.Path]::GetTempFileName()
try {
    [IO.File]::WriteAllText($scriptTmp, $remote, (New-Object Text.UTF8Encoding $false))
    Invoke-Native 'scp' ($sshOpts + @($scriptTmp, "${User}@${dns}:/tmp/kusj-push.sh")) | Out-Null
} finally { Remove-Item $scriptTmp -ErrorAction SilentlyContinue }
$old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
try { $res = & ssh @sshOpts "${User}@${dns}" 'bash /tmp/kusj-push.sh; rc=$?; rm -f /tmp/kusj-push.sh; exit $rc' 2>&1 } finally { $ErrorActionPreference = $old }
if ($LASTEXITCODE -ne 0) {
    # Do not leave the uploaded copy behind on failure.
    try { & ssh @sshOpts "${User}@${dns}" "rm -f $remoteTmp /tmp/kusj-backend.service /tmp/kusj-push.sh" 2>&1 | Out-Null } catch { }
    throw ("remote step failed: " + (($res | ForEach-Object { $_.ToString() }) -join ' '))
}
($res | ForEach-Object { $_.ToString() }) | ForEach-Object { Write-Host $_ }
Write-Host 'Done. Values were not printed.'
