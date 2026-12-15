# Shared helpers for the deploy scripts (issue #97). Dot-source it: . (Join-Path $PSScriptRoot 'common.ps1')
# The caller must define: $Region, $KeyPath, $SshUser. This file prints nothing and has no side effects when sourced.

function Invoke-Aws([string[]]$AwsArgs) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & aws @AwsArgs '--region' $Region 2>&1 } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw (($out | Out-String) -replace 'Encoded authorization failure message:[\s\S]*', '').Trim() }
    return ($out | Out-String).Trim()
}

# Finds the API instance by id or by Name tag. Returns an object with Id, State, Ip, Dns.
function Get-ApiInstance([string]$InstanceId, [string]$InstanceName) {
    if (-not $InstanceId) {
        $InstanceId = Invoke-Aws @('ec2', 'describe-instances', '--filters', "Name=tag:Name,Values=$InstanceName", 'Name=instance-state-name,Values=pending,running,stopping,stopped',
            '--query', 'Reservations[0].Instances[0].InstanceId', '--output', 'text')
    }
    if (-not $InstanceId -or $InstanceId -eq 'None') { throw "No instance named $InstanceName was found." }
    $q = 'Reservations[0].Instances[0].{Id:InstanceId,State:State.Name,Ip:PublicIpAddress,Dns:PublicDnsName}'
    return (Invoke-Aws @('ec2', 'describe-instances', '--instance-ids', $InstanceId, '--query', $q, '--output', 'json') | ConvertFrom-Json)
}

function Get-SshOptions {
    return @('-i', $KeyPath, '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=15', '-o', 'BatchMode=yes', '-o', 'LogLevel=ERROR')
}

function Test-SshKey {
    if (-not (Test-Path -LiteralPath $KeyPath)) {
        throw "SSH key not found: $KeyPath. See docs/13-deploy-guide.md section 1 (copy the key outside OneDrive and restrict it with icacls)."
    }
}

# Runs a native command and returns stdout+stderr as one string. Throws with the output on a non-zero exit code.
function Invoke-Native([string]$Exe, [string[]]$ArgList) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & $Exe @ArgList 2>&1 } finally { $ErrorActionPreference = $old }
    $code = $LASTEXITCODE
    $text = (($out | ForEach-Object { $_.ToString() }) -join "`n")
    if ($code -ne 0) { throw "$Exe failed ($code): $text" }
    return $text
}

function Copy-ToInstance([string]$Dns, [string]$LocalPath, [string]$RemotePath) {
    Invoke-Native 'scp' ((Get-SshOptions) + @($LocalPath, "${SshUser}@${Dns}:$RemotePath")) | Out-Null
}

# Runs a bash script (given as text) on the instance by uploading it as a file. Returns the output; sets $script:LastRemoteExit.
function Invoke-RemoteBash([string]$Dns, [string]$ScriptText, [string[]]$ScriptArgs = @()) {
    $tmp = [IO.Path]::GetTempFileName()
    $remote = '/tmp/kusj-remote-' + [guid]::NewGuid().ToString('N') + '.sh'
    try {
        [IO.File]::WriteAllText($tmp, ($ScriptText -replace "`r`n", "`n"), (New-Object Text.UTF8Encoding $false))
        Copy-ToInstance $Dns $tmp $remote
    } finally { Remove-Item $tmp -ErrorAction SilentlyContinue }
    $quoted = ($ScriptArgs | ForEach-Object { "'" + ($_ -replace "'", "'\''") + "'" }) -join ' '
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & ssh @(Get-SshOptions) "${SshUser}@${Dns}" "bash $remote $quoted; rc=`$?; rm -f $remote; exit `$rc" 2>&1 } finally { $ErrorActionPreference = $old }
    $script:LastRemoteExit = $LASTEXITCODE
    return (($out | ForEach-Object { $_.ToString() }) -join "`n")
}

function Get-ApiEndpoint([string]$ApiName) {
    $id = Invoke-Aws @('apigatewayv2', 'get-apis', '--query', "Items[?Name=='$ApiName'].ApiId | [0]", '--output', 'text')
    if (-not $id -or $id -eq 'None') { return $null }
    $ep = Invoke-Aws @('apigatewayv2', 'get-api', '--api-id', $id, '--query', 'ApiEndpoint', '--output', 'text')
    return [pscustomobject]@{ ApiId = $id; Endpoint = $ep }
}

function Get-HttpCode([string]$Url, [int]$MaxSeconds = 15) {
    $code = & curl.exe -s -o NUL -w '%{http_code}' --max-time $MaxSeconds $Url
    return "$code"
}
