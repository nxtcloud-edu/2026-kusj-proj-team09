<#
.SYNOPSIS
  Deploys the FastAPI backend to the EC2 and (re)starts the kusj-backend service (issue #97, relates to #38).
.DESCRIPTION
  Flow: check SSH -> pack the source (tar, without .env / .venv / __pycache__ / tests / .git) -> upload ->
  keep the previous version in /opt/kusj/backend.prev -> replace /opt/kusj/backend -> create the venv and
  pip install -r requirements.txt (system Python 3.10+) -> install the systemd unit when missing or changed ->
  restart kusj-backend -> check 127.0.0.1:8000/health on the EC2 and the API Gateway /health.
  When /health is not healthy (for example /etc/kusj/backend.env is missing or the DB is unreachable) the deployment
  still counts as done; the script prints the state and the last 30 service log lines (secrets masked).
  When the backend answers on port 8000, Nginx /health is switched from the temporary stub to a proxy.
  Secrets and .env content are never printed.
.PARAMETER SourceDir
  Folder with main.py and requirements.txt. Default: ec2-backend/ in this repository.
.PARAMETER Rollback
  Swap back to the previous version (kept from the last deploy) and restart.
.PARAMETER Stop
  Stop and disable kusj-backend and return Nginx /health to the temporary stub.
.EXAMPLE
  powershell -NoProfile -File infra/scripts/deploy-backend.ps1
  powershell -NoProfile -File infra/scripts/deploy-backend.ps1 -SourceDir C:\work\my-backend
  powershell -NoProfile -File infra/scripts/deploy-backend.ps1 -Rollback
  powershell -NoProfile -File infra/scripts/deploy-backend.ps1 -WhatIf
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$SourceDir = '',
    [switch]$Rollback,
    [switch]$Stop,
    [string]$InstanceId = '',
    [string]$InstanceName = 'kusj-dl-18-api',
    [string]$ApiName = 'kusj-dl-18-api',
    [string]$KeyPath = (Join-Path $env:USERPROFILE '.ssh\kusj-dl-18-key.pem'),
    [string]$SshUser = 'ec2-user',
    [string]$Region = 'us-east-1'
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
trap { Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red; exit 1 }
. (Join-Path $PSScriptRoot 'common.ps1')

$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $SourceDir) { $SourceDir = Join-Path $RepoRoot 'ec2-backend' }
$UnitFile = Join-Path $PSScriptRoot '..\ec2\kusj-backend.service'
$NginxFile = Join-Path $PSScriptRoot '..\ec2\nginx-api.conf'
if ($Rollback -and $Stop) { throw 'Use either -Rollback or -Stop, not both.' }

$mode = if ($Stop) { 'stop' } elseif ($Rollback) { 'rollback' } else { 'deploy' }
Write-Host "Mode: $mode"
if ($mode -eq 'deploy') {
    if (-not (Test-Path -LiteralPath $SourceDir -PathType Container)) { throw "Source folder not found: $SourceDir" }
    $SourceDir = (Resolve-Path -LiteralPath $SourceDir).Path
    foreach ($need in 'main.py', 'requirements.txt') {
        if (-not (Test-Path (Join-Path $SourceDir $need))) { throw "$need not found in $SourceDir (the backend needs main.py and requirements.txt at its top level)." }
    }
    Write-Host "Source: $SourceDir"
}
Test-SshKey
if (-not (Test-Path $UnitFile)) { throw "Unit file not found: $UnitFile" }
if (-not (Test-Path $NginxFile)) { throw "Nginx config not found: $NginxFile" }

$inst = Get-ApiInstance $InstanceId $InstanceName
Write-Host "Instance: $($inst.Id) state=$($inst.State) dns=$($inst.Dns)"
if ($inst.State -ne 'running') { throw "The instance is $($inst.State). Start it first, then run infra/scripts/update-api-integration.ps1 (the public IP changes)." }

$plan = switch ($mode) {
    'deploy' { "pack $SourceDir, upload, keep the previous version, pip install, restart kusj-backend, check /health" }
    'rollback' { 'swap back to the previous version, restart kusj-backend, check /health' }
    'stop' { 'stop and disable kusj-backend, restore the Nginx /health stub' }
}
if (-not $PSCmdlet.ShouldProcess($inst.Id, $plan)) { return }

# SSH reachability
try { Invoke-Native 'ssh' ((Get-SshOptions) + @("${SshUser}@$($inst.Dns)", 'echo ssh-ok')) | Out-Null }
catch { throw "Cannot SSH to $($inst.Dns). Check the key permissions (icacls), your public IP in the security group (infra/scripts/setup-security-groups.ps1), and that the instance is running. Details: $($_.Exception.Message)" }

# Nginx configs: the stub (repo file) and a copy whose /health is proxied to the backend
$stubText = [IO.File]::ReadAllText((Resolve-Path $NginxFile).Path)
$proxyBlock = @'
location = /health {
            proxy_pass http://127.0.0.1:8000;
            proxy_http_version 1.1;
            proxy_set_header Host $host;
            proxy_connect_timeout 5s;
            proxy_read_timeout 35s;
        }
