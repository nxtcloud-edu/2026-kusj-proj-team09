<#
.SYNOPSIS
  Creates the API EC2 instance kusj-dl-18-api (issue #11). Safe to run repeatedly: reuses an instance with the same name.
.DESCRIPTION
  t3.small, allowed AMI, key kusj-dl-18-key, instance profile SafeInstanceProfile-kusj-dl-18,
  security group kusj-dl-18-ec2-sg (#3), default VPC public subnet, public IP, IMDSv2 required.
  Never touches the existing kusj-dl-18-ec2 instance or other teams' resources.
  Root volume: the AMI snapshot is 30GB, which is the smallest size EC2 accepts for this AMI.
#>
param(
    [string]$Name = 'kusj-dl-18-api',
    [string]$Region = 'us-east-1',
    [string]$VpcId = 'vpc-01c8f793582c38b1d',
    [string]$ImageId = 'ami-011b8ec6f167df73e',
    [string]$InstanceType = 't3.small',
    [string]$KeyName = 'kusj-dl-18-key',
    [string]$ProfileName = 'SafeInstanceProfile-kusj-dl-18',
    [string]$SgName = 'kusj-dl-18-ec2-sg',
    [int]$VolumeGb = 30,
    [int]$MaxRetry = 12,
    [int]$RetrySeconds = 10
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($Name -notlike 'kusj-dl-18*') { throw 'Name must start with kusj-dl-18.' }

function Invoke-Aws([string[]]$AwsArgs) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & aws @AwsArgs '--region' $Region 2>&1 } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw (($out | Out-String) -replace 'Encoded authorization failure message:[\s\S]*', '').Trim() }
    return ($out | Out-String).Trim()
}

# Right after creation the username tag is missing for about a minute and calls are denied by ControlOnlyOwnResources.
function Invoke-AwsRetry([string[]]$AwsArgs) {
    for ($i = 1; $i -le $MaxRetry; $i++) {
        try { return Invoke-Aws $AwsArgs }
        catch {
            if ($_.Exception.Message -match 'AccessDenied|UnauthorizedOperation|explicit deny' -and $i -lt $MaxRetry) {
                Write-Host "  waiting for tags ($i/$MaxRetry)..."; Start-Sleep -Seconds $RetrySeconds
            } else { throw }
        }
    }
}

# Existing instance with the same Name (not terminated)?
$id = Invoke-Aws @('ec2', 'describe-instances', '--filters', "Name=tag:Name,Values=$Name", 'Name=instance-state-name,Values=pending,running,stopping,stopped',
    '--query', 'Reservations[0].Instances[0].InstanceId', '--output', 'text')
if ($id -and $id -ne 'None') {
    Write-Host "Reusing existing instance: $id"
} else {
    $sg = Invoke-Aws @('ec2', 'describe-security-groups', '--filters', "Name=vpc-id,Values=$VpcId", "Name=group-name,Values=$SgName", '--query', 'SecurityGroups[0].GroupId', '--output', 'text')
    if (-not $sg -or $sg -eq 'None') { throw "$SgName not found. Run setup-security-groups.ps1 first." }
    $subnet = Invoke-Aws @('ec2', 'describe-subnets', '--filters', "Name=vpc-id,Values=$VpcId", 'Name=default-for-az,Values=true', 'Name=availability-zone,Values=us-east-1a',
        '--query', 'Subnets[0].SubnetId', '--output', 'text')
    if (-not $subnet -or $subnet -eq 'None') { throw 'No default public subnet found in us-east-1a.' }

    $bdm = '[{"DeviceName":"/dev/xvda","Ebs":{"VolumeSize":' + $VolumeGb + ',"VolumeType":"gp3","DeleteOnTermination":true}}]'
    $bdmFile = [IO.Path]::GetTempFileName()
    [IO.File]::WriteAllText($bdmFile, $bdm, (New-Object Text.UTF8Encoding $false))
    try {
        $runArgs = @('ec2', 'run-instances', '--image-id', $ImageId, '--instance-type', $InstanceType, '--key-name', $KeyName,
            '--iam-instance-profile', "Name=$ProfileName",
            '--network-interfaces', "DeviceIndex=0,SubnetId=$subnet,AssociatePublicIpAddress=true,Groups=$sg",
            '--block-device-mappings', "file://$bdmFile",
            '--metadata-options', 'HttpTokens=required,HttpEndpoint=enabled,HttpPutResponseHopLimit=1',
            '--count', '1', '--query', 'Instances[0].InstanceId', '--output', 'text')
        $tagged = $runArgs + @('--tag-specifications', "ResourceType=instance,Tags=[{Key=Name,Value=$Name}]")
        try { $id = Invoke-Aws $tagged }
        catch {
            if ($_.Exception.Message -match 'CreateTags|explicit deny|UnauthorizedOperation') {
                Write-Host 'Tagging at creation is denied; creating without tags (the account adds username automatically).'
                $id = Invoke-Aws $runArgs
            } else { throw }
        }
    } finally { Remove-Item $bdmFile -ErrorAction SilentlyContinue }
    Write-Host "Created: $id"
    # Record the ID locally so the instance can be found even if the Name tag cannot be set.
    $dir = Join-Path $env:USERPROFILE '.kusj'
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
    Set-Content -Path (Join-Path $dir "$Name.instance-id") -Value $id -Encoding ASCII
}

Invoke-AwsRetry @('ec2', 'wait', 'instance-running', '--instance-ids', $id) | Out-Null
Invoke-AwsRetry @('ec2', 'wait', 'instance-status-ok', '--instance-ids', $id) | Out-Null

$q = 'Reservations[0].Instances[0].{Id:InstanceId,Type:InstanceType,State:State.Name,Dns:PublicDnsName,Ip:PublicIpAddress,Sg:SecurityGroups[].GroupName,Profile:IamInstanceProfile.Arn,Imds:MetadataOptions.HttpTokens,Vol:BlockDeviceMappings[0].Ebs.VolumeId}'
$info = Invoke-Aws @('ec2', 'describe-instances', '--instance-ids', $id, '--query', $q, '--output', 'json') | ConvertFrom-Json
$info.Profile = ($info.Profile -replace ':\d{12}:', ':<ACCOUNT_ID>:')
$info | ConvertTo-Json
