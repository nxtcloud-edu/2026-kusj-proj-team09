<#
.SYNOPSIS
  One entry point to deploy the frontend, the backend, the Lambda worker, or all of them (issue #97).
.DESCRIPTION
  frontend -> infra/scripts/deploy-frontend.ps1  (folder zip to Amplify)
  backend  -> infra/scripts/deploy-backend.ps1   (ec2-backend/ to the EC2, restart kusj-backend)
  lambda   -> infra/scripts/deploy-lambda.ps1    (zip to kusj-dl-18-detect-worker)
  all      -> lambda, then backend, then frontend. The run stops at the first failing step.
  Each step prints one line saying what it will do. -WhatIf prints the plan and changes nothing.
.PARAMETER Target
  frontend | backend | lambda | all
.PARAMETER ZipPath
  Lambda zip. Default: lambda-worker/build/lambda-worker.zip (made by scripts/build_lambda_zip.ps1).
.PARAMETER BuildLambda
  Run scripts/build_lambda_zip.ps1 first (needs the repo .venv and the model files).
.PARAMETER SourceDir
  Backend source folder. Default: ec2-backend/
.PARAMETER FrontendFolder
  Frontend folder. Default: frontend/
.PARAMETER ApiBaseUrl
  Written to config.js of the deployed frontend copy (see docs/13-deploy-guide.md section 3).
.EXAMPLE
  powershell -NoProfile -File infra/scripts/deploy.ps1 -Target frontend
  powershell -NoProfile -File infra/scripts/deploy.ps1 -Target lambda -BuildLambda
  powershell -NoProfile -File infra/scripts/deploy.ps1 -Target all -WhatIf
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [Parameter(Mandatory = $true)][ValidateSet('frontend', 'backend', 'lambda', 'all')][string]$Target,
    [string]$ZipPath = '',
    [switch]$BuildLambda,
    [string]$SourceDir = '',
    [string]$FrontendFolder = '',
    [string]$ApiBaseUrl = '',
    [string]$FunctionName = 'kusj-dl-18-detect-worker'
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
trap { Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red; exit 1 }

$Scripts = $PSScriptRoot
$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $FrontendFolder) { $FrontendFolder = Join-Path $RepoRoot 'frontend' }
if (-not $SourceDir) { $SourceDir = Join-Path $RepoRoot 'ec2-backend' }
$DefaultZip = Join-Path $RepoRoot 'lambda-worker\build\lambda-worker.zip'
$dry = [bool]$WhatIfPreference

function Run-Step([string]$Title, [string]$Script, [string[]]$ScriptArgs) {
    Write-Host ''
    Write-Host ">> $Title"
    $full = @('-NoProfile', '-File', $Script) + $ScriptArgs
    Write-Host ("   powershell " + (($full | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' '))
    if ($dry) { return }
    & powershell @full
    if ($LASTEXITCODE -ne 0) { throw "Step failed: $Title (exit code $LASTEXITCODE). Nothing after this step was run." }
}

$steps = @()
switch ($Target) { 'all' { $steps = @('lambda', 'backend', 'frontend') } default { $steps = @($Target) } }
Write-Host ("Plan: " + ($steps -join ' -> ') + $(if ($dry) { '  (WhatIf: nothing will be changed)' } else { '' }))

# Check inputs for all steps before starting, so a typo does not stop us half way.
foreach ($s in $steps) {
    switch ($s) {
        'frontend' {
            if (-not (Test-Path -LiteralPath $FrontendFolder -PathType Container)) { throw "Frontend folder not found: $FrontendFolder (use -FrontendFolder)." }
        }
        'backend' {
            if (-not (Test-Path -LiteralPath $SourceDir -PathType Container)) { throw "Backend folder not found: $SourceDir (use -SourceDir)." }
        }
        'lambda' {
            if (-not $ZipPath) { $ZipPath = $DefaultZip }
            if (-not $BuildLambda -and -not (Test-Path -LiteralPath $ZipPath) -and -not $dry) {
                throw "Lambda zip not found: $ZipPath. Build it with -BuildLambda (or scripts/build_lambda_zip.ps1), or pass -ZipPath."
            }
        }
    }
}

foreach ($s in $steps) {
    switch ($s) {
        'lambda' {
            if ($BuildLambda) {
                Run-Step 'Build the Lambda zip package (several minutes)' (Join-Path $RepoRoot 'scripts\build_lambda_zip.ps1') @()
            }
            Run-Step "Upload $ZipPath to Lambda $FunctionName" (Join-Path $Scripts 'deploy-lambda.ps1') @('-ZipPath', $ZipPath, '-FunctionName', $FunctionName)
        }
        'backend' {
            $a = @('-SourceDir', $SourceDir)
            if ($dry) { $a += '-WhatIf' }
            Write-Host ''
            Write-Host ">> Upload $SourceDir to the EC2 and restart kusj-backend"
            if ($dry) { & powershell -NoProfile -File (Join-Path $Scripts 'deploy-backend.ps1') @a; if ($LASTEXITCODE -ne 0) { throw 'deploy-backend.ps1 -WhatIf failed.' } }
            else { Run-Step 'Deploy the backend' (Join-Path $Scripts 'deploy-backend.ps1') $a }
        }
        'frontend' {
            $a = @('-Folder', $FrontendFolder)
            if ($ApiBaseUrl) { $a += @('-ApiBaseUrl', $ApiBaseUrl) }
            Run-Step "Deploy $FrontendFolder to Amplify" (Join-Path $Scripts 'deploy-frontend.ps1') $a
        }
    }
}
Write-Host ''
if ($dry) { Write-Host 'WhatIf finished. Nothing was changed.' } else { Write-Host 'All requested steps finished. Check the result with: powershell -NoProfile -File infra/scripts/status.ps1' }
