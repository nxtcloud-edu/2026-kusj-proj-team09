# Run with Windows PowerShell 5.1. The destination is always outside the repository.
param([Parameter(Mandatory)][string]$SourceEnv)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$fields = @{}
foreach ($line in [IO.File]::ReadAllLines((Resolve-Path -LiteralPath $SourceEnv).Path)) {
    if ($line -cmatch '^(DB_HOST|DB_USER|DB_PASSWORD|DB_NAME)=(.*)$') {
        $key = $Matches[1]
        $value = $Matches[2]
        if ($fields.ContainsKey($key) -or !$value -or $value.Trim() -cne $value -or
            $value.StartsWith('"') -or $value.StartsWith("'")) { throw "Invalid or duplicate $key (expected raw single-line value)." }
        $fields[$key] = $value
    }
}
if ($fields.Count -ne 4 -or $fields.DB_NAME -cne 'db_18' -or
    $fields.DB_HOST -notmatch '^[a-zA-Z0-9.-]+\.us-east-1\.rds\.amazonaws\.com$') { throw 'Unexpected database fields or endpoint.' }
$userPart = [Uri]::EscapeDataString($fields.DB_USER)
$passwordPart = [Uri]::EscapeDataString($fields.DB_PASSWORD)
$lines = @(
    "DATABASE_URL=mysql+pymysql://${userPart}:${passwordPart}@$($fields.DB_HOST):3306/db_18"
    'DB_SSL_CA=/etc/kusj/us-east-1-bundle.pem'
    'AWS_REGION=us-east-1'
    'S3_BUCKET=kusj-dl-18-results'
    'LAMBDA_FUNCTION_NAME=kusj-dl-18-detect-worker'
    'CORS_ALLOW_ORIGINS=https://main.dnll8yggcu2wb.amplifyapp.com'
)
$folder = Join-Path $env:USERPROFILE '.kusj'
[IO.Directory]::CreateDirectory($folder) | Out-Null
$path = Join-Path $folder 'backend.env'
$owner = [Security.Principal.WindowsIdentity]::GetCurrent().User
$acl = New-Object Security.AccessControl.FileSecurity
$acl.SetAccessRuleProtection($true, $false)
$acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($owner, 'FullControl', 'Allow'))
$bytes = [Text.Encoding]::UTF8.GetBytes(($lines -join "`n") + "`n")
# CreateNew and the supplied DACL protect the first byte and preserve existing files.
$stream = [IO.FileStream]::new($path, [IO.FileMode]::CreateNew, [Security.AccessControl.FileSystemRights]::Write,
    [IO.FileShare]::None, 4096, [IO.FileOptions]::None, $acl)
try { $stream.Write($bytes, 0, $bytes.Length); $stream.Flush($true) } finally { $stream.Dispose() }
Write-Host 'Private backend.env created.'
