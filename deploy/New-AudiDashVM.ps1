#Requires -RunAsAdministrator
#Requires -Modules Hyper-V
<#
Create a Gen2 VM from the clean AudiDash disk and a per-instance NoCloud seed.
Only a PUBLIC SSH key is accepted; no password or private key is baked into disk.
#>
[CmdletBinding()]
param(
 [Parameter(Mandatory)][string]$Vhdx,
 [Parameter(Mandatory)][string]$ExpectedSha256,
 [Parameter(Mandatory)][string]$SshPublicKeyFile,
 [Parameter(Mandatory)][string]$SwitchName,
 [string]$VMName='AudiDash',
 [string]$Destination="$env:PUBLIC\Documents\Hyper-V\AudiDash",
 [ValidateRange(1,16)][int]$CPU=2,
 [ValidateRange(2,32)][int]$MemoryGB=2
)
$ErrorActionPreference='Stop'
if($VMName -notmatch '^[A-Za-z0-9][A-Za-z0-9-]{0,50}$'){throw 'VM name must contain only ASCII letters, digits and hyphens.'}
if(Get-VM -Name $VMName -ErrorAction SilentlyContinue){throw 'VM already exists; choose a different name.'}
$null=Get-VMSwitch -Name $SwitchName
$source=(Resolve-Path -LiteralPath $Vhdx).Path
if($ExpectedSha256 -notmatch '^[0-9a-fA-F]{64}$' -or (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash -ne $ExpectedSha256){throw 'VHDX checksum mismatch.'}
$key=(Get-Content -LiteralPath $SshPublicKeyFile -Raw).Trim()
if($key -notmatch '^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256) [A-Za-z0-9+/=]+( [^\r\n]*)?$'){throw 'Supply a valid OpenSSH public key (.pub), never a private key.'}
$key=($key -split ' ')[0..1] -join ' '
if(!(Test-Path -LiteralPath $Destination)){New-Item -ItemType Directory -Path $Destination | Out-Null}
$folder=Join-Path $Destination $VMName
if(Test-Path -LiteralPath $folder){throw "Destination already exists: $folder"}
New-Item -ItemType Directory -Path $folder | Out-Null
$disk=Join-Path $folder 'AudiDash.vhdx';$seed=Join-Path $folder 'cidata.vhdx'
Copy-Item -LiteralPath $source -Destination $disk
if((Get-FileHash -LiteralPath $disk -Algorithm SHA256).Hash -ne $ExpectedSha256){throw 'Copied disk checksum mismatch.'}
New-VHD -Path $seed -Dynamic -SizeBytes 64MB | Out-Null
try {
 $mounted=Mount-VHD -Path $seed -Passthru | Get-Disk
 Initialize-Disk -Number $mounted.Number -PartitionStyle MBR | Out-Null
 $part=New-Partition -DiskNumber $mounted.Number -UseMaximumSize -AssignDriveLetter
 $volume=Format-Volume -Partition $part -FileSystem FAT -NewFileSystemLabel CIDATA -Confirm:$false
 $drive="$($volume.DriveLetter):\"
 $utf8=New-Object System.Text.UTF8Encoding($false)
 $meta="instance-id: audidash-$([guid]::NewGuid())`nlocal-hostname: $($VMName.ToLower())`n"
 $user=@"
#cloud-config
users:
  - name: garageadmin
    groups: [sudo]
    sudo: ALL=(ALL) NOPASSWD:ALL
    shell: /bin/bash
    lock_passwd: true
    ssh_authorized_keys:
      - $key
ssh_pwauth: false
disable_root: true
"@
 [IO.File]::WriteAllText((Join-Path $drive 'meta-data'),$meta,$utf8)
 [IO.File]::WriteAllText((Join-Path $drive 'user-data'),($user -replace "`r`n","`n"),$utf8)
} finally {
 Dismount-VHD -Path $seed -ErrorAction SilentlyContinue
}
New-VM -Name $VMName -Generation 2 -MemoryStartupBytes ($MemoryGB * 1GB) -VHDPath $disk -Path $folder -SwitchName $SwitchName | Out-Null
Set-VMProcessor -VMName $VMName -Count $CPU
Set-VMFirmware -VMName $VMName -EnableSecureBoot On -SecureBootTemplate MicrosoftUEFICertificateAuthority
Add-VMHardDiskDrive -VMName $VMName -Path $seed
Set-VMFirmware -VMName $VMName -FirstBootDevice (Get-VMHardDiskDrive -VMName $VMName | Where-Object Path -eq $disk)
Start-VM -Name $VMName | Out-Null
Write-Host "Started $VMName. Allow cloud-init to finish, then find its IPv4 address:"
Write-Host "  Get-VMNetworkAdapter -VMName '$VMName' | Select-Object -ExpandProperty IPAddresses"
Write-Host 'Connect using your private key, e.g.: ssh -L 8765:127.0.0.1:8765 garageadmin@VM_IP'
Write-Host 'Open http://127.0.0.1:8765 in your browser. Once provisioned, remove the CIDATA disk when stopped.'
