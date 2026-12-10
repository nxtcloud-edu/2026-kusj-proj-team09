<#
.SYNOPSIS
  Adds or removes the Amplify 200 rewrite that forwards /api/<*> to the API Gateway (issue #97).
.DESCRIPTION
  With the rule, the browser calls the same origin (https://main.<app>.amplifyapp.com/api/...) and Amplify proxies the
  request to API Gateway, so the frontend can keep API_BASE_URL = "/api/v1" and no CORS is involved.
  Tested: GET, 4MB POST, DELETE and responses up to 29 seconds pass; at 30 seconds API Gateway answers 503.
  The existing rules are kept; only the rule with source /api/<*> is added, replaced, or removed.
  Before changing anything the current rules are saved to %USERPROFILE%\.kusj\amplify-rules-backup.json
  (only when the backup file does not exist yet).
.PARAMETER Action
  Show   print the current custom rules (default)
  Apply  add or replace the /api/<*> rule
  Remove remove the /api/<*> rule (other rules stay)
  Restore put back the rules saved in the backup file
.EXAMPLE
  powershell -NoProfile -File infra/scripts/set-amplify-rewrite.ps1 -Action Apply
  powershell -NoProfile -File infra/scripts/set-amplify-rewrite.ps1 -Action Remove
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [ValidateSet('Show', 'Apply', 'Remove', 'Restore')][string]$Action = 'Show',
    [string]$AppId = 'dnll8yggcu2wb',
    [string]$ApiName = 'kusj-dl-18-api',
    [string]$Region = 'us-east-1',
    [string]$BackupFile = (Join-Path $env:USERPROFILE '.kusj\amplify-rules-backup.json')
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
trap { Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red; exit 1 }

function Invoke-Aws([string[]]$AwsArgs) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & aws @AwsArgs '--region' $Region 2>&1 } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw (($out | Out-String) -replace 'Encoded authorization failure message:[\s\S]*', '').Trim() }
    return ($out | Out-String).Trim()
}

function Get-Rules {
    $json = Invoke-Aws @('amplify', 'get-app', '--app-id', $AppId, '--query', 'app.customRules', '--output', 'json')
    $rules = $json | ConvertFrom-Json
    if ($null -eq $rules) { return @() }
    return @($rules)
}

function Set-Rules([object[]]$Rules) {
    $json = if ($Rules.Count -eq 0) { '[]' } else { ConvertTo-Json -InputObject @($Rules) -Compress }
    $f = [IO.Path]::GetTempFileName()
    try {
        [IO.File]::WriteAllText($f, $json, (New-Object Text.UTF8Encoding $false))
        Invoke-Aws @('amplify', 'update-app', '--app-id', $AppId, '--custom-rules', "file://$f", '--query', 'app.customRules', '--output', 'json') | Out-Null
    } finally { Remove-Item $f -ErrorAction SilentlyContinue }
}

function Save-Backup([object[]]$Rules) {
    if (Test-Path $BackupFile) { return }
    $dir = Split-Path $BackupFile
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
    $json = if ($Rules.Count -eq 0) { '[]' } else { ConvertTo-Json -InputObject @($Rules) -Compress }
    [IO.File]::WriteAllText($BackupFile, $json, (New-Object Text.UTF8Encoding $false))
    Write-Host "Saved the current rules to $BackupFile"
}

$current = @(Get-Rules)
$domain = Invoke-Aws @('amplify', 'get-app', '--app-id', $AppId, '--query', 'app.defaultDomain', '--output', 'text')
$source = '/api/<*>'

switch ($Action) {
    'Show' {
        if ($current.Count -eq 0) { Write-Host 'No custom rules.' }
        else { $current | ForEach-Object { Write-Host ("{0}  ->  {1}  [{2}]" -f $_.source, $_.target, $_.status) } }
    }
    'Apply' {
        $apiId = Invoke-Aws @('apigatewayv2', 'get-apis', '--query', "Items[?Name=='$ApiName'].ApiId | [0]", '--output', 'text')
        if (-not $apiId -or $apiId -eq 'None') { throw "API $ApiName not found. Run infra/scripts/setup-api-gateway.ps1 first." }
        $endpoint = Invoke-Aws @('apigatewayv2', 'get-api', '--api-id', $apiId, '--query', 'ApiEndpoint', '--output', 'text')
        $rule = [ordered]@{ source = $source; target = "$endpoint/api/<*>"; status = '200' }
        if ($PSCmdlet.ShouldProcess($AppId, "add rewrite $source -> $($rule.target)")) {
            Save-Backup $current
            $others = @($current | Where-Object { $_.source -ne $source })
            Set-Rules (@($others) + @([pscustomobject]$rule))
            Write-Host "Rewrite active: https://main.$domain/api/... -> $($rule.target)"
        }
    }
    'Remove' {
        if ($PSCmdlet.ShouldProcess($AppId, "remove rewrite $source")) {
            Save-Backup $current
            Set-Rules @($current | Where-Object { $_.source -ne $source })
            Write-Host 'Rewrite removed.'
        }
    }
    'Restore' {
        if (-not (Test-Path $BackupFile)) { throw "No backup file: $BackupFile" }
        $saved = @((Get-Content -Raw -LiteralPath $BackupFile) | ConvertFrom-Json)
        if ($PSCmdlet.ShouldProcess($AppId, "restore $($saved.Count) saved rule(s)")) {
            Set-Rules @($saved | Where-Object { $_ })
            Write-Host 'Rules restored from the backup file.'
        }
    }
}
