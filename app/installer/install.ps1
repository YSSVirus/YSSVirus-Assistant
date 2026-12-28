# Installs (or updates) YSSLabs for this Windows user. Run by the Setup window (setup-gui.ps1)
# from "YSSLabs Setup.exe", or on its own in a console (then it asks its questions there).
#
#   Program:  %LOCALAPPDATA%\Programs\YSSLabs   (replaced on every update)
#   Your data: where it already is (an earlier install's data folder, or the folder you run the assistant
#              from now: kept in place, nothing copied), else %LOCALAPPDATA%\YSSLabs.
#              Settings, chats, accounts, logs, engine, models; never touched by an update or the uninstaller.
# No administrator rights needed for the assistant. Which PC runs the AI is chosen later in the app.
# Docker (for the Linux sandbox and the isolated web browser) is used where it's installed, or installed
# for this Windows user if you say yes; only WSL 2 may need one administrator prompt. Windows Sandbox (for
# Windows scripts) is turned on if you say yes: one administrator prompt, then a restart.
#
# Restarts: when WSL 2 or Windows Sandbox needs one, everything else is finished first and what's left is saved
# in the data folder (.run\setup-resume.json). Nothing starts by itself at sign-in (no startup entry, no
# scheduled task): the next time the app is opened from its icon, the Setup window finishes first.
# Setup restarts the PC itself only if you chose that in the window (with a countdown you can cancel).
#
# Options (the window passes them; on a console, anything not given is asked):
#   -DataMode Keep|Copy|Fresh   what to do with an existing setup it finds (default: ask)
#   -Import <folder>            copy settings, chats and accounts from that folder
#   -Docker Yes|No              -WindowsSandbox Yes|No    (default: ask)
#   -Software <names>           extra tools to install now, with commas: browser,node,cad,ghidra,listen,speak,media,train_fast,train_simple, or None
#                               (default: ask). What each is for: Settings -> Software library, where all can be added later
#   -Ghidra Yes                 the same as -Software ghidra
#   -NoShortcuts -NoOpen        -Detect (print what's on this PC as JSON, change nothing)
#   -Resume                     carry on after a restart (run from the installed program's setup folder;
#                               -NoOpen there when the app is about to open anyway)
#   -Gui                        progress lines for the window: "##step <id> <state> <text>", "##restart", "##done"
#   -WaitMinutes <n>            an update waits up to this long for an answer still running on this PC (default 30)
#
# An update stops what runs from the program (the gateway, the model, an answer's window-less browser, the app
# window), replaces the program (retrying while Windows or antivirus still read files, and naming whatever still
# holds them if it can't), and then starts again what was running before: the model that was loaded, and the app
# window when it was open (or the app itself, unless -NoOpen).
#
# For testing: set YSS_INSTALL_ROOT to install under another folder; YSS_INSTALL_TEST=1 skips Docker,
# Windows Sandbox, icons, the Apps & features entry and opening the app. In test mode only: YSS_INSTALL_FAKE_RESTART=1 pretends Windows Sandbox needs a restart, and
# YSS_INSTALL_SLOW=<ms> waits that long before each step (to watch the window).
param(
  [string]$Import = '',
  [ValidateSet('Ask', 'Keep', 'Copy', 'Fresh')][string]$DataMode = 'Ask',
  [ValidateSet('Ask', 'Yes', 'No')][string]$Docker = 'Ask',
  [ValidateSet('Ask', 'Yes', 'No')][string]$WindowsSandbox = 'Ask',
  [ValidateSet('Ask', 'Yes', 'No')][string]$Ghidra = 'Ask',
  [string]$Software = 'Ask',
  [switch]$NoShortcuts,
  [switch]$NoOpen,
  [switch]$Detect,
  [switch]$Resume,
  [switch]$Gui,
  [string]$Root = '',
  [int]$WaitMinutes = 30,
  [switch]$Test
)
$ErrorActionPreference = 'Stop'
trap {  # one plain line for the Setup window, then the details
  if ($Gui) { Write-Host "##error $($_.Exception.Message)" }
  Write-Host ($_ | Out-String)
  exit 1
}
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUNBUFFERED = '1'  # so the window shows Python's output as it happens
Add-Type -AssemblyName System.IO.Compression.FileSystem

