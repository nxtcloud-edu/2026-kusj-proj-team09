<#
.SYNOPSIS
  기본 VPC에 EC2용, RDS용 보안 그룹을 만든다 (이슈 #3). 여러 번 실행해도 안전하다.
.DESCRIPTION
  - kusj-dl-18-ec2-sg : 80/tcp 전체 허용(API Gateway 퍼블릭 통합), 22/tcp 는 관리자 IP /32 만
  - kusj-dl-18-rds-sg : 5432/tcp 를 EC2 보안 그룹에서만 허용
  기존 kusj-dl-18-sg 는 읽지도 바꾸지도 않는다.
.PARAMETER AdminCidr
  22번 포트를 열 /32 CIDR. 생략하면 checkip.amazonaws.com 으로 현재 공인 IP를 구한다.
  구하지 못하면 22를 열지 않는다.
#>
param(
    [string]$AdminCidr = '',
    [string]$Region = 'us-east-1',
    [string]$VpcId = 'vpc-01c8f793582c38b1d',
    [string]$Owner = 'kusj-dl-18',
    [int]$MaxRetry = 12,
    [int]$RetrySeconds = 10
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# aws 호출. 인자는 배열로 받아 따옴표 결합 문제를 피한다. 실패하면 예외를 던진다.
function Invoke-Aws([string[]]$AwsArgs) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & aws @AwsArgs '--region' $Region 2>&1 } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw (($out | Out-String) -replace 'Encoded authorization failure message:[\s\S]*','').Trim() }
    return ($out | Out-String).Trim()
}

# 생성 직후 약 1분은 태그가 없어 수정이 ControlOnlyOwnResources 에 거부된다. 상한을 두고 재시도한다.
function Invoke-AwsRetry([string[]]$AwsArgs, [string]$IgnoreMatch = '') {
    for ($i = 1; $i -le $MaxRetry; $i++) {
        try { return Invoke-Aws $AwsArgs }
        catch {
            $m = $_.Exception.Message
            if ($IgnoreMatch -and $m -match $IgnoreMatch) { return '' }
            if ($m -match 'UnauthorizedOperation|AccessDenied|explicit deny' -and $i -lt $MaxRetry) {
                Write-Host "  권한 반영 대기 ($i/$MaxRetry)..."; Start-Sleep -Seconds $RetrySeconds
            } else { throw }
        }
    }
}

function Get-OrCreate-Sg([string]$Name, [string]$Desc) {
    $id = Invoke-Aws @('ec2', 'describe-security-groups', '--filters', "Name=vpc-id,Values=$VpcId", "Name=group-name,Values=$Name",
        '--query', 'SecurityGroups[0].GroupId', '--output', 'text')
    if ($id -and $id -ne 'None') { Write-Host "이미 있음: $Name ($id)"; return $id }
    # ec2:CreateTags 는 명시적으로 거부되므로 --tag-specifications 를 쓰지 않는다. username 태그는 계정이 자동으로 붙인다.
    $id = Invoke-Aws @('ec2', 'create-security-group', '--group-name', $Name, '--description', $Desc,
        '--vpc-id', $VpcId, '--query', 'GroupId', '--output', 'text')
    Write-Host "생성: $Name ($id)"
    return $id
}

# 기본 VPC 확인
$isDefault = Invoke-Aws @('ec2', 'describe-vpcs', '--vpc-ids', $VpcId, '--query', 'Vpcs[0].IsDefault', '--output', 'text')
if ($isDefault -ne 'True') { throw "$VpcId 는 기본 VPC가 아니다." }

$ec2Sg = Get-OrCreate-Sg "$Owner-ec2-sg" 'kusj-dl-18 EC2 (80 public, 22 admin only)'
$rdsSg = Get-OrCreate-Sg "$Owner-rds-sg" 'kusj-dl-18 RDS (5432 from EC2 SG only)'

# EC2: 80 전체 허용 (API Gateway 가 인터넷에서 호출하므로 소스 고정 불가)
Invoke-AwsRetry @('ec2', 'authorize-security-group-ingress', '--group-id', $ec2Sg, '--protocol', 'tcp', '--port', '80',
    '--cidr', '0.0.0.0/0') 'InvalidPermission.Duplicate' | Out-Null

# EC2: 22 는 관리자 IP /32 만
if (-not $AdminCidr) {
    try { $ip = (Invoke-RestMethod -Uri 'https://checkip.amazonaws.com' -TimeoutSec 10).Trim(); $AdminCidr = "$ip/32" } catch { $AdminCidr = '' }
}
if ($AdminCidr -match '^\d{1,3}(\.\d{1,3}){3}/32$') {
    Invoke-AwsRetry @('ec2', 'authorize-security-group-ingress', '--group-id', $ec2Sg, '--protocol', 'tcp', '--port', '22',
        '--cidr', $AdminCidr) 'InvalidPermission.Duplicate' | Out-Null
    Write-Host "22/tcp 허용: $AdminCidr"
} else {
    Write-Warning '공인 IP를 구하지 못했거나 /32 가 아니어서 22번 포트를 열지 않았다. -AdminCidr 로 지정하라.'
}

# RDS: 5432 는 EC2 보안 그룹에서만
Invoke-AwsRetry @('ec2', 'authorize-security-group-ingress', '--group-id', $rdsSg, '--protocol', 'tcp', '--port', '5432',
    '--source-group', $ec2Sg) 'InvalidPermission.Duplicate' | Out-Null

# 검증: RDS SG 와 22번 포트에 0.0.0.0/0 이 없어야 한다
$q = 'SecurityGroups[].IpPermissions[?FromPort==`22` || FromPort==`5432`].IpRanges[].CidrIp'
$open = Invoke-Aws @('ec2', 'describe-security-groups', '--group-ids', $ec2Sg, $rdsSg, '--query', $q, '--output', 'text')
if ($open -match '0\.0\.0\.0/0') { throw '22 또는 5432 에 0.0.0.0/0 규칙이 있다.' }

Write-Host "`n== 결과 =="
Invoke-Aws @('ec2', 'describe-security-groups', '--group-ids', $ec2Sg, $rdsSg, '--query',
    'SecurityGroups[].{Name:GroupName,Id:GroupId,Vpc:VpcId,In:IpPermissions[].{Port:FromPort,Cidr:IpRanges[].CidrIp,Src:UserIdGroupPairs[].GroupId}}',
    '--output', 'json')
