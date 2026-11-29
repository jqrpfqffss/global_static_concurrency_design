[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('Portable','Rebuild')]
    [string]$Mode,
    [Parameter(Mandatory=$true)][string]$WorkRoot,
    [string]$PortableZip,
    [string]$SourceZip,
    [string]$AssetsZip,
    [string]$OutputDir,
    [string]$PortableSha256,
    [string]$SourceSha256,
    [string]$AssetsSha256
)

$ErrorActionPreference = 'Stop'
$runParent = [IO.Directory]::CreateDirectory([IO.Path]::GetFullPath($WorkRoot)).FullName
$runPath = Join-Path $runParent ('ECRA-verification-' + [Guid]::NewGuid().ToString('N').Substring(0,12))
[void][IO.Directory]::CreateDirectory($runPath)
$reportPath = Join-Path $runPath 'verification.json'
$system = Get-CimInstance -ClassName Win32_OperatingSystem
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
$receipt = [ordered]@{
    mode = $Mode
    started_utc = [DateTime]::UtcNow.ToString('o')
    machine = [Environment]::MachineName
    os = $system.Caption
    build = $system.BuildNumber
    os_architecture = $system.OSArchitecture
    elevated = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    work_root = $runPath
    result = 'RUNNING'
    inputs = @{}
    stages = @()
}
function Save-Receipt {
    $text = $receipt | ConvertTo-Json -Depth 7
    [IO.File]::WriteAllText($reportPath, $text, [Text.UTF8Encoding]::new($false))
}
function Check-Zip([string]$Path, [string]$Expected, [string]$Name) {
    if (-not $Path) { throw "Supply the $Name ZIP path for $Mode." }
    $file = Get-Item -LiteralPath $Path -ErrorAction Stop
    if ($file.PSIsContainer) { throw "A ZIP file is required for $Name at $($file.FullName)." }
    $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $file.FullName).Hash.ToLowerInvariant()
    if ($Expected -and $actual -ne $Expected) { throw "SHA-256 mismatch in $Name at $($file.FullName). Fetch the matching file and retry." }
    $receipt.inputs[$Name] = @{file=$file.FullName; bytes=$file.Length; sha256=$actual; supplied_hash_checked=[bool]$Expected}
    Save-Receipt
    return $file.FullName
}
function Expand-Fresh([string]$Archive, [string]$Target) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    if (Test-Path -LiteralPath $Target) { throw "Verification staging already exists at $Target." }
    [IO.Compression.ZipFile]::ExtractToDirectory($Archive, $Target)
}
function Run-Logged([string]$Name, [string]$Exe, [string[]]$Arguments) {
    $out = Join-Path $runPath ($Name + '.stdout.log')
    $err = Join-Path $runPath ($Name + '.stderr.log')
    $watch = [Diagnostics.Stopwatch]::StartNew()
    # Redirect streams to separate files. Windows PowerShell 5.1 can wrap native stderr as ErrorRecord.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Exe @Arguments 1> $out 2> $err
        $exitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    $receipt.stages += @([ordered]@{name=$Name; executable=$Exe; arguments=$Arguments; exit=$exitCode; seconds=[math]::Round($watch.Elapsed.TotalSeconds,2); stdout=$out; stderr=$err})
    Save-Receipt
    if ($exitCode -ne 0) { throw "$Name exited with $exitCode. Inspect $out and $err, correct the reported input, then retry." }
}
Save-Receipt
try {
    if ($Mode -eq 'Rebuild') {
        $source = Check-Zip $SourceZip $SourceSha256 'source'
        $assets = Check-Zip $AssetsZip $AssetsSha256 'assets'
        $sourceStaging = Join-Path $runPath 'source'
        $assetStaging = Join-Path $runPath 'offline-kit'
        Expand-Fresh $source $sourceStaging
        Expand-Fresh $assets $assetStaging
        $engine = Join-Path $sourceStaging 'ECRA-source'
        $cache = Join-Path $assetStaging 'assets'
        if (-not $OutputDir) { $OutputDir = Join-Path $runPath 'release' }
        $dest = [IO.Directory]::CreateDirectory([IO.Path]::GetFullPath($OutputDir)).FullName
        $before = @(Get-ChildItem -LiteralPath $dest -Filter '*.zip.receipt.json' -File | ForEach-Object FullName)
        $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        Run-Logged 'offline-check' $shell @('-NoProfile','-ExecutionPolicy','Bypass','-File',(Join-Path $engine 'prepare_portable_cache.ps1'),'-CacheDir',$cache,'-OfflineCheck')
        Run-Logged 'build' $shell @('-NoProfile','-ExecutionPolicy','Bypass','-File',(Join-Path $engine 'build_portable.ps1'),'-CacheDir',$cache,'-OutputDir',$dest,'-ZipOnly')
        $new = @(Get-ChildItem -LiteralPath $dest -Filter '*.zip.receipt.json' -File | Where-Object { $_.FullName -notin $before })
        if ($new.Count -ne 1) { throw "Expected one new release receipt in $dest. Inspect the build stdout for the published path." }
        $published = Get-Content -LiteralPath $new[0].FullName -Raw -Encoding UTF8 | ConvertFrom-Json
        $zip = $new[0].FullName.Substring(0,$new[0].FullName.Length-'.receipt.json'.Length)
        $verifiedZip = Check-Zip $zip $published.sha256 'rebuilt-portable'
    } else {
        $verifiedZip = Check-Zip $PortableZip $PortableSha256 'portable'
    }
    $installation = Join-Path $runPath 'install'
    Expand-Fresh $verifiedZip $installation
    $bundle = Join-Path $installation 'ECRA-Portable'
    $verify = Join-Path $runPath 'native-acceptance'
    $runtime = Join-Path $bundle 'runtime\python.exe'
    Run-Logged 'bundle-check' $runtime @('-B','-X','utf8',(Join-Path $bundle 'validate_portable.py'),'--bundle',$bundle,'--work',$verify)
    $nativeReceipt = Join-Path $verify 'acceptance.json'
    $native = Get-Content -LiteralPath $nativeReceipt -Raw -Encoding utf8 | ConvertFrom-Json
    if ($native.result -ne 'PASS') { throw "The native acceptance did not pass. See $nativeReceipt." }
    $receipt.native_receipt = $nativeReceipt
    $receipt.launcher = Join-Path $bundle 'ECRA.cmd'
    $receipt.version = [IO.File]::ReadAllText((Join-Path $bundle 'VERSION.txt')).Trim()
    $receipt.result = 'NATIVE_CHECKS_PASSED'
    $receipt.finished_utc = [DateTime]::UtcNow.ToString('o')
    Save-Receipt
    Write-Output $reportPath
    Write-Output $receipt.launcher
} catch {
    $receipt.result = 'FAILED'
    $receipt.error = $_.Exception.Message
    Save-Receipt
    throw
}
