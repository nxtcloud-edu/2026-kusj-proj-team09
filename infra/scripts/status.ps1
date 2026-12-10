<#
.SYNOPSIS
  Shows the current state of the deployment in one screen (issue #97). Read-only. No secret values are printed.
.DESCRIPTION
  - EC2: state, public IP and DNS, auto-shutdown timer, Nginx and kusj-backend service state (over SSH)
  - API Gateway: integration URI vs the current EC2 DNS (mismatch -> run update-api-integration.ps1), /health
  - Amplify: last deployment job and the site URL, rewrite rules
  - Lambda: CodeSha256, memory, timeout, environment variable KEY NAMES only
.PARAMETER NoSsh
  Skip the SSH checks (EC2 timer and service state).
.EXAMPLE
  powershell -NoProfile -File infra/scripts/status.ps1
#>
param(
    [string]$InstanceId = '',
    [string]$InstanceName = 'kusj-dl-18-api',
    [string]$ApiName = 'kusj-dl-18-api',
    [string]$AmplifyAppId = 'dnll8yggcu2wb',
    [string]$AmplifyBranch = 'main',
    [string]$FunctionName = 'kusj-dl-18-detect-worker',
    [string]$KeyPath = (Join-Path $env:USERPROFILE '.ssh\kusj-dl-18-key.pem'),
    [string]$SshUser = 'ec2-user',
    [string]$Region = 'us-east-1',
    [switch]$NoSsh
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
trap { Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red; exit 1 }
. (Join-Path $PSScriptRoot 'common.ps1')

function Section([string]$t) { Write-Host ''; Write-Host "== $t" }
function Try-Do([string]$label, [scriptblock]$block) {
    try { & $block } catch { Write-Host ("{0}: unavailable ({1})" -f $label, (($_.Exception.Message -split "`n")[0])) }
}

# ---- EC2
$inst = $null
Section "EC2 ($InstanceName)"
Try-Do 'EC2' {
    $script:inst = Get-ApiInstance $InstanceId $InstanceName
    Write-Host ("instance:   {0}" -f $script:inst.Id)
    Write-Host ("state:      {0}" -f $script:inst.State)
    Write-Host ("public IP:  {0}" -f $script:inst.Ip)
    Write-Host ("public DNS: {0}" -f $script:inst.Dns)
    if ($script:inst.State -ne 'running') { Write-Host 'The instance is not running. After starting it, run infra/scripts/update-api-integration.ps1 (the IP changes).' }
}
if ($inst -and $inst.State -eq 'running' -and -not $NoSsh) {
    Try-Do 'SSH' {
        if (-not (Test-Path -LiteralPath $KeyPath)) { throw "SSH key not found: $KeyPath" }
        $remote = @'
echo "auto-shutdown timer: $(systemctl is-active auto-shutdown.timer 2>&1) (enabled: $(systemctl is-enabled auto-shutdown.timer 2>&1))"
echo "nginx:               $(systemctl is-active nginx 2>&1)"
echo "kusj-backend:        $(systemctl is-active kusj-backend 2>&1) (enabled: $(systemctl is-enabled kusj-backend 2>&1))"
echo "swap:                $(swapon --show | wc -l) lines (0 = off)"
echo "env file:            $(sudo test -f /etc/kusj/backend.env && echo present || echo MISSING)"
echo "backend code:        $(sudo test -d /opt/kusj/backend && echo deployed || echo not-deployed)"
'@
        $out = Invoke-RemoteBash $script:inst.Dns $remote
        if ($script:LastRemoteExit -ne 0) { throw "ssh failed: $out" }
        $out -split "`n" | ForEach-Object { Write-Host $_ }
    }
}

# ---- API Gateway
Section "API Gateway ($ApiName)"
Try-Do 'API Gateway' {
    $api = Get-ApiEndpoint $ApiName
    if (-not $api) { Write-Host 'not created (run infra/scripts/setup-api-gateway.ps1)'; return }
    Write-Host ("endpoint:   {0}" -f $api.Endpoint)
    $intUri = Invoke-Aws @('apigatewayv2', 'get-integrations', '--api-id', $api.ApiId, '--query', 'Items[0].IntegrationUri', '--output', 'text')
    Write-Host ("integration: {0}" -f $intUri)
    if ($script:inst -and $script:inst.Dns) {
        if ($intUri -like "*$($script:inst.Dns)*") { Write-Host 'integration matches the current EC2 DNS: OK' }
        else { Write-Host 'integration does NOT match the current EC2 DNS -> run: powershell -NoProfile -File infra/scripts/update-api-integration.ps1' }
    }
    $code = Get-HttpCode "$($api.Endpoint)/health" 20
    $body = (& curl.exe -s --max-time 20 "$($api.Endpoint)/health") -join ''
    if ($body.Length -gt 200) { $body = $body.Substring(0, 200) }
    Write-Host ("GET /health: HTTP {0} {1}" -f $code, $body)
}

# ---- Amplify
Section "Amplify ($AmplifyAppId / $AmplifyBranch)"
Try-Do 'Amplify' {
    $domain = Invoke-Aws @('amplify', 'get-app', '--app-id', $AmplifyAppId, '--query', 'app.defaultDomain', '--output', 'text')
    Write-Host ("url:        https://{0}.{1}" -f $AmplifyBranch, $domain)
    $job = Invoke-Aws @('amplify', 'list-jobs', '--app-id', $AmplifyAppId, '--branch-name', $AmplifyBranch, '--max-results', '1',
        '--query', 'jobSummaries[0].{id:jobId,status:status,start:startTime,end:endTime}', '--output', 'json') | ConvertFrom-Json
    if ($job) { Write-Host ("last job:   #{0} {1} (started {2}, ended {3})" -f $job.id, $job.status, $job.start, $job.end) } else { Write-Host 'last job:   none' }
    $rules = Invoke-Aws @('amplify', 'get-app', '--app-id', $AmplifyAppId, '--query', 'app.customRules[].[source,target,status]', '--output', 'text')
    if ($rules) { Write-Host "rewrite:    $(($rules -replace '\s+', ' '))" } else { Write-Host 'rewrite:    none (no /api proxy rule)' }
}

# ---- Lambda
Section "Lambda ($FunctionName)"
Try-Do 'Lambda' {
    $cfg = Invoke-Aws @('lambda', 'get-function-configuration', '--function-name', $FunctionName, '--query',
        '{sha:CodeSha256,size:CodeSize,mem:MemorySize,timeout:Timeout,runtime:Runtime,arch:Architectures[0],state:State,update:LastUpdateStatus,modified:LastModified,envKeys:keys(Environment.Variables)}', '--output', 'json') | ConvertFrom-Json
    Write-Host ("CodeSha256: {0}" -f $cfg.sha)
    Write-Host ("code size:  {0:N0} bytes" -f $cfg.size)
    Write-Host ("memory:     {0} MB   timeout: {1} s   {2} {3}" -f $cfg.mem, $cfg.timeout, $cfg.runtime, $cfg.arch)
    Write-Host ("state:      {0} / last update {1} ({2})" -f $cfg.state, $cfg.update, $cfg.modified)
    Write-Host ("env keys:   {0}" -f (($cfg.envKeys) -join ', '))
}
Write-Host ''