'@
$proxyText = [regex]::Replace($stubText, '(?s)location = /health \{.*?\n        \}', ($proxyBlock -replace '\$', '$$$$'))
if ($proxyText -eq $stubText) { throw 'Could not derive the proxy Nginx config from nginx-api.conf (the /health block changed).' }

$tmpDir = Join-Path ([IO.Path]::GetTempPath()) ('kusj-deploy-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmpDir | Out-Null
$stamp = [guid]::NewGuid().ToString('N')
$rTar = "/tmp/kusj-src-$stamp.tgz"; $rUnit = "/tmp/kusj-unit-$stamp"; $rProxy = "/tmp/kusj-nginx-proxy-$stamp"; $rStub = "/tmp/kusj-nginx-stub-$stamp"
try {
    $enc = New-Object Text.UTF8Encoding $false
    [IO.File]::WriteAllText((Join-Path $tmpDir 'proxy.conf'), ($proxyText -replace "`r`n", "`n"), $enc)
    [IO.File]::WriteAllText((Join-Path $tmpDir 'stub.conf'), ($stubText -replace "`r`n", "`n"), $enc)
    Copy-ToInstance $inst.Dns (Join-Path $tmpDir 'proxy.conf') $rProxy
    Copy-ToInstance $inst.Dns (Join-Path $tmpDir 'stub.conf') $rStub
    Copy-ToInstance $inst.Dns (Resolve-Path $UnitFile).Path $rUnit

    if ($mode -eq 'deploy') {
        $tgz = Join-Path $tmpDir 'src.tgz'
        $excludes = @('.env', '.env.*', '.venv', 'venv', '__pycache__', '*.pyc', 'tests', '.git', '.pytest_cache', 'node_modules')
        $tarArgs = @('-czf', $tgz, '-C', $SourceDir) + ($excludes | ForEach-Object { "--exclude=$_" }) + @('.')
        Invoke-Native 'tar' $tarArgs | Out-Null
        $listing = Invoke-Native 'tar' @('-tzf', $tgz)
        if ($listing -split "`n" | Where-Object { $_ -match '(^|/)\.env($|\.)' }) { throw 'The package contains an .env file. Aborting.' }
        Write-Host ("Package: {0:N0} bytes, {1} entries" -f (Get-Item $tgz).Length, (($listing -split "`n").Count))
        Copy-ToInstance $inst.Dns $tgz $rTar
    }

    $remoteScript = @'
set -uo pipefail
MODE="$1"; TAR="$2"; UNIT_SRC="$3"; NGX_PROXY="$4"; NGX_STUB="$5"
APP=/opt/kusj/backend; PREV=/opt/kusj/backend.prev; VENV=/opt/kusj/venv
mask() { sed -E 's#://[^@/ ]*@#://***@#g; s/((pass(word)?|pwd|secret|token|key)[A-Za-z_]*[=:] *)[^ ]+/\1***/Ig'; }
step() { echo "== $*"; }
cleanup() { rm -f "$TAR" "$UNIT_SRC" "$NGX_PROXY" "$NGX_STUB" /tmp/kusj-pip.log; }
trap cleanup EXIT
install_nginx() { sudo install -m 644 -o root -g root "$1" /etc/nginx/nginx.conf && sudo nginx -t >/dev/null 2>&1 && sudo systemctl reload nginx; }

if [ "$MODE" = stop ]; then
  step "stop backend"
  sudo systemctl disable --now kusj-backend 2>&1 | mask
  install_nginx "$NGX_STUB" && echo "nginx: /health stub restored" || echo "WARNING: could not restore the nginx stub"
  echo "kusj-backend: $(systemctl is-active kusj-backend 2>&1) enabled=$(systemctl is-enabled kusj-backend 2>&1)"
  exit 0
fi

step "python"
PY=""
for c in /usr/bin/python3.12 /usr/bin/python3.11 /usr/bin/python3.10; do if [ -x "$c" ]; then PY="$c"; break; fi; done
if [ -z "$PY" ]; then echo "ERROR: system Python 3.10+ not found ($(/usr/bin/python3 --version 2>&1))"; exit 10; fi
echo "python: $($PY --version 2>&1)"
getent group kusj >/dev/null || sudo groupadd --system kusj
id kusj >/dev/null 2>&1 || sudo useradd --system --gid kusj --shell /sbin/nologin --home-dir /opt/kusj --no-create-home kusj
sudo install -d -m 755 -o root -g kusj /opt/kusj

step "code"
if [ "$MODE" = rollback ]; then
  if [ ! -d "$PREV" ]; then echo "ERROR: no previous version in $PREV"; exit 11; fi
  sudo rm -rf /opt/kusj/backend.swap
  sudo mv "$APP" /opt/kusj/backend.swap && sudo mv "$PREV" "$APP" && sudo mv /opt/kusj/backend.swap "$PREV"
  echo "swapped: current <-> previous"
else
  sudo rm -rf "$PREV"
  if [ -d "$APP" ]; then sudo mv "$APP" "$PREV"; fi
  sudo install -d -m 755 -o root -g kusj "$APP"
  sudo tar -xzf "$TAR" -C "$APP"
  sudo chown -R root:kusj "$APP"; sudo chmod -R u=rwX,g=rX,o= "$APP"
  echo "files: $(sudo find "$APP" -type f | wc -l)"
fi
if ! sudo test -f "$APP/requirements.txt"; then echo "ERROR: $APP/requirements.txt missing"; exit 13; fi

step "venv and dependencies"
if [ ! -x "$VENV/bin/python" ]; then sudo "$PY" -m venv "$VENV" || { echo "ERROR: venv creation failed"; exit 12; }; fi
if ! sudo "$VENV/bin/pip" install --disable-pip-version-check -q -r "$APP/requirements.txt" >/tmp/kusj-pip.log 2>&1; then
  echo "ERROR: pip install failed (last lines):"; tail -n 20 /tmp/kusj-pip.log | mask; exit 14
fi
"$VENV/bin/python" -c "import fastapi, uvicorn; print('fastapi', fastapi.__version__, 'uvicorn', uvicorn.__version__)" || { echo "ERROR: fastapi/uvicorn not importable"; exit 15; }

step "service"
if ! sudo cmp -s "$UNIT_SRC" /etc/systemd/system/kusj-backend.service; then
  sudo install -m 644 -o root -g root "$UNIT_SRC" /etc/systemd/system/kusj-backend.service; echo "unit file installed/updated"
else echo "unit file unchanged"; fi
sudo systemctl daemon-reload
sudo systemctl enable kusj-backend >/dev/null 2>&1
sudo systemctl reset-failed kusj-backend >/dev/null 2>&1
if sudo test -f /etc/kusj/backend.env; then
  echo "env file: present"
  sudo systemctl restart kusj-backend 2>&1 | mask
else
  # Without the env file systemd cannot start the unit; starting would only loop. Leave it stopped.
  echo "WARNING: /etc/kusj/backend.env is missing. The service was NOT started."
  echo "         Run infra/scripts/push-backend-env.ps1, then run this script again."
  sudo systemctl stop kusj-backend >/dev/null 2>&1
fi

step "health (127.0.0.1:8000)"
CODE=000
for i in $(seq 1 15); do
  CODE=$(curl -s -o /tmp/kusj-health.txt -w '%{http_code}' --max-time 3 http://127.0.0.1:8000/health 2>/dev/null)
  if [ "$CODE" != "000" ]; then break; fi
  sleep 1
done
echo "service: $(systemctl is-active kusj-backend 2>&1)  restarts: $(systemctl show -p NRestarts --value kusj-backend 2>/dev/null)  health: HTTP $CODE"
if [ -s /tmp/kusj-health.txt ]; then echo "body: $(head -c 300 /tmp/kusj-health.txt | mask)"; fi
rm -f /tmp/kusj-health.txt
if [ "$CODE" != "200" ] || [ "$(systemctl is-active kusj-backend 2>&1)" != "active" ]; then
  echo "--- last 30 log lines (masked) ---"
  sudo journalctl -u kusj-backend -n 30 --no-pager 2>&1 | mask
fi

step "nginx /health"
if [ "$CODE" != "000" ]; then
  install_nginx "$NGX_PROXY" && echo "nginx: /health now proxies to the backend" || echo "WARNING: could not switch nginx to proxy"
else
  install_nginx "$NGX_STUB" && echo "nginx: backend not answering, /health stays on the stub" || true
fi
exit 0
'@
    $out = Invoke-RemoteBash $inst.Dns $remoteScript @($mode, $rTar, $rUnit, $rProxy, $rStub)
    $exitCode = $script:LastRemoteExit
    $out -split "`n" | ForEach-Object { Write-Host $_ }
    if ($exitCode -ne 0) { throw "Remote deploy step failed (exit $exitCode). See the output above." }
} catch {
    # best effort: do not leave uploaded files behind
    try { & ssh @(Get-SshOptions) "${SshUser}@$($inst.Dns)" "rm -f $rTar $rUnit $rProxy $rStub" 2>&1 | Out-Null } catch { }
    throw
} finally {
    Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
}

# API Gateway /health
$api = Get-ApiEndpoint $ApiName
if ($api) {
    $code = Get-HttpCode "$($api.Endpoint)/health" 20
    Write-Host "`nAPI Gateway: $($api.Endpoint)/health -> HTTP $code"
    if ($code -in @('503', '500', '502', '000')) {
        Write-Host 'Hint: if the instance was stopped and started, run infra/scripts/update-api-integration.ps1 (the public IP changes).'
    }
} else {
    Write-Host "`nAPI Gateway $ApiName not found (run infra/scripts/setup-api-gateway.ps1)."
}
Write-Host "`nDone ($mode). The deployment is complete even if /health above is not 200; fix the cause shown in the log lines and run again."
