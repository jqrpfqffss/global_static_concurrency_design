# Test publication failures on a newly created, bounded file-backed volume only.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Archive,[Parameter(Mandatory)][string]$WorkRoot,
      [Parameter(Mandatory)][string]$Python,[Parameter(Mandatory)][string]$CacheDir)
$ErrorActionPreference = 'Stop'
$sourceRoot = Split-Path -Parent $PSScriptRoot
$file = (Resolve-Path -LiteralPath $Archive).Path
$sourceHash = (Get-FileHash -LiteralPath $file).Hash
$receipt = Get-Content -Raw -LiteralPath ($file + '.receipt.json') | ConvertFrom-Json
if ($receipt.sha256 -ine $sourceHash) { throw 'Select a published, verified ZIP and its matching receipt' }
$work = [IO.Path]::GetFullPath($WorkRoot)
if (Test-Path -LiteralPath $work) { throw 'Choose a fresh run directory' }
[IO.Directory]::CreateDirectory($work) | Out-Null
$image = Join-Path $work 'new-test-volume.vhd'
$capacity = [int][math]::Ceiling((Get-Item -LiteralPath $file).Length / 1MB) + 96
if ($capacity -gt 4096 -or $capacity -lt 193) { throw 'Image capacity outside the publication test range' }
$mounted = $false
$state = @{passed=$false; archive=$file; sha256=$sourceHash; owned_vhd=$image; capacity_mib=$capacity}
function Save-Result { $state | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $work 'result.json') -Encoding UTF8 }
try {
    $letters = @((Get-Volume | Where-Object DriveLetter).DriveLetter) + @((Get-PSDrive -PSProvider FileSystem).Name)
    # Windows DiskPart reads native ANSI command files, not UTF-16 scripts.
    $create = Join-Path $work 'create-image.txt'
    $cp = [int][Microsoft.Win32.Registry]::GetValue('HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Nls\CodePage','ACP',$null)
    $encoding = [Text.Encoding]::GetEncoding($cp,[Text.EncoderFallback]::ExceptionFallback,[Text.DecoderFallback]::ExceptionFallback)
    [IO.File]::WriteAllBytes($create,$encoding.GetBytes(('create vdisk file="{0}" maximum={1} type=expandable' -f $image,$capacity) + "`r`nexit`r`n"))
    & "$env:SystemRoot\System32\diskpart.exe" /s $create *> (Join-Path $work 'create-image.log')
    if ($LASTEXITCODE -or -not (Test-Path -LiteralPath $image -PathType Leaf)) { throw 'New virtual disk was not created' }
    $null = Mount-DiskImage -ImagePath $image -StorageType VHD -Access ReadWrite -NoDriveLetter -PassThru
    $mounted = $true
    $attachment = Get-DiskImage -ImagePath $image
    $disks = @($attachment | Get-Disk)
    if (-not $attachment.Attached -or [IO.Path]::GetFullPath($attachment.ImagePath) -ne $image -or $disks.Count -ne 1) {
        throw 'No unique attachment to this new file'
    }
    $disk = $disks[0]
    if ($disk.IsBoot -or $disk.IsSystem -or $disk.PartitionStyle -ne 'RAW' -or $disk.Size -ne $capacity * 1MB -or
        $disk.BusType.ToString() -notin @('File Backed Virtual','FileBackedVirtual')) { throw 'New file-backed disk identity mismatch' }
    $init = Initialize-Disk -InputObject $disk -PartitionStyle MBR -PassThru -Confirm:$false
    $part = New-Partition -InputObject $init -UseMaximumSize -AssignDriveLetter
    $check = Get-DiskImage -ImagePath $image | Get-Disk
    if ($check.IsBoot -or $check.IsSystem -or $check.Number -ne $disk.Number -or $init.UniqueId -ne $check.UniqueId -or
        $part.DiskNumber -ne $check.Number -or -not $part.DriveLetter -or $part.DriveLetter -in $letters -or
        @(Get-Partition -DiskNumber $check.Number).Count -ne 1) { throw 'Refuse to format a different partition' }
    $null = Format-Volume -Partition $part -FileSystem NTFS -NewFileSystemLabel 'ECRA-PUB-TEST' -Confirm:$false -Force
    $dest = Join-Path ($part.DriveLetter + ':\') 'existing output'
    [IO.Directory]::CreateDirectory($dest) | Out-Null
    $old = Join-Path $dest 'ECRA-Portable.zip'
    Copy-Item -LiteralPath $file -Destination $old
    [IO.File]::WriteAllText((Join-Path $dest 'keep.txt'),'preserve this unrelated file')
    $state.free_before = (Get-Volume -DriveLetter $part.DriveLetter).SizeRemaining
    if ($state.free_before -ge (Get-Item -LiteralPath $file).Length) { throw 'Volume is not constrained as intended' }
    try {
        $ErrorActionPreference = 'Continue'
        & $Python -B (Join-Path $PSScriptRoot 'publish_portable.py') --bundle $sourceRoot --archive $file --output $dest --zip-only --expected-sha256 $sourceHash *> (Join-Path $work 'disk-full.log')
        $state.enospc_exit = $LASTEXITCODE
    } finally { $ErrorActionPreference = 'Stop' }
    if ($state.enospc_exit -eq 0 -or (Get-Content -LiteralPath (Join-Path $work 'disk-full.log') -Raw) -notmatch '112|Errno 28|space|空间') { throw 'Expected real disk-full diagnostic' }
    $state.old_after_enospc = (Get-FileHash -LiteralPath $old).Hash
    if ($state.old_after_enospc -ne $sourceHash -or [IO.File]::ReadAllText((Join-Path $dest 'keep.txt')) -ne 'preserve this unrelated file' -or @(Get-ChildItem -LiteralPath $dest -Force).Count -ne 2) { throw 'Unexpected changes to destination after ENOSPC' }
    Dismount-DiskImage -ImagePath $image; $mounted = $false
    $null = Mount-DiskImage -ImagePath $image -StorageType VHD -Access ReadOnly -PassThru
    $mounted = $true
    $disk = Get-DiskImage -ImagePath $image | Get-Disk
    if (-not $disk.IsReadOnly -or $disk.IsBoot -or $disk.IsSystem -or $disk.UniqueId -ne $init.UniqueId) { throw 'Wrong read-only image' }
    $ro = @($disk | Get-Partition | Where-Object DriveLetter)
    if ($ro.Count -ne 1) { throw 'Expected a single mounted destination on the test image' }
    $dest = Join-Path ($ro[0].DriveLetter + ':\') 'existing output'
    try {
        $ErrorActionPreference = 'Continue'
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $sourceRoot 'build_portable.ps1') -OutputDir $dest -CacheDir $CacheDir -ZipOnly *> (Join-Path $work 'readonly.log')
        $state.readonly_exit = $LASTEXITCODE
    } finally { $ErrorActionPreference = 'Stop' }
    if ($state.readonly_exit -eq 0 -or (Get-Content -LiteralPath (Join-Path $work 'readonly.log') -Raw) -notmatch 'selected output directory') { throw 'Expected explicit failure for the chosen read-only destination' }
    if ((Get-FileHash -LiteralPath (Join-Path $dest 'ECRA-Portable.zip')).Hash -ne $sourceHash) { throw 'Original archive changed' }
    $state.passed = $true
} catch { $state.error = $_.ToString(); throw }
finally {
    if ($mounted) { Dismount-DiskImage -ImagePath $image; $state.detached=$true }
    Save-Result
}