$name = 'YSSLabs'
if ($Root) { $env:YSS_INSTALL_ROOT = $Root }
if ($Test) { $env:YSS_INSTALL_TEST = '1' }
$root = $env:YSS_INSTALL_ROOT
$isTest = $env:YSS_INSTALL_TEST -eq '1'
if ($root) {
  $prog = Join-Path $root "Programs\$name"; $data = Join-Path $root $name
} else {
  $prog = Join-Path $env:LOCALAPPDATA "Programs\$name"; $data = Join-Path $env:LOCALAPPDATA $name
}
# Up to v84 the app was called YSSVirus Assistant. What is already in folders with that name stays there: an update must
# find the program and your data, and icons and pinned shortcuts keep working.
$oldName = 'YSSVirus Assistant'
$oldProg = Join-Path (Split-Path $prog) $oldName; $oldData = Join-Path (Split-Path $data) $oldName
if (-not (Test-Path (Join-Path $prog 'app')) -and (Test-Path (Join-Path $oldProg 'app\install.json'))) { $prog = $oldProg }
if (-not (Test-Path (Join-Path $data 'config.toml')) -and (Test-Path (Join-Path $oldData 'config.toml'))) { $data = $oldData }
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
# Work from the temp folder, never from inside the program: a current folder is an open handle on it (v56).
Set-Location -LiteralPath ([IO.Path]::GetTempPath())
[Environment]::CurrentDirectory = [IO.Path]::GetTempPath()
$py = Join-Path $prog 'python\python.exe'
$pyw = Join-Path $prog 'python\pythonw.exe'
$ai = Join-Path $prog 'app\aictl.py'
$wsbExe = Join-Path $env:SystemRoot 'System32\WindowsSandbox.exe'

function Step([string]$id, [string]$state, [string]$text = '') {
  if ($isTest -and $env:YSS_INSTALL_SLOW) { Start-Sleep -Milliseconds ([int]$env:YSS_INSTALL_SLOW) }  # tests: time to watch
  if ($Gui) { Write-Host "##step $id $state $text" }
  elseif ($text) { Write-Host $text }
}
function Say([string]$text) { Write-Host $text }

# Where your data lives. An update keeps the folder the installed program already uses; a first install
# finds the setup you use now (the running assistant, its desktop icon, or the default folder) and offers
# to keep using it right where it is, so nothing is copied and later updates or moves keep working.
function Find-Setup {
  # the folder holding aictl.py: starts at a drive letter and contains no other one (so not python.exe's path)
  $pathRe = '([A-Za-z]:[\\/](?:(?![A-Za-z]:[\\/])[^"])*?)[\\/]aictl\.py'
  $seen = @()
  $procs = Get-CimInstance Win32_Process -Filter "Name like 'python%'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'aictl\.py' }
  foreach ($p in $procs) {
    if ($p.CommandLine -match $pathRe) { $seen += $Matches[1] }
  }
  foreach ($n in $name, $oldName) {
    $lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) "$n.lnk"
    if (-not (Test-Path $lnk)) { continue }
    try {
      $s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
      if ("$($s.TargetPath) $($s.Arguments)" -match $pathRe) { $seen += $Matches[1] }
    } catch { }
  }
  foreach ($d in $seen) {
    $d = $d.Trim().Trim('"')
    if (-not $d -or ($d -like "$prog*")) { continue }
    # the installed program's own folder isn't a data folder; follow its install.json instead
    if (Test-Path (Join-Path $d 'config.toml')) { return (Resolve-Path $d).Path }
  }
  return $null
}

