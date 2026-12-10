<#
.SYNOPSIS
  Checks the shared MySQL RDS endpoint without credentials (issue #5).
.DESCRIPTION
  1. DNS resolution
  2. TCP connect to 3306
  3. Reads the MySQL initial handshake packet (sent by the server before authentication):
     server version and whether the server advertises SSL support.
  No login is attempted. No credentials are read or sent.
  Read-only: nothing on the instance is changed.
#>
param(
    [string]$DbHost = 'nxt-kusj-dl-3tier.c89gcme2mmcs.us-east-1.rds.amazonaws.com',
    [int]$Port = 3306,
    [int]$TimeoutMs = 8000
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$failed = $false

# 1. DNS
try {
    $ips = [Net.Dns]::GetHostAddresses($DbHost) | ForEach-Object { $_.ToString() }
    Write-Host ("DNS   OK   {0} -> {1}" -f $DbHost, ($ips -join ','))
} catch {
    Write-Host ("DNS   FAIL {0}" -f $_.Exception.Message); exit 1
}

# 2. TCP
$client = New-Object Net.Sockets.TcpClient
try {
    $iar = $client.BeginConnect($DbHost, $Port, $null, $null)
    if (-not $iar.AsyncWaitHandle.WaitOne($TimeoutMs)) { Write-Host "TCP   FAIL timeout (${TimeoutMs}ms) to port $Port"; exit 1 }
    $client.EndConnect($iar)
    Write-Host "TCP   OK   port $Port reachable"

    # 3. Initial handshake packet: 3-byte length, 1-byte sequence, then payload.
    #    Payload: protocol(1)=10, server version (NUL-terminated), thread id(4), auth data part1(8), filler(1), capability flags lower(2).
    $stream = $client.GetStream()
    $stream.ReadTimeout = $TimeoutMs
    $buf = New-Object byte[] 512
    $n = $stream.Read($buf, 0, $buf.Length)
    if ($n -lt 10) { Write-Host 'HELLO FAIL short packet'; exit 1 }
    $proto = $buf[4]
    if ($proto -eq 0xFF) { Write-Host 'HELLO FAIL server returned an error packet (host may block this client)'; exit 1 }
    if ($proto -ne 10) { Write-Host "HELLO FAIL unexpected protocol byte $proto"; exit 1 }
    $end = [Array]::IndexOf($buf, [byte]0, 5)
    $version = [Text.Encoding]::ASCII.GetString($buf, 5, $end - 5)
    $capLow = [int]$buf[$end + 1 + 4 + 8 + 1] -bor ([int]$buf[$end + 1 + 4 + 8 + 2] -shl 8)
    $ssl = (($capLow -band 0x0800) -ne 0)
    Write-Host "HELLO OK   server version: $version"
    Write-Host ("SSL   {0}   server advertises SSL capability: {1}" -f $(if ($ssl) { 'OK  ' } else { 'FAIL' }), $ssl)
    if (-not $ssl) { $failed = $true }
} finally {
    $client.Close()
}

Write-Host 'Note: login, TLS handshake and per-user REQUIRE SSL checks need credentials and run from EC2 after the DB and user exist.'
if ($failed) { exit 1 }
