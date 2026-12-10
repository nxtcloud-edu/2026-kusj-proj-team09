<#
.SYNOPSIS
  Configures the API EC2 over SSH (issue #11). Safe to run repeatedly.
.DESCRIPTION
  - disables swap (swapoff, comments out fstab entries, removes /swapfile)
  - installs Nginx and infra/ec2/nginx-api.conf as /etc/nginx/nginx.conf (previous file is kept as .orig once)
  - enables and reloads Nginx
  - disables the AMI's auto-shutdown timer unless -KeepAutoShutdown is given. The AMI stops an idle instance after
    30 minutes, which would take the API down and change its public IP.
  The SSH key is read from %USERPROFILE%\.ssh\kusj-dl-18-key.pem. Its content is never printed.
#>
param(
    [string]$InstanceId = '',
    [string]$Name = 'kusj-dl-18-api',
    [string]$KeyPath = (Join-Path $env:USERPROFILE '.ssh\kusj-dl-18-key.pem'),
    [string]$User = 'ec2-user',
    [string]$ConfPath = (Join-Path $PSScriptRoot '..\ec2\nginx-api.conf'),
    [string]$Region = 'us-east-1',
    [switch]$KeepAutoShutdown
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-Aws([string[]]$AwsArgs) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & aws @AwsArgs '--region' $Region 2>&1 } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw (($out | Out-String) -replace 'Encoded authorization failure message:[\s\S]*', '').Trim() }
    return ($out | Out-String).Trim()
}

if (-not (Test-Path $KeyPath)) { throw "SSH key not found: $KeyPath (copy it outside OneDrive and restrict permissions with icacls)" }
if (-not (Test-Path $ConfPath)) { throw "Nginx config not found: $ConfPath" }

if (-not $InstanceId) {
    $InstanceId = Invoke-Aws @('ec2', 'describe-instances', '--filters', "Name=tag:Name,Values=$Name", 'Name=instance-state-name,Values=running',
        '--query', 'Reservations[0].Instances[0].InstanceId', '--output', 'text')
}
if (-not $InstanceId -or $InstanceId -eq 'None') { throw "No running instance named $Name." }
$dns = Invoke-Aws @('ec2', 'describe-instances', '--instance-ids', $InstanceId, '--query', 'Reservations[0].Instances[0].PublicDnsName', '--output', 'text')
Write-Host "Target: $InstanceId ($dns)"

$sshOpts = @('-i', $KeyPath, '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=15', '-o', 'BatchMode=yes', '-o', 'LogLevel=ERROR')

function Invoke-Native([string]$Exe, [string[]]$ArgList, [string]$InputText = $null) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
        if ($null -ne $InputText) { $out = $InputText | & $Exe @ArgList 2>&1 } else { $out = & $Exe @ArgList 2>&1 }
    } finally { $ErrorActionPreference = $old }
    $code = $LASTEXITCODE
    # ssh prints host-key notices on stderr; only the exit code decides success.
    $text = ($out | ForEach-Object { $_.ToString() }) -join "`n"
    if ($code -ne 0) { throw "$Exe failed ($code): $text" }
    return $text
}

# 1. upload the Nginx config
Invoke-Native 'scp' ($sshOpts + @($ConfPath, "${User}@${dns}:/tmp/kusj-nginx-api.conf")) | Out-Null

# 2. remote script (LF line endings)
$keepFlag = if ($KeepAutoShutdown) { '1' } else { '0' }
$remote = @"
set -euo pipefail
# swap off
sudo swapoff -a
sudo sed -i -E '/\sswap\s/ s/^([^#])/#\1/' /etc/fstab
sudo rm -f /swapfile
# nginx
if ! command -v nginx >/dev/null 2>&1; then sudo dnf install -y nginx >/dev/null 2>&1; fi
if [ ! -f /etc/nginx/nginx.conf.orig ]; then sudo cp /etc/nginx/nginx.conf /etc/nginx/nginx.conf.orig; fi
sudo install -m 644 -o root -g root /tmp/kusj-nginx-api.conf /etc/nginx/nginx.conf
rm -f /tmp/kusj-nginx-api.conf
sudo nginx -t
sudo systemctl enable nginx >/dev/null 2>&1
sudo systemctl restart nginx
# auto-shutdown
if [ '$keepFlag' = '0' ]; then sudo systemctl disable --now auto-shutdown.timer >/dev/null 2>&1 || true; fi
echo "swap:"; swapon --show; echo "(end swap)"
echo "nginx: `$(systemctl is-active nginx)  enabled: `$(systemctl is-enabled nginx)"
echo "auto-shutdown.timer: `$(systemctl is-active auto-shutdown.timer || true)"
"@
$remote = $remote -replace "`r`n", "`n"
$res = Invoke-Native 'ssh' ($sshOpts + @("${User}@${dns}", 'bash -s')) $remote
$res -split "`n" | Where-Object { $_ -notmatch '^Warning: Permanently added' } | ForEach-Object { Write-Host $_ }

# 3. check from here
$ip = Invoke-Aws @('ec2', 'describe-instances', '--instance-ids', $InstanceId, '--query', 'Reservations[0].Instances[0].PublicIpAddress', '--output', 'text')
$code = & curl.exe -s -o NUL -w '%{http_code}' --max-time 10 "http://$ip/health"
Write-Host "GET http://$ip/health -> $code"