function Find-Docker {
  $c = @()
  $w = Get-Command docker -ErrorAction SilentlyContinue
  if ($w) { $c += $w.Source }
  $c += (Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\resources\bin\docker.exe')
  $c += (Join-Path $env:ProgramFiles 'Docker\Docker\resources\bin\docker.exe')
  foreach ($p in $c) { if ($p -and (Test-Path $p)) { return $p } }
  return $null
}

$keep = $null
$installJson = Join-Path $prog 'app\install.json'
if (Test-Path $installJson) {
  try { $keep = (Get-Content $installJson -Raw | ConvertFrom-Json).home } catch { }
  if ($keep -and -not (Test-Path (Join-Path $keep 'config.toml'))) { $keep = $null }
}

# ---------------------------------------------------------------- -Detect: what the window shows first
function Get-Software([string]$home_) {
  # which extra tools are here already, from what each of them leaves in the data folder
  if (-not $home_) { return }
  $d = Join-Path $home_ 'data'
  foreach ($n in 'browser', 'node', 'cad', 'ghidra', 'media') { if (Test-Path (Join-Path $d "$n-kit.json")) { $n } }
  foreach ($v in @('listen', 'whisper', 'whisper-cli.exe', 'ggml-*.bin'), @('speak', 'piper', 'piper.exe', '*.onnx')) {
    if ((Get-ChildItem (Join-Path $home_ "engine/$($v[1])") -Recurse -Filter $v[2] -ErrorAction SilentlyContinue) -and
        (Get-ChildItem (Join-Path $home_ "models/$($v[1])") -Filter $v[3] -ErrorAction SilentlyContinue)) { $v[0] }
  }
  foreach ($w in 'fast', 'simple') { if (Test-Path (Join-Path $home_ "engine/torch/$w/installed.json")) { "train_$w" } }
}

function Get-TrainFit {
  # Can training run on this PC's graphics card? '' when it can, else what's missing. The same rules as trainkit.py best_build.
  $smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
  if (-not $smi) { return 'Needs an NVIDIA graphics card. Simple works on any PC.' }
  $best = $null
  try {
    foreach ($l in @(& $smi.Source --query-gpu=name,memory.total,driver_version,compute_cap --format=csv,noheader,nounits 2>$null)) {
      $p = @($l -split ',' | ForEach-Object { $_.Trim() })
      if ($p.Count -lt 4) { continue }
      $cc = 0.0; $mb = 0.0
      if (-not [double]::TryParse($p[3], [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$cc)) { continue }
      [void][double]::TryParse($p[1], [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$mb)
      if (-not $best -or $cc -gt $best.cc -or ($cc -eq $best.cc -and $mb -gt $best.mb)) { $best = @{ name = $p[0]; mb = $mb; driver = $p[2]; cc = $cc } }
    }
  } catch { }
  if (-not $best) { return 'Needs an NVIDIA graphics card. Simple works on any PC.' }
  $d = 0.0
  if ($best.driver -match '^(\d+)\.(\d+)') { $d = [double]::Parse("$($Matches[1]).$($Matches[2])", [Globalization.CultureInfo]::InvariantCulture) }
  if ($best.cc -lt 5.0) { return "The $($best.name) is too old for PyTorch (it needs a card from about 2014 or newer)." }
  if ($best.mb -lt 2000) { return "The $($best.name) has too little memory; training needs at least 2 GB on the card." }
  if ($best.cc -ge 7.5 -and $best.cc -le 12.9 -and $d -ge 580) { return '' }
  if ($best.cc -le 9.0 -and $d -ge 528.33) { return '' }
  $need = if ($best.cc -gt 9.0) { '580' } else { '528.33' }
  return "Update the NVIDIA driver to $need or newer (this PC has $($best.driver))."
}

if ($Detect) {
  $found = $null
  if (-not $isTest -and -not $keep -and -not (Test-Path (Join-Path $data 'config.toml'))) { $found = Find-Setup }
  $caption = ''
  $edition = ''
  try { $caption = (Get-CimInstance Win32_OperatingSystem).Caption } catch { }
  try { $edition = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').EditionID } catch { }
  $info = [ordered]@{
    name = $name; prog = $prog; data = $(if ($keep) { $keep } else { $data }); update = [bool]$keep
    found = $found; os = $caption; home_edition = (($caption -match 'Home') -or ("$edition" -like 'Core*'))
    wsb_on = (Test-Path $wsbExe); docker = (Find-Docker); test = $isTest
    software = @(Get-Software $keep); train_why = (Get-TrainFit)
    resume_pending = (Test-Path (Join-Path $(if ($keep) { $keep } else { $data }) '.run\setup-resume.json'))
  }
  $info | ConvertTo-Json -Compress
  exit 0
}

# ---------------------------------------------------------------- the steps that can wait for a restart
# The extra tools (software.py has the same names; a test compares them), in the order they are installed in.
$EXTRAS = [ordered]@{ browser = 'Isolated browser'; node = 'Node.js'; cad = 'CAD tools'; ghidra = 'Ghidra'; media = 'Video tools'; listen = 'Speech to text'; speak = 'Natural voice'; train_fast = 'Training: Fast'; train_simple = 'Training: Simple' }

function Select-Software([string]$names) {
  # "cad, ghidra" -> the names to install, in order, with what they need
  $want = @($names -split '[,\s]+' | Where-Object { $_ } | ForEach-Object { $_.ToLower() })
  $bad = @($want | Where-Object { $_ -ne 'none' -and -not $EXTRAS.Contains($_) })
  if ($bad) { throw "There is no extra tool called $($bad -join ', '). There is $(@($EXTRAS.Keys) -join ', ')." }
  if (($want -contains 'cad') -or ($want -contains 'media')) { $want += 'browser' }
  @($EXTRAS.Keys | Where-Object { $want -contains $_ })
}

function Invoke-Software([string]$n, [string]$docker) {
  # one extra tool, through `ai software setup`: every file is checked against a fixed checksum there. Never stops the install.
  $title = $EXTRAS[$n]
  $later = 'Later: Settings -> Software library.'
  if ($isTest) { Step $n skip "(test) ${title}: not installed in test mode."; return 'skip' }
  if ($n -notin 'listen', 'speak', 'train_fast', 'train_simple') {
    if ($docker -eq 'skip') { Step $n skip "${title}: needs Docker, which you left out. $later"; return 'skip' }
    if ($docker -eq 'restart') { Step $n wait "${title}: installed after the restart, once Docker is ready."; return 'restart' }
  }
  Step $n run "$title ..."
  & $py $ai software setup $n --yes | Out-Host  # shown as it happens
  if ($LASTEXITCODE) { Step $n warn "$title isn't installed (see above). $later"; return 'warn' }
  Step $n ok "${title}: done."
  return 'ok'
}

function Invoke-Docker([string]$answer) {
  if ($answer -eq 'No') { Step docker skip 'Docker: skipped (Settings -> Tools -> Set up Docker, or ai docker setup, any time).'; return 'skip' }
  Step docker run 'Docker, for the Linux sandbox and the isolated web browser ...'
  $a = @($ai, 'docker', 'setup', '--no-prepare')
  if ($answer -eq 'Yes') { $a += '--yes' }
  & $py @a | Out-Host  # shown as it happens (a function's own output would only be returned)
  $code = $LASTEXITCODE
  if ($code -eq 3010) { Step docker wait 'Docker: Windows must restart to finish setting up WSL 2.'; return 'restart' }
  if ($code) { Step docker warn "Docker isn't ready (see above). Setup carries on; run ai docker setup later."; return 'warn' }
  Step docker ok 'Docker is ready.'
  # the sandbox and browser images (about 2 GB, once) download in the background
  Start-Process -FilePath $pyw -ArgumentList "`"$ai`" docker prepare"  # pythonw: runs without a window
  return 'ok'
}

function Invoke-WindowsSandbox([string]$answer) {
  if ($answer -eq 'No') { Step wsb skip 'Windows Sandbox: skipped (ai sandbox setup, any time).'; return 'skip' }
  if ($isTest -and $env:YSS_INSTALL_FAKE_RESTART -eq '1') { Step wsb wait '(test) Windows Sandbox: pretending a restart is needed.'; return 'restart' }
  if ($isTest) { Step wsb skip '(test) Windows Sandbox: not changed in test mode.'; return 'skip' }
  Step wsb run 'Windows Sandbox, for testing Windows scripts in a throwaway virtual machine ...'
  $a = @($ai, 'sandbox', 'setup')
  if ($answer -eq 'Yes') { $a += '--yes' }
  & $py @a
  $code = $LASTEXITCODE
  if ($code -eq 3010) { Step wsb wait 'Windows Sandbox is turned on; Windows must restart to finish.'; return 'restart' }
  if ($code) { Step wsb warn "Windows Sandbox wasn't turned on (see above)."; return 'warn' }
  Step wsb ok 'Windows Sandbox: done.'
  return 'ok'
}

function Open-App {
  if ($NoOpen -or $isTest) { Step open skip $(if ($isTest) { '(test) Not opening the app.' } else { 'Not opening the app (you chose that).' }); return }
  Step open run "Opening $name ..."
  Start-Process -FilePath $pyw -ArgumentList "`"$ai`" --gui start app"
  Step open ok "Opened $name."
}

function Register-Resume([hashtable]$todo, [string]$why) {
  # what's left, in the data folder; the app's icon opens Setup to finish it (nothing starts by itself at sign-in)
  $state = [ordered]@{ todo = $todo; why = $why; root = $root; test = $isTest; when = (Get-Date).ToString('s') }
  $runDir = Join-Path $data '.run'
  New-Item -ItemType Directory -Force $runDir | Out-Null
  [IO.File]::WriteAllText((Join-Path $runDir 'setup-resume.json'), ($state | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding $false))
  Say "After the restart, open $name from its icon: Setup finishes first ($(($todo.Keys | Where-Object { $_ -ne 'open' } | Sort-Object) -join ', ')), then the app opens."
  if ($Gui) { Write-Host "##restart $why" }
}

# ---------------------------------------------------------------- -Resume: after a restart
if ($Resume) {
  if (-not $keep) { throw "Can't find the installed program's data folder ($installJson). Run Setup again." }
  $data = $keep
  $statePath = Join-Path $data '.run\setup-resume.json'
  if (-not (Test-Path $statePath)) { Say 'Nothing left to finish.'; if ($Gui) { Write-Host '##done' }; exit 0 }
  $state = Get-Content $statePath -Raw | ConvertFrom-Json
  Remove-Item $statePath -Force
  Say "Finishing the setup of $name after the restart ($($state.why))."
  if ($isTest) { $env:YSS_INSTALL_FAKE_RESTART = '' }
  $again = @{}
  $dockerWas = ''
  if ($state.todo.docker) { $dockerWas = @(Invoke-Docker 'Yes')[-1]; if ($dockerWas -eq 'restart') { $again.docker = $true } }
  $wait = @(foreach ($n in (Select-Software "$($state.todo.software) $(if ($state.todo.ghidra) { 'ghidra' })")) { if (@(Invoke-Software $n $dockerWas)[-1] -eq 'restart') { $n } })
  if ($wait) { $again.software = $wait -join ',' }
  if ($state.todo.wsb) {
    if ($isTest -or (Test-Path $wsbExe)) { Step wsb ok $(if ($isTest) { '(test) Windows Sandbox: done.' } else { 'Windows Sandbox is on.' }) }
    elseif ((Invoke-WindowsSandbox 'Yes') -eq 'restart') { $again.wsb = $true }
  }
  if ($again.Count) {
    $again.open = [bool]$state.todo.open
    Register-Resume $again 'still waiting for a restart'
    exit 3010
  }
  if ($state.todo.open) {
    if ($NoOpen) { Step open ok "$name opens next." } else { Open-App }
  }
  Say 'All done.'
  if ($Gui) { Write-Host '##done' }
  exit 0
}

# ---------------------------------------------------------------- install
if ($Software -ne 'Ask') { $null = Select-Software $Software }   # an unknown name is said before anything is changed
$inPlace = $false
if ($keep) {
  $data = $keep
} elseif (-not $isTest -and -not $Import -and -not (Test-Path (Join-Path $data 'config.toml'))) {
  $found = Find-Setup
  if ($found) {
    if ($DataMode -eq 'Ask') {
      Write-Host ""
      Write-Host "Found the setup you use now: $found"
      Write-Host "  [K] Keep using it where it is (recommended): your settings, chats, accounts, engine and models"
      Write-Host "      stay in that folder and keep working; it's stopped now and started from the installed program."
      Write-Host "  [C] Copy settings, chats and accounts into $data (the old folder keeps working)."
      Write-Host "  [N] Start fresh in $data."
      $a = (Read-Host "K, C or N (Enter = K)").Trim().ToUpper()
      $DataMode = @{ 'C' = 'Copy'; 'N' = 'Fresh' }[$a]
      if (-not $DataMode) { $DataMode = 'Keep' }
    }
    if ($DataMode -eq 'Copy') { $Import = $found }
    elseif ($DataMode -eq 'Keep') { $data = $found; $inPlace = $true }
  }
}
Step program run "Installing $name"
# a full install redoes everything an earlier Setup was still waiting to finish
foreach ($d in $data, $keep) { if ($d) { Remove-Item (Join-Path $d '.run\setup-resume.json') -ErrorAction SilentlyContinue } }
Say "  program:   $prog"
Say "  your data: $data"

# ---------------------------------------------------------------- stopping, swapping and starting again (v56)
$retrySeconds = $(if ($isTest -and $env:YSS_INSTALL_RETRY_S) { [int]$env:YSS_INSTALL_RETRY_S } else { 20 })

function Test-Alive($id) { return [bool]($id -and (Get-Process -Id ([int]$id) -ErrorAction SilentlyContinue)) }

# What runs now, from the data folder's .run\state.json: started again after the update.
function Read-Running {
  $r = @{ gateway = $false; engine = $false; app = $false; profile = $null; port = $null }
  $sf = Join-Path $data '.run\state.json'
  if (-not (Test-Path $sf)) { return $r }
  try { $s = Get-Content $sf -Raw | ConvertFrom-Json } catch { return $r }
  $r.gateway = Test-Alive $s.gateway.pid
  $r.engine = Test-Alive $s.engine.pid
  $r.app = ($s.frontend.mode -eq 'app') -and (Test-Alive $s.frontend.pid)
  if ($s.profile) { $r.profile = [string]$s.profile }
  $args_ = @($s.engine.args)
  $i = [array]::IndexOf($args_, '--port')
  if ($i -ge 0 -and $i + 1 -lt $args_.Count) { $r.port = $args_[$i + 1] }
  return $r
}

# The processes that belong to this install: anything run from the program folder, the model engine, the app
# window (its own browser profile in the data folder) and the window-less browsers that run answers on this PC.
function Get-OwnProcesses {
  $names = "Name like 'python%' or Name='llama-server.exe' or Name='msedge.exe' or Name='chrome.exe' or Name='whisper-cli.exe'"
  $appProfile = Join-Path $data '.run\app-profile'
  Get-CimInstance Win32_Process -Filter $names -ErrorAction SilentlyContinue | Where-Object {
    $_.ProcessId -ne $PID -and (
      ($_.ExecutablePath -and ($_.ExecutablePath -like "$prog\*" -or $_.ExecutablePath -like "$data\engine\*")) -or
      ($_.CommandLine -and ($_.CommandLine.Contains($prog + '\') -or $_.CommandLine.Contains($appProfile) -or
        # runner browsers have a temp profile, not one under this install: a test install must never count (and close)
        # the real install's runners (v58: the test suite closed a live answer this way)
        (-not $isTest -and $_.CommandLine -match 'yss-runner-'))))
  }
}

# An answer still running on this PC (its window-less browser, or the engine busy): wait for it, up to -WaitMinutes.
function Wait-Answers($running) {
  $until = (Get-Date).AddMinutes($(if ($isTest) { 0 } else { $WaitMinutes }))
  $said = $false
  while ($true) {
    $busy = @(Get-OwnProcesses | Where-Object { $_.CommandLine -match 'yss-runner-' }).Count -gt 0
    if (-not $busy -and $running.engine -and $running.port) {
      try { $busy = @((Invoke-RestMethod "http://127.0.0.1:$($running.port)/slots" -TimeoutSec 5) | Where-Object { $_.is_processing }).Count -gt 0 } catch { }
    }
    if (-not $busy) { return }
    if ((Get-Date) -gt $until) { Say "An answer is still running after $WaitMinutes min; it's stopped now (what it wrote so far is saved in the chat)."; return }
    if (-not $said) { Step program run "Waiting for the answer still running on this PC to finish (up to $WaitMinutes min; or stop it in the app) ..."; $said = $true }
    Start-Sleep -Seconds 5
  }
}

function Stop-Everything {
  if ((Test-Path $py) -and (Test-Path $ai)) {
    Say "Stopping the running copy (app window, server, model) ..."
    & $py $ai stop *> $null
  }
  $left = @(Get-OwnProcesses)
  if ($left.Count) {
    Say "Closing what is still running from it: $(($left | ForEach-Object { "$($_.Name) ($($_.ProcessId))" }) -join ', ')"
    foreach ($p in $left) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    $until = (Get-Date).AddSeconds(15)
    while (@(Get-OwnProcesses).Count -and (Get-Date) -lt $until) { Start-Sleep -Milliseconds 300 }
  }
}

# Try an action until it works or the time is up (antivirus and Windows Search often still read new files).
function Invoke-Retry([scriptblock]$Act, [int]$Seconds) {
  $until = (Get-Date).AddSeconds($Seconds)
  while ($true) {
    try { & $Act; return $true }
    catch { if ((Get-Date) -ge $until) { $script:lastError = $_.Exception.Message; return $false }; Start-Sleep -Milliseconds 500 }
  }
}

# Which programs have files open under a folder: Windows' Restart Manager (what Windows Update uses to ask you
# to close programs), plus anything that runs from the program folder.
function Find-Holders([string]$path) {
  $found = @()
  try {
    if (-not ('YssHolders' -as [type])) {
      Add-Type -TypeDefinition @'
using System; using System.Collections.Generic; using System.Runtime.InteropServices; using System.Text;
public static class YssHolders {
  [StructLayout(LayoutKind.Sequential)] struct UniqueProcess { public int Pid; public System.Runtime.InteropServices.ComTypes.FILETIME Start; }
  [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct ProcessInfo {
    public UniqueProcess Process;
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string AppName;
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)] public string ServiceName;
    public int AppType; public uint Status; public uint Session; [MarshalAs(UnmanagedType.Bool)] public bool Restartable; }
  [DllImport("rstrtmgr.dll", CharSet = CharSet.Unicode)] static extern int RmStartSession(out uint h, int flags, StringBuilder key);
  [DllImport("rstrtmgr.dll")] static extern int RmEndSession(uint h);
  [DllImport("rstrtmgr.dll", CharSet = CharSet.Unicode)] static extern int RmRegisterResources(uint h, uint nFiles, string[] files, uint nApps, IntPtr apps, uint nSvc, IntPtr svcs);
  [DllImport("rstrtmgr.dll")] static extern int RmGetList(uint h, out uint needed, ref uint n, [In, Out] ProcessInfo[] info, ref uint reasons);
  public static string[] Of(string[] files) {
    uint h; var o = new List<string>();
    if (RmStartSession(out h, 0, new StringBuilder(64)) != 0) return o.ToArray();
    try {
      if (RmRegisterResources(h, (uint)files.Length, files, 0, IntPtr.Zero, 0, IntPtr.Zero) != 0) return o.ToArray();
      uint needed = 0, n = 0, reasons = 0;
      int r = RmGetList(h, out needed, ref n, null, ref reasons);
      if (r == 234 && needed > 0) {
        var info = new ProcessInfo[needed]; n = needed;
        if (RmGetList(h, out needed, ref n, info, ref reasons) == 0)
          for (int i = 0; i < n; i++) o.Add(info[i].AppName + " (process " + info[i].Process.Pid + ")");
      }
    } finally { RmEndSession(h); }
    return o.ToArray();
  }
}
'@
    }
    $files = @(if (Test-Path $path -PathType Leaf) { $path } else { Get-ChildItem -LiteralPath $path -Recurse -File -Force -ErrorAction SilentlyContinue | Select-Object -First 3000 | ForEach-Object FullName })
    if ($files.Count) { $found += [YssHolders]::Of([string[]]$files) }
  } catch { }
  $found += @(Get-OwnProcesses | ForEach-Object { "$($_.Name) (process $($_.ProcessId))" })
  return @($found | Select-Object -Unique)
}

function Stop-InUse([string]$path) {
  if (Test-Path $stage) { Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue }
  $who = @(Find-Holders $path)
  $what = $(if ($who.Count) { "$($who -join ', ') still has files open in $path" }
            else { "something still has $path open (often antivirus or Windows Search reading it: wait a minute)" })
  Step program fail 'The installed copy is still in use.'
  throw "The installed copy is still in use: $what. Close that and run Setup again; nothing was changed. ($script:lastError)"
}

# Replace the program with the unpacked copy. Renaming the whole folder is quickest; when the folder itself is held
# open (Setup's own window from an earlier version, Windows Search, antivirus) but what's inside it isn't, what is
# inside is swapped instead. Anything that fails is put back as it was.
function Install-Program {
  $leaf = Split-Path $prog -Leaf
  if (-not (Test-Path $prog)) {
    if (-not (Invoke-Retry { Rename-Item -LiteralPath $stage $leaf } $retrySeconds)) { Stop-InUse $stage }
    return
  }
  if (Invoke-Retry { Rename-Item -LiteralPath $prog (Split-Path $old -Leaf) } ([Math]::Min(5, $retrySeconds))) {
    if (Invoke-Retry { Rename-Item -LiteralPath $stage $leaf } $retrySeconds) { return }
    Rename-Item -LiteralPath $old $leaf
    Stop-InUse $stage
  }
  Say 'The program folder itself is held open; replacing what is inside it instead ...'
  New-Item -ItemType Directory -Force $old | Out-Null
  $moved = New-Object System.Collections.ArrayList
  foreach ($c in @(Get-ChildItem -LiteralPath $prog -Force)) {
    $src = $c.FullName; $dst = Join-Path $old $c.Name
    if (Invoke-Retry { Move-Item -LiteralPath $src $dst }.GetNewClosure() $retrySeconds) { [void]$moved.Add($c.Name); continue }
    foreach ($n in $moved) { Move-Item -LiteralPath (Join-Path $old $n) (Join-Path $prog $n) }
    Stop-InUse $src
  }
  $placed = New-Object System.Collections.ArrayList
  foreach ($c in @(Get-ChildItem -LiteralPath $stage -Force)) {
    $src = $c.FullName; $dst = Join-Path $prog $c.Name
    if (Invoke-Retry { Move-Item -LiteralPath $src $dst }.GetNewClosure() $retrySeconds) { [void]$placed.Add($c.Name); continue }
    foreach ($n in $placed) { Move-Item -LiteralPath (Join-Path $prog $n) (Join-Path $stage $n) }
    foreach ($n in $moved) { Move-Item -LiteralPath (Join-Path $old $n) (Join-Path $prog $n) }
    Stop-InUse $dst
  }
  Remove-Item -LiteralPath $stage -Recurse -Force
}

# Start again what ran before the update, from the new program: the model that was loaded (or just the server).
# The app window opens afterwards (Open-App) unless -NoOpen.
function Start-Again($running) {
  if (-not $running.gateway -and -not $running.engine) { return }
  if ($running.engine -and $running.profile) {
    Step restart run "Starting the server and loading the model again ($($running.profile)) ..."
    & $py $ai start api -p $running.profile
  } else {
    Step restart run 'Starting the server again ...'
    & $py $ai start api --no-load
  }
  if ($LASTEXITCODE) { Step restart warn "Couldn't start it again (see above). Open $name from its icon." }
  else { Step restart ok 'Running again, as before the update.' }
}

# 1. Stop what runs from the installed app (after any answer still running on this PC): its files are in use.
$before = Read-Running
if ($before.gateway -or $before.engine) { Wait-Answers $before }
Stop-Everything

# 2. Unpack next to it, then swap. Only program files are replaced; your data lives elsewhere.
$stage = "$prog.new"
$old = "$prog.old"
foreach ($d in $stage, $old) { if (Test-Path $d) { Remove-Item $d -Recurse -Force } }
New-Item -ItemType Directory -Force (Split-Path $prog) | Out-Null
$zip = Join-Path $here 'payload.zip'
if (-not (Test-Path $zip)) { throw "payload.zip isn't next to install.ps1 ($here). Run YSSLabs Setup.exe, made by build.ps1." }
[IO.Compression.ZipFile]::ExtractToDirectory($zip, $stage)
Install-Program
if (Test-Path $old) { Remove-Item $old -Recurse -Force -ErrorAction SilentlyContinue }
Step program ok "Program installed in $prog"

# 3. Tell the program where your data is (UTF-8 without BOM, so Python reads it).
Step data run 'Your data folder ...'
New-Item -ItemType Directory -Force $data | Out-Null
$json = @{ home = $data } | ConvertTo-Json -Compress
[IO.File]::WriteAllText((Join-Path $prog 'app\install.json'), $json, (New-Object Text.UTF8Encoding $false))
if ($inPlace) {
  # Same data folder, so the installed program sees the running copy's engine and app: stop them now.
  Say "Stopping the copy that runs from $data ..."
  & $py $ai stop
}

# 4. First install: bring over an existing setup (settings, chats, accounts), if there is one.
if (-not (Test-Path (Join-Path $data 'config.toml'))) {
  if (-not $Import -and -not $isTest -and -not $Gui -and $DataMode -eq 'Ask') {
    Write-Host ""
    Write-Host "Have you used YSSLabs from a folder before (a download or a git checkout)?"
    Write-Host "Its settings, chats and accounts can be copied over (the old folder keeps working;"
    Write-Host "models and the engine are used from where they are, nothing big is copied)."
    $Import = Read-Host "Paste that folder's path, or just press Enter to start fresh"
  }
  if ($Import) {
    & $py $ai import $Import.Trim().Trim('"')
    if ($LASTEXITCODE) { Say "Couldn't import from there; starting fresh. You can try later: ai import <folder>" }
  }
}
& $py $ai where
Step data ok "Your data: $data"

if ($isTest) {
  & $py $ai docker status; & $py $ai sandbox status
  Step docker skip '(test) Docker: not changed in test mode.'
}

# 5. Icons on the desktop and in the Start menu.
if ($NoShortcuts -or $isTest) {
  Step icons skip $(if ($isTest) { '(test) No icons in test mode.' } else { 'No icons (you chose that).' })
} else {
  Step icons run 'Icons on the desktop and in the Start menu ...'
  & $py $ai shortcuts
  Step icons ok 'Icons made.'
}

# 6. Apps & features entry (uninstall keeps your data).
if ($isTest) {
  Step apps skip '(test) No Apps & features entry in test mode.'
} else {
  $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\YSSVirusAssistant'
  New-Item -Path $key -Force | Out-Null
  $version = (Get-Content (Join-Path $prog 'version.txt') -ErrorAction SilentlyContinue | Select-Object -First 1)
  $icon = Join-Path $data '.run\app.ico'
  $props = @{
    DisplayName = $name; DisplayVersion = "$version"; Publisher = 'YSSLabs'; InstallLocation = $prog
    UninstallString = "`"$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe`" -NoProfile -ExecutionPolicy RemoteSigned -File `"$prog\uninstall.ps1`""
    DisplayIcon = $(if (Test-Path $icon) { $icon } else { $pyw })
  }
  foreach ($k in $props.Keys) { Set-ItemProperty -Path $key -Name $k -Value $props[$k] }
  Set-ItemProperty -Path $key -Name NoModify -Value 1 -Type DWord
  Set-ItemProperty -Path $key -Name NoRepair -Value 1 -Type DWord
  Step apps ok 'Added to Apps & features (uninstall keeps your data).'
}

# 7. Docker, for the Linux sandbox and the isolated web browser. Uses Docker Desktop where it's already
# installed; otherwise installs it for this Windows user (WSL 2 may need one administrator prompt and a
# restart). Docker shows its own terms when it first starts. Never stops the install.
$todo = @{}
$dockerWas = ''
if (-not $isTest) { $dockerWas = @(Invoke-Docker $Docker)[-1]; if ($dockerWas -eq 'restart') { $todo.docker = $true } }

# 7b. The extra tools that were chosen. All but voice run only in Docker's virtual machine. A failure never stops the install.
if ($Software -eq 'Ask') {
  $Software = ''
  if (-not $Gui -and -not $isTest -and $Ghidra -eq 'Ask') {
    Say 'Extra tools (any of them can be added later in Settings -> Software library):'
    Say '  browser  opens web pages and tries out what the assistant builds (2 GB)     node    runs JavaScript apps (80 MB)'
    Say '  cad      makes exact 3D parts (400 MB)                                      ghidra  looks inside programs (710 MB)'
    Say '  listen   turns your speech into text (160 MB)                               speak   reads answers aloud (90 MB)'
    Say '  media    the model comparison tests with videos and 3D models (90 MB)'
    Say '  train_fast    trains your own models on the graphics card (about 2.6 GB)   train_simple  on the processor (140 MB)'
    $Software = Read-Host 'Which ones now? Names with commas, or Enter for none'
  }
}
if ($Ghidra -eq 'Yes') { $Software = "$Software,ghidra" }
$wait = @(foreach ($n in (Select-Software $Software)) { if (@(Invoke-Software $n $dockerWas)[-1] -eq 'restart') { $n } })
if ($wait) { $todo.software = $wait -join ',' }

# 8. Windows Sandbox, for testing Windows scripts (PowerShell, cmd) in a throwaway virtual machine.
# Windows 10/11 Pro, Enterprise or Education only. One administrator prompt, then a restart.
if ((Invoke-WindowsSandbox $WindowsSandbox) -eq 'restart') { $todo.wsb = $true }

# 9. Start again what ran before the update (the app, when it opens below, does this itself).
if ($NoOpen -or $isTest) { Start-Again $before }

# 10. A restart is needed: finish the rest after it. Otherwise open the app.
if ($todo.Count) {
  $todo.open = -not $NoOpen
  $why = @(@{ docker = 'setting up WSL 2 for Docker'; wsb = 'turning on Windows Sandbox' }[[string[]]($todo.Keys | Where-Object { $_ -notin 'open', 'software' })]) -join ' and '
  Step open wait 'Opens after the restart.'
  Register-Resume $todo "to finish $why"
  exit 3010
}
Open-App
Say ""
Say "Done. The app's first screen creates your account; Settings -> Server picks which PC runs the AI."
if ($Gui) { Write-Host '##done' }
