# Builds the YSSVirus Assistant Android app (an .apk you can install on a phone) without Gradle:
# aapt2 (resources) -> javac -> d8 (dex) -> zipalign -> apksigner.
#
# Needs a JDK 17 and an Android SDK with platforms;android-36 and build-tools;36.1.0.
# By default both come from Documents\claude\android-toolchain (jdk17, sdk); override with -Jdk / -Sdk.
# The signing key is kept OUTSIDE the repo (default: <toolchain>\keys). Keep it: an update of the app on the
# phone must be signed with the same key, or Android refuses to install it over the old one.
#
#   powershell -ExecutionPolicy RemoteSigned -File build.ps1         -> build\YSSVirus-Assistant.apk
param(
    [string]$Toolchain = (Join-Path $env:USERPROFILE "Documents\claude\android-toolchain"),
    [string]$Jdk = "",
    [string]$Sdk = "",
    [string]$Platform = "android-36",
    [string]$BuildTools = "36.1.0",
    [string]$KeyDir = ""
)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Jdk) { $Jdk = Join-Path $Toolchain "jdk17" }
if (-not $Sdk) { $Sdk = Join-Path $Toolchain "sdk" }
if (-not $KeyDir) { $KeyDir = Join-Path $Toolchain "keys" }
$bt = Join-Path $Sdk "build-tools\$BuildTools"
$jar = Join-Path $Sdk "platforms\$Platform\android.jar"
foreach ($p in @("$Jdk\bin\javac.exe", "$bt\aapt2.exe", "$bt\d8.bat", "$bt\zipalign.exe", "$bt\apksigner.bat", $jar)) {
    if (-not (Test-Path $p)) { throw "Missing $p (see the top of build.ps1 for what this needs)" }
}
$env:JAVA_HOME = $Jdk
$env:PATH = "$Jdk\bin;$env:PATH"

function Invoke-Step([string]$what, [scriptblock]$cmd) {
    Write-Host "== $what"
    # the tools print notes on stderr; Windows PowerShell 5 would treat those as errors, so judge by exit code
    $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { & $cmd 2>&1 | ForEach-Object { "$_" } | Where-Object { $_ -notmatch '^(Note: |Generating )' } | Write-Host }
    finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw "$what failed (exit $LASTEXITCODE)" }
}

$out = Join-Path $here "build"
if (Test-Path $out) { Remove-Item $out -Recurse -Force }   # only build output lives here (git-ignored)
New-Item -ItemType Directory -Force "$out\gen", "$out\classes", "$out\dex" | Out-Null

Invoke-Step "Compile resources" { & "$bt\aapt2.exe" compile --dir (Join-Path $here "res") -o "$out\res.zip" }
Invoke-Step "Link resources and manifest" {
    & "$bt\aapt2.exe" link -I $jar --manifest (Join-Path $here "AndroidManifest.xml") -o "$out\base.apk" `
        --java "$out\gen" --min-sdk-version 26 --target-sdk-version 36 "$out\res.zip"
}

$sources = @(Get-ChildItem (Join-Path $here "src"), "$out\gen" -Recurse -Filter *.java | ForEach-Object { $_.FullName })
Invoke-Step "Compile Java" { & "$Jdk\bin\javac.exe" -encoding UTF-8 --release 11 -Xlint:-options -classpath $jar -d "$out\classes" @sources }

$classes = @(Get-ChildItem "$out\classes" -Recurse -Filter *.class | ForEach-Object { $_.FullName })
Invoke-Step "Convert to Android bytecode (d8)" { & "$bt\d8.bat" --release --min-api 26 --lib $jar --output "$out\dex" @classes }

Write-Host "== Add classes.dex"
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::Open("$out\base.apk", "Update")
try { [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, "$out\dex\classes.dex", "classes.dex") }
finally { $zip.Dispose() }

Invoke-Step "Align" { & "$bt\zipalign.exe" -p -f 4 "$out\base.apk" "$out\aligned.apk" }

# signing key: made once, kept outside the repo
$ks = Join-Path $KeyDir "yssvirus-assistant.jks"
$pwFile = Join-Path $KeyDir "keystore-password.txt"
if (-not (Test-Path $ks)) {
    New-Item -ItemType Directory -Force $KeyDir | Out-Null
    $bytes = New-Object byte[] 24; [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $pw = [Convert]::ToBase64String($bytes) -replace '[^A-Za-z0-9]', 'x'
    [IO.File]::WriteAllText($pwFile, $pw)
    Invoke-Step "Make the signing key (once)" {
        & "$Jdk\bin\keytool.exe" -genkeypair -keystore $ks -storepass $pw -keypass $pw -alias yssvirus `
            -keyalg RSA -keysize 3072 -validity 10000 -dname "CN=YSSVirus Assistant"
    }
}
$pw = [IO.File]::ReadAllText($pwFile).Trim()
$apk = Join-Path $out "YSSVirus-Assistant.apk"
Invoke-Step "Sign" { & "$bt\apksigner.bat" sign --ks $ks --ks-pass "pass:$pw" --ks-key-alias yssvirus --out $apk "$out\aligned.apk" }
Invoke-Step "Check signature" { & "$bt\apksigner.bat" verify $apk }
Remove-Item "$out\base.apk", "$out\aligned.apk", "$out\res.zip" -ErrorAction SilentlyContinue
Write-Host ""
Write-Host "Built $apk ($([math]::Round((Get-Item $apk).Length / 1KB)) KB)"
