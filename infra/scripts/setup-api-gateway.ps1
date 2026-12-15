<#
.SYNOPSIS
  Creates the HTTP API kusj-dl-18-api that terminates HTTPS in front of the EC2 Nginx (issue #61). Safe to run repeatedly.
.DESCRIPTION
  - HTTP API kusj-dl-18-api (us-east-1)
  - routes GET, POST, DELETE /{proxy+} (not ANY, see below) -> HTTP_PROXY integration http://<EC2 public DNS>:80/{proxy}, timeout 30000 ms (HTTP API maximum)
  - CORS: one allowed origin (the Amplify default URL, never *), methods GET POST DELETE OPTIONS, headers Content-Type X-Client-Id
  - stage $default with auto-deploy. Access logging is NOT enabled (no request data is logged).
  An existing API with the same name is reused and its CORS, integration, and route are re-applied.
  Run update-api-integration.ps1 after the EC2 public IP changes.
#>
param(
    [string]$ApiName = 'kusj-dl-18-api',
    [string]$InstanceName = 'kusj-dl-18-api',
    [string]$InstanceId = '',
    [string]$Origin = '',
    [string]$AmplifyAppId = 'dnll8yggcu2wb',
    [string]$AmplifyBranch = 'main',
    [string]$Region = 'us-east-1',
    [int]$TimeoutMs = 30000,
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

# Right after creation the tags are missing for about a minute and changes are denied by ControlOnlyOwnResources.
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

function Write-TempJson([string]$Json) {
    $f = [IO.Path]::GetTempFileName()
    [IO.File]::WriteAllText($f, $Json, (New-Object Text.UTF8Encoding $false))
    return $f
}

# Allowed origin: Amplify default URL
if (-not $Origin) {
    $domain = Invoke-Aws @('amplify', 'get-app', '--app-id', $AmplifyAppId, '--query', 'app.defaultDomain', '--output', 'text')
    $Origin = "https://$AmplifyBranch.$domain"
}
if ($Origin -notmatch '^https://[A-Za-z0-9.-]+$') { throw "Origin must be one https URL without wildcard: $Origin" }

# EC2 public DNS
if (-not $InstanceId) {
    $InstanceId = Invoke-Aws @('ec2', 'describe-instances', '--filters', "Name=tag:Name,Values=$InstanceName", 'Name=instance-state-name,Values=running',
        '--query', 'Reservations[0].Instances[0].InstanceId', '--output', 'text')
}
if (-not $InstanceId -or $InstanceId -eq 'None') { throw "No running instance named $InstanceName." }
$dns = Invoke-Aws @('ec2', 'describe-instances', '--instance-ids', $InstanceId, '--query', 'Reservations[0].Instances[0].PublicDnsName', '--output', 'text')
if (-not $dns -or $dns -eq 'None') { throw "Instance $InstanceId has no public DNS name." }
$uri = "http://${dns}:80/{proxy}"

$corsJson = @{
    AllowOrigins = @($Origin)
    AllowMethods = @('GET', 'POST', 'DELETE', 'OPTIONS')
    AllowHeaders = @('Content-Type', 'X-Client-Id')
    MaxAge       = 3600
} | ConvertTo-Json -Compress
$corsFile = Write-TempJson $corsJson

try {
    # 1. API
    $apiId = Invoke-Aws @('apigatewayv2', 'get-apis', '--query', "Items[?Name=='$ApiName'].ApiId | [0]", '--output', 'text')
    if ($apiId -and $apiId -ne 'None') {
        Write-Host "Reusing API: $apiId"
        Invoke-AwsRetry @('apigatewayv2', 'update-api', '--api-id', $apiId, '--cors-configuration', "file://$corsFile") | Out-Null
    } else {
        $apiId = Invoke-Aws @('apigatewayv2', 'create-api', '--name', $ApiName, '--protocol-type', 'HTTP', '--cors-configuration', "file://$corsFile",
            '--query', 'ApiId', '--output', 'text')
        Write-Host "Created API: $apiId"
    }

    # 2. integration (one per API; reuse and update)
    $intId = Invoke-AwsRetry @('apigatewayv2', 'get-integrations', '--api-id', $apiId, '--query', 'Items[0].IntegrationId', '--output', 'text')
    if ($intId -and $intId -ne 'None') {
        Invoke-AwsRetry @('apigatewayv2', 'update-integration', '--api-id', $apiId, '--integration-id', $intId, '--integration-uri', $uri,
            '--integration-method', 'ANY', '--timeout-in-millis', "$TimeoutMs") | Out-Null
        Write-Host "Updated integration: $intId"
    } else {
        $intId = Invoke-AwsRetry @('apigatewayv2', 'create-integration', '--api-id', $apiId, '--integration-type', 'HTTP_PROXY', '--integration-method', 'ANY',
            '--integration-uri', $uri, '--payload-format-version', '1.0', '--timeout-in-millis', "$TimeoutMs", '--query', 'IntegrationId', '--output', 'text')
        Write-Host "Created integration: $intId"
    }

    # 3. routes. GET/POST/DELETE /{proxy+} are separate routes instead of ANY /{proxy+}:
    #    with an ANY route, OPTIONS requests match it and are forwarded to the backend (502 while there is no backend),
    #    so API Gateway never answers the CORS preflight itself. Without an OPTIONS-matching route it does.
    $oldAny = Invoke-AwsRetry @('apigatewayv2', 'get-routes', '--api-id', $apiId, '--query', "Items[?RouteKey=='ANY /{proxy+}'].RouteId | [0]", '--output', 'text')
    if ($oldAny -and $oldAny -ne 'None') {
        Invoke-AwsRetry @('apigatewayv2', 'delete-route', '--api-id', $apiId, '--route-id', $oldAny) | Out-Null
        Write-Host 'Deleted ANY route (replaced by per-method routes)'
    }
    foreach ($method in 'GET', 'POST', 'DELETE') {
        $routeKey = "$method /{proxy+}"
        $routeId = Invoke-AwsRetry @('apigatewayv2', 'get-routes', '--api-id', $apiId, '--query', "Items[?RouteKey=='$routeKey'].RouteId | [0]", '--output', 'text')
        if ($routeId -and $routeId -ne 'None') {
            Invoke-AwsRetry @('apigatewayv2', 'update-route', '--api-id', $apiId, '--route-id', $routeId, '--target', "integrations/$intId") | Out-Null
            Write-Host "Updated route: $routeKey"
        } else {
            Invoke-AwsRetry @('apigatewayv2', 'create-route', '--api-id', $apiId, '--route-key', $routeKey, '--target', "integrations/$intId") | Out-Null
            Write-Host "Created route: $routeKey"
        }
    }
    # 4. stage $default with auto-deploy (no access log settings)
    $stage = Invoke-AwsRetry @('apigatewayv2', 'get-stages', '--api-id', $apiId, '--query', "Items[?StageName=='`$default'].StageName | [0]", '--output', 'text')
    if (-not $stage -or $stage -eq 'None') {
        Invoke-AwsRetry @('apigatewayv2', 'create-stage', '--api-id', $apiId, '--stage-name', '$default', '--auto-deploy') | Out-Null
        Write-Host 'Created stage $default'
    }
} finally { Remove-Item $corsFile -ErrorAction SilentlyContinue }

$endpoint = Invoke-Aws @('apigatewayv2', 'get-api', '--api-id', $apiId, '--query', 'ApiEndpoint', '--output', 'text')
Write-Host "`nApiId:    $apiId"
Write-Host "Endpoint: $endpoint"
Write-Host "Origin:   $Origin"
Write-Host "Target:   $uri"
