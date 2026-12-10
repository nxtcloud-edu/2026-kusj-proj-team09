<#
.SYNOPSIS
  Re-points the API Gateway integration at the EC2's current public DNS (issue #61).
.DESCRIPTION
  The EC2 public IP changes whenever the instance is stopped and started (Elastic IP is not allowed).
  This looks up the instance's current public DNS by instance ID (or Name tag) and updates the integration URI.
  Safe to run repeatedly. Only changes the integration of the API named kusj-dl-18-api.
#>
param(
    [string]$ApiName = 'kusj-dl-18-api',
    [string]$InstanceId = '',
    [string]$InstanceName = 'kusj-dl-18-api',
    [string]$Region = 'us-east-1',
    [int]$MaxRetry = 12,
    [int]$RetrySeconds = 10
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($ApiName -notlike 'kusj-dl-18*') { throw 'ApiName must start with kusj-dl-18.' }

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
            if ($_.Exception.Message -match 'AccessDenied|explicit deny|not authorized|Forbidden' -and $i -lt $MaxRetry) {
                Write-Host "  waiting for tags ($i/$MaxRetry)..."; Start-Sleep -Seconds $RetrySeconds
            } else { throw }
        }
    }
}

if (-not $InstanceId) {
    $InstanceId = Invoke-Aws @('ec2', 'describe-instances', '--filters', "Name=tag:Name,Values=$InstanceName", 'Name=instance-state-name,Values=running,pending',
        '--query', 'Reservations[0].Instances[0].InstanceId', '--output', 'text')
}
if (-not $InstanceId -or $InstanceId -eq 'None') { throw "No running instance named $InstanceName." }

# A just-started instance may not have its public DNS yet.
$dns = ''
for ($i = 1; $i -le 12 -and (-not $dns -or $dns -eq 'None'); $i++) {
    $dns = Invoke-Aws @('ec2', 'describe-instances', '--instance-ids', $InstanceId, '--query', 'Reservations[0].Instances[0].PublicDnsName', '--output', 'text')
    if (-not $dns -or $dns -eq 'None') { Start-Sleep -Seconds 5 }
}
if (-not $dns -or $dns -eq 'None') { throw "Instance $InstanceId has no public DNS name (is it running?)." }

$apiId = Invoke-Aws @('apigatewayv2', 'get-apis', '--query', "Items[?Name=='$ApiName'].ApiId | [0]", '--output', 'text')
if (-not $apiId -or $apiId -eq 'None') { throw "API $ApiName not found. Run setup-api-gateway.ps1 first." }
$intId = Invoke-Aws @('apigatewayv2', 'get-integrations', '--api-id', $apiId, '--query', 'Items[0].IntegrationId', '--output', 'text')
if (-not $intId -or $intId -eq 'None') { throw 'No integration found. Run setup-api-gateway.ps1 first.' }

$uri = "http://${dns}:80/{proxy}"
$current = Invoke-Aws @('apigatewayv2', 'get-integration', '--api-id', $apiId, '--integration-id', $intId, '--query', 'IntegrationUri', '--output', 'text')
if ($current -eq $uri) {
    Write-Host "Integration already points at $uri"
} else {
    Invoke-AwsRetry @('apigatewayv2', 'update-integration', '--api-id', $apiId, '--integration-id', $intId, '--integration-uri', $uri) | Out-Null
    Write-Host "Integration updated: $current -> $uri"
}
$endpoint = Invoke-Aws @('apigatewayv2', 'get-api', '--api-id', $apiId, '--query', 'ApiEndpoint', '--output', 'text')
Write-Host "Endpoint: $endpoint"
