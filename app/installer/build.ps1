# Builds "YSSVirus Assistant Setup.exe": one file that installs the app on any Windows 10/11 PC.
# Run from anywhere:  powershell -ExecutionPolicy RemoteSigned -File installer\build.ps1   (see installer\README.md)
#
# What goes in: the app as committed in git (never your config, .env, chats or models) and the official
# Python embeddable package from python.org (checked against its SHA-256 and the Python Software
# Foundation's signature), so the PCs it's installed on need nothing else.
#
# The exe is made with Inno Setup (ISCC.exe) when it's installed on this PC, else with Windows' own IExpress,
# which antivirus programs trust less (installer\README.md: Antivirus). -SignCert signs the scripts and the exe.
param(
  [string]$Out = [Environment]::GetFolderPath('Desktop'),
  [string]$Ref = 'HEAD',
  # For testing: a Setup that can only install under this folder, in test mode (no icons, no Apps &
  # features entry, nothing opened). Named "... Setup (test).exe".
  [string]$TestRoot = '',
  [string]$PythonVersion = '3.14.11',
  # SHA-256 of python-3.14.11-embed-amd64.zip as published by python.org (api/v2/downloads/release_file)
  [string]$PythonSha256 = '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964',
  # Auto: Inno Setup if ISCC.exe is found, else IExpress (with a warning). Inno / IExpress: that one or stop.
  [ValidateSet('Auto', 'Inno', 'IExpress')][string]$Packager = 'Auto',
  # Thumbprint of a code-signing certificate in Cert:\CurrentUser\My or Cert:\LocalMachine\My: signs the
  # scripts inside and the exe (SHA-256, timestamped). Empty: not signed.
  [string]$SignCert = '',
  [string]$TimestampUrl = 'http://timestamp.digicert.com',
  # Also copy Setup's own files (install.ps1, setup-gui.ps1, payload.zip) to this folder, to install without
  # the exe: powershell -ExecutionPolicy RemoteSigned -File <folder>\install.ps1 ...
  [string]$PkgOut = ''
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.IO.Compression.FileSystem

if ($TestRoot -match "['`"]") { throw "-TestRoot can't contain quotes." }

function Find-Iscc {
  $c = @()
  $w = Get-Command ISCC.exe -ErrorAction SilentlyContinue
  if ($w) { $c += $w.Source }
  foreach ($b in ${env:ProgramFiles(x86)}, $env:ProgramFiles, (Join-Path $env:LOCALAPPDATA 'Programs')) {
    if ($b) { $c += (Join-Path $b 'Inno Setup 6\ISCC.exe') }
  }
  foreach ($p in $c) { if ($p -and (Test-Path $p)) { return $p } }
  return $null
}
$iscc = $null
if ($Packager -ne 'IExpress') {
  $iscc = Find-Iscc
  if (-not $iscc -and $Packager -eq 'Inno') { throw "Inno Setup 6 (ISCC.exe) isn't installed: winget install JRSoftware.InnoSetup" }
  if (-not $iscc) { Write-Warning "Inno Setup isn't installed, so this build uses IExpress, which antivirus programs flag more often. Install it: winget install JRSoftware.InnoSetup" }
}

$cert = $null
if ($SignCert) {
  $t = $SignCert -replace '\s', ''
  $cert = Get-ChildItem Cert:\CurrentUser\My, Cert:\LocalMachine\My -CodeSigningCert -ErrorAction SilentlyContinue |
    Where-Object { $_.Thumbprint -eq $t } | Select-Object -First 1
  if (-not $cert) { throw "No code-signing certificate with thumbprint $t in Cert:\CurrentUser\My or Cert:\LocalMachine\My." }
  if (-not $cert.HasPrivateKey) { throw "The certificate $t has no private key on this PC, so it can't sign." }
}
function Set-Signature([string]$path) {
  if (-not $cert) { return }
  $r = Set-AuthenticodeSignature -FilePath $path -Certificate $cert -TimestampServer $TimestampUrl -HashAlgorithm SHA256
  if ($r.Status -ne 'Valid') { throw "Signing $path failed: $($r.Status) $($r.StatusMessage)" }
}

$here = $PSScriptRoot
$proj = Split-Path -Parent $here
$name = 'YSSVirus Assistant'
$work = Join-Path $env:TEMP ("yss-installer-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
$payload = Join-Path $work 'payload'
$pkg = Join-Path $work 'pkg'
New-Item -ItemType Directory -Force $payload, $pkg | Out-Null
Write-Host "Building in $work"

# 1. The app, exactly as committed (git archive), without the tests and developer tools.
$top = (git -C $proj rev-parse --show-toplevel).Trim()
$rel = (git -C $proj rev-parse --show-prefix).Trim().TrimEnd('/')
$commit = (git -C $proj rev-parse --short $Ref).Trim()
$appZip = Join-Path $work 'app.zip'
git -C $top archive --format=zip -o $appZip "${Ref}:$rel"
if ($LASTEXITCODE) { throw "git archive failed" }
[IO.Compression.ZipFile]::ExtractToDirectory($appZip, (Join-Path $payload 'app'))
foreach ($d in 'tests', 'dev') { Remove-Item (Join-Path $payload "app\$d") -Recurse -Force -ErrorAction SilentlyContinue }
Remove-Item (Join-Path $payload 'app\installer') -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item (Join-Path $here 'uninstall.ps1') $payload
# Setup's own scripts also go into the program, so it can carry on there after a restart (install.ps1 -Resume).
New-Item -ItemType Directory -Force (Join-Path $payload 'setup') | Out-Null
Copy-Item (Join-Path $here 'install.ps1'), (Join-Path $here 'setup-gui.ps1') (Join-Path $payload 'setup')
Set-Content -Path (Join-Path $payload 'version.txt') -Value "$commit" -Encoding ascii

# 2. Python, from python.org, verified.
$pyZip = Join-Path $work 'python.zip'
$url = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
Write-Host "Downloading $url"
Invoke-WebRequest -Uri $url -OutFile $pyZip -UseBasicParsing
$got = (Get-FileHash -Algorithm SHA256 $pyZip).Hash.ToLower()
if ($got -ne $PythonSha256.ToLower()) { throw "Python download doesn't match its published SHA-256 (got $got). Not building." }
$pyDir = Join-Path $payload 'python'
[IO.Compression.ZipFile]::ExtractToDirectory($pyZip, $pyDir)
$sig = Get-AuthenticodeSignature (Join-Path $pyDir 'python.exe')
if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'Python Software Foundation') {
  throw "python.exe isn't validly signed by the Python Software Foundation ($($sig.Status)). Not building."
}
# The embeddable Python only looks where its ._pth file says: add the app folder.
$pth = Get-ChildItem $pyDir -Filter 'python*._pth' | Select-Object -First 1
Add-Content -Path $pth.FullName -Value '..\app' -Encoding ascii

# Signed scripts, when a certificate was given (only these copies; the repo's files stay as they are).
foreach ($f in (Join-Path $payload 'uninstall.ps1'), (Join-Path $payload 'setup\install.ps1'), (Join-Path $payload 'setup\setup-gui.ps1')) {
  Set-Signature $f
}

# 3. One zip for the program, plus Setup's own scripts.
$payloadZip = Join-Path $pkg 'payload.zip'
[IO.Compression.ZipFile]::CreateFromDirectory($payload, $payloadZip, [IO.Compression.CompressionLevel]::Optimal, $false)
Copy-Item (Join-Path $payload 'setup\install.ps1'), (Join-Path $payload 'setup\setup-gui.ps1') $pkg
if ($PkgOut) {
  New-Item -ItemType Directory -Force $PkgOut | Out-Null
  Copy-Item (Join-Path $pkg '*') $PkgOut -Force
  Write-Host "Setup's files are also in $PkgOut"
}
$target = Join-Path $Out ("$name Setup" + $(if ($TestRoot) { ' (test)' } else { '' }) + '.exe')
New-Item -ItemType Directory -Force $Out | Out-Null
if (Test-Path $target) { Remove-Item $target -Force }

if ($iscc) {
  # 4. Inno Setup: a well-known installer format, with the app's icon and version details.
  $png = [IO.File]::ReadAllBytes((Join-Path $payload 'app\web\icons\icon-192.png'))
  $ico = Join-Path $work 'setup.ico'
  $ms = New-Object IO.MemoryStream
  $bw = New-Object IO.BinaryWriter($ms)
  $bw.Write([uint16]0); $bw.Write([uint16]1); $bw.Write([uint16]1)
  $bw.Write([byte]192); $bw.Write([byte]192); $bw.Write([byte]0); $bw.Write([byte]0)
  $bw.Write([uint16]1); $bw.Write([uint16]32); $bw.Write([uint32]$png.Length); $bw.Write([uint32]22)
  $bw.Write($png); $bw.Flush()
  [IO.File]::WriteAllBytes($ico, $ms.ToArray())
  $guiArgs = if ($TestRoot) { " -Root `"$TestRoot`" -Test" } else { '' }
  $defs = @(
    "#define AppName `"$name`"", "#define AppVersion `"$commit`"", "#define Pkg `"$pkg`"", "#define OutDir `"$Out`"",
    "#define OutName `"$([IO.Path]::GetFileNameWithoutExtension($target))`"", "#define Icon `"$ico`"", "#define GuiArgs '$guiArgs'"
  )
  $iss = Join-Path $work 'setup.iss'
  [IO.File]::WriteAllLines($iss, [string[]]($defs + @(Get-Content (Join-Path $here 'setup.iss'))), (New-Object Text.UTF8Encoding $true))
  & $iscc /Q $iss
  if ($LASTEXITCODE -or -not (Test-Path $target)) { throw "Inno Setup didn't make $target (exit $LASTEXITCODE)" }
  Set-Signature $target
  $size = [math]::Round((Get-Item $target).Length / 1MB, 1)
  Write-Host "Made $target ($size MB, Inno Setup$(if ($cert) { ', signed' } else { ', not signed' })) from commit $commit with Python $PythonVersion."
  Write-Host "Work folder (safe to delete): $work"
  exit 0
}

# 4. Fallback: IExpress (built into Windows) wraps it into one .exe. It can't hold folders, hence payload.zip.
$cmd = @(Get-Content (Join-Path $here 'install.cmd'))
if ($TestRoot) {  # baked in, so a test build can't install into the real folders
  $cmd = @($cmd[0], "set `"YSS_INSTALL_ROOT=$TestRoot`"", 'set "YSS_INSTALL_TEST=1"') + $cmd[1..($cmd.Count - 1)]
}
Set-Content -Path (Join-Path $pkg 'install.cmd') -Value $cmd -Encoding ascii  # CRLF line endings for cmd

$sed = Join-Path $work 'setup.sed'
@"
[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=1
HideExtractAnimation=1
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=$(if ($cert) { 6144 } else { 0 })
RebootMode=N
InstallPrompt=%InstallPrompt%
DisplayLicense=%DisplayLicense%
FinishMessage=%FinishMessage%
TargetName=%TargetName%
FriendlyName=%FriendlyName%
AppLaunched=%AppLaunched%
PostInstallCmd=%PostInstallCmd%
AdminQuietInstCmd=%AdminQuietInstCmd%
UserQuietInstCmd=%UserQuietInstCmd%
SourceFiles=SourceFiles
[Strings]
InstallPrompt=
DisplayLicense=
FinishMessage=
TargetName=$target
FriendlyName=$name Setup
AppLaunched=cmd /c .\install.cmd
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
FILE0="install.cmd"
FILE1="install.ps1"
FILE2="payload.zip"
FILE3="setup-gui.ps1"
[SourceFiles]
SourceFiles0=$pkg\
[SourceFiles0]
%FILE0%=
%FILE1%=
%FILE2%=
%FILE3%=
"@ | Set-Content -Path $sed -Encoding ascii
$p = Start-Process -FilePath "$env:SystemRoot\System32\iexpress.exe" -ArgumentList '/N', '/Q', $sed -Wait -PassThru
if (-not (Test-Path $target)) { throw "IExpress didn't make $target (exit $($p.ExitCode))" }
Set-Signature $target
$size = [math]::Round((Get-Item $target).Length / 1MB, 1)
Write-Host "Made $target ($size MB, IExpress$(if ($cert) { ', signed' } else { ', not signed' })) from commit $commit with Python $PythonVersion."
Write-Host "Work folder (safe to delete): $work"
