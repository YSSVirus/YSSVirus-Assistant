# The Setup window for YSSLabs (Windows Forms, part of Windows: nothing to install).
# Pages: your data -> options -> progress (live steps, timer, details) -> done, or restart.
# The work itself is install.ps1, run in this window's own (windowless) console with the answers from these
# pages; its progress lines ("##step <id> <state> <text>", "##restart <why>", "##done") drive the window,
# everything else is the log.
#
# After a restart, opening the app from its icon runs this with -Resume -FromApp (aictl finish_setup_first):
# it opens on the progress page, finishes what was waiting for the restart, and the app opens after it.
# Nothing makes it start by itself at sign-in.
param([switch]$Resume, [switch]$FromApp, [string]$Root = '', [switch]$Test)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
trap {  # the window has no console: show what went wrong instead of vanishing
  [Windows.Forms.MessageBox]::Show("Setup stopped: $($_.Exception.Message)`n`n$($_.InvocationInfo.PositionMessage)",
    'YSSLabs Setup', 'OK', 'Error') | Out-Null
  exit 1
}

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$installer = Join-Path $here 'install.ps1'
# Never work from inside the program folder: a process's current folder is an open handle on it, and that alone stops
# Setup from replacing the folder (v56). After a restart this window runs from the installed program's setup folder.
Set-Location -LiteralPath ([IO.Path]::GetTempPath())
[Environment]::CurrentDirectory = [IO.Path]::GetTempPath()
if ($Root) { $env:YSS_INSTALL_ROOT = $Root }
if ($Test) { $env:YSS_INSTALL_TEST = '1' }
$isTest = $env:YSS_INSTALL_TEST -eq '1'
$countdownFrom = 60

# ---------------------------------------------------------------- look
function Col([string]$hex) { [Drawing.ColorTranslator]::FromHtml($hex) }
$Pal = @{ bg = Col '#0d0e10'; surface = Col '#141518'; raised = Col '#1b1c20'; hover = Col '#212227'; line = Col '#33363c'
        ink = Col '#ececef'; ink2 = Col '#c9cad0'; muted = Col '#9a9ca4'; faint = Col '#6d7078'
        accent = Col '#a3e635'; accentInk = Col '#0d0e10'; ok = Col '#4ade80'; warn = Col '#fbbf24'; danger = Col '#f87171' }
$Fnt = @{ title = New-Object Drawing.Font('Segoe UI Semibold', 15); sub = New-Object Drawing.Font('Segoe UI', 9.75)
        body = New-Object Drawing.Font('Segoe UI', 10); bold = New-Object Drawing.Font('Segoe UI Semibold', 10)
        small = New-Object Drawing.Font('Segoe UI', 9); mono = New-Object Drawing.Font('Consolas', 9.5)
        glyph = New-Object Drawing.Font('Segoe UI Symbol', 11); big = New-Object Drawing.Font('Segoe UI Symbol', 30) }

function New-Label([string]$text, $font = $Fnt.body, $color = $Pal.ink, [int]$x = 0, [int]$y = 0, [int]$w = 600, [int]$h = 0) {
  $l = New-Object Windows.Forms.Label
  $l.Text = $text; $l.Font = $font; $l.ForeColor = $color; $l.BackColor = [Drawing.Color]::Transparent; $l.UseMnemonic = $false
  $l.Location = New-Object Drawing.Point($x, $y)
  if ($h) { $l.Size = New-Object Drawing.Size($w, $h) } else { $l.AutoSize = $true; $l.MaximumSize = New-Object Drawing.Size($w, 0) }
  $l
}
function New-Button([string]$text, [bool]$primary = $false) {
  $b = New-Object Windows.Forms.Button
  $b.Text = $text; $b.Font = $Fnt.bold; $b.FlatStyle = 'Flat'; $b.Size = New-Object Drawing.Size(116, 34)
  $b.Cursor = [Windows.Forms.Cursors]::Hand
  if ($primary) { $b.BackColor = $Pal.accent; $b.ForeColor = $Pal.accentInk; $b.FlatAppearance.BorderColor = $Pal.accent }
  else { $b.BackColor = $Pal.raised; $b.ForeColor = $Pal.ink; $b.FlatAppearance.BorderColor = $Pal.line }
  $b.FlatAppearance.MouseOverBackColor = $(if ($primary) { Col '#bef264' } else { $Pal.hover })
  $b
}
function New-Check([string]$text, [int]$y, [bool]$checked = $true) {
  $c = New-Object Windows.Forms.CheckBox
  $c.Text = $text; $c.Font = $Fnt.body; $c.ForeColor = $Pal.ink; $c.Checked = $checked; $c.FlatStyle = 'Flat'
  $c.Location = New-Object Drawing.Point(0, $y); $c.Size = New-Object Drawing.Size(680, 26)
  $c
}
function New-Radio([string]$text, [int]$y, [bool]$checked = $false, [int]$x = 0) {
  $r = New-Object Windows.Forms.RadioButton
  $r.Text = $text; $r.Font = $Fnt.body; $r.ForeColor = $Pal.ink; $r.Checked = $checked; $r.FlatStyle = 'Flat'
  $r.Location = New-Object Drawing.Point($x, $y); $r.Size = New-Object Drawing.Size((680 - $x), 26)
  $r
}
function New-Page { $p = New-Object Windows.Forms.Panel; $p.Dock = 'Fill'; $p.BackColor = $Pal.bg; $p.Visible = $false; $p }

# ---------------------------------------------------------------- what's on this PC
function Get-Detect {
  $out = & powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File $installer -Detect 2>$null
  try { return ($out | Select-Object -Last 1 | ConvertFrom-Json) } catch { return $null }
}
$info = Get-Detect
if (-not $info) {
  [Windows.Forms.MessageBox]::Show("Setup couldn't look at this PC (install.ps1 -Detect failed).", 'YSSLabs Setup', 'OK', 'Error') | Out-Null
  exit 1
}
$name = $info.name
$resumeState = $null
if ($Resume) {
  $sp = Join-Path $info.data '.run\setup-resume.json'
  if (Test-Path $sp) { try { $resumeState = Get-Content $sp -Raw | ConvertFrom-Json } catch { } }
  if (-not $resumeState) { exit 0 }  # nothing left to finish
}

# ---------------------------------------------------------------- the window
$form = New-Object Windows.Forms.Form
$form.Text = "$name Setup" + $(if ($isTest) { ' (test)' } else { '' })
$form.ClientSize = New-Object Drawing.Size(760, 560)
$form.StartPosition = 'CenterScreen'; $form.FormBorderStyle = 'FixedSingle'; $form.MaximizeBox = $false
$form.BackColor = $Pal.bg; $form.ForeColor = $Pal.ink; $form.Font = $Fnt.body
$form.AutoScaleMode = 'Dpi'

$header = New-Object Windows.Forms.Panel
$header.Dock = 'Top'; $header.Height = 88; $header.BackColor = $Pal.surface
$logo = New-Label 'Y' (New-Object Drawing.Font('Segoe UI Black', 18)) $Pal.accentInk 28 22 44 44
$logo.BackColor = $Pal.accent; $logo.TextAlign = 'MiddleCenter'
$title = New-Label "Set up $name" $Fnt.title $Pal.ink 88 18 640
$subtitle = New-Label '' $Fnt.sub $Pal.muted 89 52 640
$header.Controls.AddRange(@($logo, $title, $subtitle))
$headLine = New-Object Windows.Forms.Panel; $headLine.Dock = 'Top'; $headLine.Height = 1; $headLine.BackColor = $Pal.line

$footer = New-Object Windows.Forms.Panel
$footer.Dock = 'Bottom'; $footer.Height = 64; $footer.BackColor = $Pal.surface
$footLine = New-Object Windows.Forms.Panel; $footLine.Dock = 'Bottom'; $footLine.Height = 1; $footLine.BackColor = $Pal.line
$stepLbl = New-Label '' $Fnt.small $Pal.faint 28 23 300
$btnBack = New-Button 'Back'; $btnBack.Location = New-Object Drawing.Point(368, 15)
$btnNext = New-Button 'Next' $true; $btnNext.Location = New-Object Drawing.Point(492, 15)
$btnCancel = New-Button 'Cancel'; $btnCancel.Location = New-Object Drawing.Point(616, 15)
$footer.Controls.AddRange(@($stepLbl, $btnBack, $btnNext, $btnCancel))

$body = New-Object Windows.Forms.Panel
$body.Dock = 'Fill'; $body.BackColor = $Pal.bg; $body.Padding = New-Object Windows.Forms.Padding(32, 26, 32, 10)
$form.Controls.Add($body); $form.Controls.Add($headLine); $form.Controls.Add($header)
$form.Controls.Add($footLine); $form.Controls.Add($footer)

# ---------------------------------------------------------------- page 1: your data
$pData = New-Page
$y = 0
$pData.Controls.Add((New-Label 'Installs for your Windows user only: no administrator rights needed for the assistant itself.' $Fnt.body $Pal.ink2 0 $y 690)); $y += 40
$rbKeep = $null; $rbCopy = $null; $rbFresh = $null; $chkImport = $null; $txtImport = $null
if ($info.update) {
  $pData.Controls.Add((New-Label 'Updating the installed copy. Only the program is replaced; your data stays where it is:' $Fnt.body $Pal.ink 0 $y 690)); $y += 30
  $pData.Controls.Add((New-Label $info.data $Fnt.mono $Pal.accent 0 $y 690)); $y += 34
} elseif ($info.found) {
  $pData.Controls.Add((New-Label 'Found the setup you use now:' $Fnt.body $Pal.ink 0 $y 690)); $y += 26
  $pData.Controls.Add((New-Label $info.found $Fnt.mono $Pal.accent 0 $y 690)); $y += 34
  $rbKeep = New-Radio 'Keep using it where it is (recommended): settings, chats, engine and models stay in that folder' $y $true; $y += 30
  $rbCopy = New-Radio "Copy settings, chats and accounts into $($info.data)" $y; $y += 30
  $rbFresh = New-Radio "Start fresh in $($info.data)" $y; $y += 34
  $pData.Controls.AddRange(@($rbKeep, $rbCopy, $rbFresh))
} else {
  $pData.Controls.Add((New-Label 'Your settings, chats, accounts, engine and models will be kept in:' $Fnt.body $Pal.ink 0 $y 690)); $y += 26
  $pData.Controls.Add((New-Label $info.data $Fnt.mono $Pal.accent 0 $y 690)); $y += 40
  $chkImport = New-Check 'Bring over settings, chats and accounts from a folder I used before' $y $false; $y += 32
  $txtImport = New-Object Windows.Forms.TextBox
  $txtImport.Location = New-Object Drawing.Point(22, $y); $txtImport.Size = New-Object Drawing.Size(520, 26)
  $txtImport.BackColor = $Pal.raised; $txtImport.ForeColor = $Pal.ink; $txtImport.BorderStyle = 'FixedSingle'; $txtImport.Font = $Fnt.mono
  $txtImport.Enabled = $false
  $btnBrowse = New-Button 'Browse...'; $btnBrowse.Location = New-Object Drawing.Point(552, ($y - 3)); $btnBrowse.Enabled = $false
  $btnBrowse.Add_Click({
    $d = New-Object Windows.Forms.FolderBrowserDialog
    $d.Description = 'The folder you ran YSSLabs from (it holds aictl.py and config.toml)'
    if ($d.ShowDialog($form) -eq 'OK') { $txtImport.Text = $d.SelectedPath }
  })
  $chkImport.Add_CheckedChanged({ $txtImport.Enabled = $chkImport.Checked; $btnBrowse.Enabled = $chkImport.Checked })
  $pData.Controls.AddRange(@($chkImport, $txtImport, $btnBrowse)); $y += 40
  $pData.Controls.Add((New-Label 'The old folder keeps working; the engine and models are used from where they are, nothing big is copied.' $Fnt.small $Pal.muted 22 $y 660))
}
$body.Controls.Add($pData)

# ---------------------------------------------------------------- page 2: options
# One list that scrolls. The extra tools stand in groups that open with a click, so the page stays short; the group's line
# says how many are chosen. Everything here can be added later in the app (Settings -> Software library).
$pOpt = New-Page
$flow = New-Object Windows.Forms.FlowLayoutPanel
$flow.Dock = 'Fill'; $flow.FlowDirection = 'TopDown'; $flow.WrapContents = $false; $flow.AutoScroll = $true; $flow.BackColor = $Pal.bg
$pOpt.Controls.Add($flow)
$have = @($info.software)
$extras = [ordered]@{}   # name -> its checkbox, size in MB, group
$groups = [ordered]@{}   # title -> its button, its panel

function Add-Row($c, [int]$top = 0, [int]$bottom = 0) { $c.Margin = New-Object Windows.Forms.Padding(0, $top, 0, $bottom); $flow.Controls.Add($c) }
function Add-Group([string]$group) {
  $b = New-Object Windows.Forms.Button
  $b.FlatStyle = 'Flat'; $b.FlatAppearance.BorderColor = $Pal.line; $b.FlatAppearance.MouseOverBackColor = $Pal.hover; $b.BackColor = $Pal.surface
  $b.ForeColor = $Pal.ink; $b.Font = $Fnt.bold; $b.TextAlign = 'MiddleLeft'; $b.Size = New-Object Drawing.Size(668, 34); $b.UseMnemonic = $false
  $b.Cursor = [Windows.Forms.Cursors]::Hand; $b.Tag = $group
  $p = New-Object Windows.Forms.Panel
  $p.Size = New-Object Drawing.Size(668, 6); $p.Visible = $false
  $b.Add_Click({ $x = $groups[$this.Tag].panel; $x.Visible = -not $x.Visible; Update-Groups })
  $groups[$group] = @{ button = $b; panel = $p }
  Add-Row $b 0 4; Add-Row $p 0 4
}
function Set-Can($check, [bool]$can) {
  # a box that can't be changed: grey, but readable (a disabled one is nearly black on this background)
  $check.AutoCheck = $can; $check.ForeColor = $(if ($can) { $Pal.ink } else { $Pal.muted })
}
function Add-Line([string]$group, $check, [string]$note) {
  $p = $groups[$group].panel
  $check.Location = New-Object Drawing.Point(12, $p.Height); $check.Width = 650
  $n = New-Label $note $Fnt.small $Pal.muted 34 ($p.Height + 24) 620
  $p.Controls.AddRange(@($check, $n)); $p.Height += 48
}
function Add-Extra([string]$id, [string]$group, [string]$text, [int]$mb, [string]$note, [bool]$on = $false) {
  $here = $have -contains $id
  $size = if ($mb -ge 1000) { "about $([Math]::Round($mb / 1000, 1)) GB" } else { "about $mb MB" }
  $c = New-Check "$text ($(if ($here) { 'already installed' } else { $size }))" 0 ($on -or $here)
  if ($here) { Set-Can $c $false }
  $c.Add_CheckedChanged({ Update-Groups })
  $extras[$id] = @{ check = $c; mb = $mb; here = $here; group = $group }
  Add-Line $group $c $note
}
function Test-Chosen([string]$id) { $extras[$id].check.Checked -and -not $extras[$id].here }
function Update-Groups {
  # what a tool needs comes along; without Docker only voice is left
  if ($script:updating) { return }
  $script:updating = $true
  foreach ($id in @($extras.Keys)) {
    if ($id -in 'listen', 'speak', 'train_fast', 'train_simple' -or $extras[$id].here) { continue }
    Set-Can $extras[$id].check $chkDocker.Checked
    if (-not $chkDocker.Checked) { $extras[$id].check.Checked = $false }
  }
  if (((Test-Chosen 'cad') -or (Test-Chosen 'media')) -and -not $extras.browser.here) { $extras.browser.check.Checked = $true; Set-Can $extras.browser.check $false }
  foreach ($g in @($groups.Keys)) {
    $mine = @($extras.Values | Where-Object { $_.group -eq $g })
    $all = $mine.Count; $n = @($mine | Where-Object { $_.check.Checked }).Count
    if ($g -eq $WIN) { $all++; if ($chkWsb.Checked) { $n++ } }
    $groups[$g].button.Text = "  $([string][char]$(if ($groups[$g].panel.Visible) { 0x25BE } else { 0x25B8 }))  $g    $n of $all chosen"
  }
  $mb = 0
  if ($chkDocker.Checked -and -not $info.docker) { $mb += 600 }
  foreach ($id in @($extras.Keys)) { if (Test-Chosen $id) { $mb += $extras[$id].mb } }
  if ($chkAll) { $chkAll.Checked = Test-AllChosen }
  $sumLbl.Text = if ($mb) { "To download: about $(if ($mb -ge 1000) { "$([Math]::Round($mb / 1000, 1)) GB" } else { "$mb MB" })" } else { 'Nothing extra to download' }
  $script:updating = $false
}
function Test-CanPick($e) { -not $e.here -and -not $e.blocked }
function Test-WsbCanPick { -not $info.wsb_on -and -not $info.home_edition }
function Test-AllChosen {
  # true when every tool this PC can take is ticked (and Docker, which most of them need)
  if (-not $chkDocker.Checked) { return $false }
  foreach ($e in @($extras.Values)) { if ((Test-CanPick $e) -and -not $e.check.Checked) { return $false } }
  if ((Test-WsbCanPick) -and -not $chkWsb.Checked) { return $false }
  $true
}
function Set-All([bool]$on) {
  # Select all: every extra tool this PC can take, with Docker; clearing it leaves out all that aren't installed yet
  if ($script:updating) { return }
  if ($on -and -not $chkDocker.Checked) { $chkDocker.Checked = $true }   # Update-Groups then makes the Docker tools choosable
  $script:updating = $true
  foreach ($e in @($extras.Values)) { if (Test-CanPick $e) { $e.check.Checked = $on } }
  if (Test-WsbCanPick) { $chkWsb.Checked = $on }
  $script:updating = $false
  Update-Groups
}

$WIN = 'Windows scripts'
$dockerText = if ($info.docker) { 'Docker, which most extra tools run in (uses the Docker Desktop already on this PC)' }
              else { 'Docker, which most extra tools run in (installs Docker Desktop for you, about 600 MB)' }
$chkDocker = New-Check $dockerText 0 $true
Add-Row $chkDocker
Add-Row (New-Label $(if ($info.docker) { "Keeps what the assistant tries out in a virtual machine, away from your files." }
                     else { 'Keeps what the assistant tries out away from your files. Windows may ask once to allow WSL 2, and want a restart; Docker shows its own terms.' }) $Fnt.small $Pal.muted 0 0 640) 0 10
$flow.Controls[1].Margin = New-Object Windows.Forms.Padding(22, 0, 0, 10)
Add-Row (New-Label 'Extra tools: open a group to choose' $Fnt.bold $Pal.ink) 0 2
Add-Row (New-Label 'You can add or leave out any of them later in the app: Settings, Software library.' $Fnt.small $Pal.muted) 0 6
$chkAll = New-Check 'Select all extra tools (everything this PC can take)' 0 $false
$chkAll.Font = $Fnt.bold
$chkAll.Add_CheckedChanged({ Set-All $chkAll.Checked })
Add-Row $chkAll 0 6
$sumLbl = New-Label '' $Fnt.small $Pal.accent

Add-Group 'Web and apps'
Add-Extra 'browser' 'Web and apps' 'Isolated browser' 2000 'Opens web pages and tries out what the assistant builds. CAD tools and Video tools need it too.' $true
Add-Extra 'node' 'Web and apps' 'Node.js' 80 'Runs apps written in JavaScript, and checks JavaScript files for mistakes.'
Add-Group 'Making and inspecting'
Add-Extra 'cad' 'Making and inspecting' 'CAD tools' 400 'Makes and measures exact 3D parts for printing or a workshop (STEP, STL).'
Add-Extra 'ghidra' 'Making and inspecting' 'Ghidra' 710 'Looks inside programs: what they do, why they fail. They are read, never started.'
Add-Group 'Voice'
Add-Extra 'listen' 'Voice' 'Speech to text' 160 'Talk instead of typing. It stays on this PC. Needs no Docker.'
Add-Extra 'speak' 'Voice' 'Natural voice' 90 'Reads answers aloud with a natural voice made on this PC. Needs no Docker.'
Add-Group 'Model comparison'
Add-Extra 'media' 'Model comparison' 'Video tools' 90 'For comparing AI models with tests that make videos, sound and 3D models.'
Add-Group 'Training'
Add-Extra 'train_fast' 'Training' 'Training: Fast' 2600 $(if ($info.train_why) { "Doesn't fit this PC: $($info.train_why)" } else { 'Trains your own models on the graphics card. The PyTorch build that fits this card is picked for you. Needs no Docker.' })
if ($info.train_why -and -not $extras.train_fast.here) { $extras.train_fast.check.Checked = $false; Set-Can $extras.train_fast.check $false; $extras.train_fast.blocked = $true }
Add-Extra 'train_simple' 'Training' 'Training: Simple' 140 'Trains your own models on the processor: any PC, slower, good for tiny models. Needs no Docker. One of the two is enough.'
Add-Group $WIN
$chkWsb = New-Check 'Windows Sandbox (part of Windows)' 0 $false
if ($info.wsb_on) { $chkWsb.Checked = $true; Set-Can $chkWsb $false }
if ($info.home_edition -and -not $info.wsb_on) { Set-Can $chkWsb $false }
$chkWsb.Add_CheckedChanged({ Update-Groups })
$wsbNote = if ($info.wsb_on) { 'Already on.' } elseif ($info.home_edition) { "Needs Windows Pro, Enterprise or Education; this PC has $($info.os)." }
           else { 'Tests Windows scripts in a throwaway virtual machine. One administrator prompt, then a restart.' }
Add-Line $WIN $chkWsb $wsbNote
$chkDocker.Add_CheckedChanged({ Update-Groups })
Add-Row $sumLbl 4 12
$chkIcons = New-Check 'Icons on the desktop and in the Start menu' 0 $true
$chkOpen = New-Check "Open $name when Setup is done" 0 $true
Add-Row $chkIcons; Add-Row $chkOpen 0 10
Add-Row (New-Label 'If a restart is needed (only for WSL 2 or Windows Sandbox):' $Fnt.bold $Pal.ink) 0 2
$rbAuto = New-Radio 'Restart automatically (60 s countdown, you can cancel it)' 0 $false 0
$rbAsk = New-Radio 'Ask me first' 26 $true 0
$rbLater = New-Radio "I'll restart later myself" 52 $false 0
$grpRestart = New-Object Windows.Forms.Panel
$grpRestart.Size = New-Object Drawing.Size(668, 82)
$grpRestart.Controls.AddRange(@($rbAuto, $rbAsk, $rbLater))   # own group: one choice
Add-Row $grpRestart
foreach ($c in $chkDocker, $chkAll, $chkIcons, $chkOpen) { $c.Width = 668 }
Update-Groups
$body.Controls.Add($pOpt)

# ---------------------------------------------------------------- page 3: progress
$pRun = New-Page
$NAMES = @{ program = 'Install the program'; data = 'Your data folder'; icons = 'Icons'; apps = 'Apps & features entry'; docker = 'Docker'
            browser = 'Isolated browser'; node = 'Node.js'; cad = 'CAD tools'; ghidra = 'Ghidra'; media = 'Video tools'
            listen = 'Speech to text'; speak = 'Natural voice'; wsb = 'Windows Sandbox'; open = "Open $name" }
$EXTRA_ORDER = 'browser', 'node', 'cad', 'ghidra', 'media', 'listen', 'speak'   # as install.ps1 goes through them
$STEPS = [ordered]@{}
$rows = @{}
$list = New-Object Windows.Forms.Panel
$list.Location = New-Object Drawing.Point(0, 0); $list.AutoScroll = $true
$barBack = New-Object Windows.Forms.Panel
$barBack.Size = New-Object Drawing.Size(690, 6); $barBack.BackColor = $Pal.raised
$barFill = New-Object Windows.Forms.Panel
$barFill.Location = New-Object Drawing.Point(0, 0); $barFill.Size = New-Object Drawing.Size(0, 6); $barFill.BackColor = $Pal.accent
$barBack.Controls.Add($barFill)
$nowLbl = New-Label 'Starting ...' $Fnt.small $Pal.ink2 0 0 560 20; $nowLbl.AutoEllipsis = $true
$timeLbl = New-Label '0:00' $Fnt.small $Pal.muted 590 0 100 20; $timeLbl.TextAlign = 'TopRight'
$lnkLog = New-Object Windows.Forms.LinkLabel
$lnkLog.Text = 'Show details'; $lnkLog.Font = $Fnt.small; $lnkLog.LinkColor = $Pal.accent; $lnkLog.ActiveLinkColor = $Pal.accent; $lnkLog.AutoSize = $true
$logBox = New-Object Windows.Forms.TextBox
$logBox.Multiline = $true; $logBox.ReadOnly = $true; $logBox.ScrollBars = 'Vertical'; $logBox.WordWrap = $true
$logBox.BackColor = Col '#0a0b0d'; $logBox.ForeColor = $Pal.ink2; $logBox.BorderStyle = 'FixedSingle'; $logBox.Font = $Fnt.mono
$logBox.Visible = $false
$lnkLog.Add_LinkClicked({ $logBox.Visible = -not $logBox.Visible; $lnkLog.Text = $(if ($logBox.Visible) { 'Hide details' } else { 'Show details' }) })
$pRun.Controls.AddRange(@($list, $barBack, $nowLbl, $timeLbl, $lnkLog, $logBox))
$body.Controls.Add($pRun)

function Set-Steps([string[]]$ids) {
  # one line for each thing that will be done, now that it is known
  $y = 0
  foreach ($k in $ids) {
    $STEPS[$k] = $NAMES[$k]
    $g = New-Label ([string][char]0x25CB) $Fnt.glyph $Pal.faint 0 $y 26 24
    $t = New-Label $NAMES[$k] $Fnt.body $Pal.muted 30 ($y + 2) 180
    $d = New-Label '' $Fnt.small $Pal.faint 214 ($y + 4) 455 20
    $d.AutoEllipsis = $true
    $list.Controls.AddRange(@($g, $t, $d))
    $rows[$k] = @{ glyph = $g; text = $t; detail = $d; state = 'pending' }
    $y += 24
  }
  $list.Size = New-Object Drawing.Size(694, [Math]::Min($y + 2, 218))
  $y = $list.Height + 6
  $barBack.Top = $y; $nowLbl.Top = $y + 14; $timeLbl.Top = $y + 14; $lnkLog.Location = New-Object Drawing.Point(0, ($y + 38))
  $logBox.Location = New-Object Drawing.Point(0, ($y + 60)); $logBox.Size = New-Object Drawing.Size(690, [Math]::Max(60, 350 - $y - 60))
}

# ---------------------------------------------------------------- page 4: done / restart / failed
$pEnd = New-Page
$endGlyph = New-Label '' $Fnt.big $Pal.ok 0 0 60 60
$endTitle = New-Label '' $Fnt.title $Pal.ink 70 6 620
$endText = New-Label '' $Fnt.body $Pal.ink2 70 44 620
$endCount = New-Label '' (New-Object Drawing.Font('Segoe UI Semibold', 22)) $Pal.warn 70 130 620
$btnRestartNow = New-Button 'Restart now' $true; $btnRestartNow.Location = New-Object Drawing.Point(70, 190); $btnRestartNow.Visible = $false
$btnRestartLater = New-Button 'Later'; $btnRestartLater.Location = New-Object Drawing.Point(196, 190); $btnRestartLater.Visible = $false
$btnRestartLater.Width = 150
$pEnd.Controls.AddRange(@($endGlyph, $endTitle, $endText, $endCount, $btnRestartNow, $btnRestartLater))
$body.Controls.Add($pEnd)

# ---------------------------------------------------------------- navigation
$pages = @($pData, $pOpt, $pRun, $pEnd)
$script:page = 0
function Show-Page([int]$i) {
  $script:page = $i
  for ($k = 0; $k -lt $pages.Count; $k++) { $pages[$k].Visible = ($k -eq $i) }
  switch ($i) {
    0 { $subtitle.Text = 'Where your data lives'; $stepLbl.Text = 'Step 1 of 3'; $btnBack.Visible = $false; $btnNext.Visible = $true; $btnNext.Text = 'Next'; $btnCancel.Text = 'Cancel' }
    1 { $subtitle.Text = 'What to set up'; $stepLbl.Text = 'Step 2 of 3'; $btnBack.Visible = $true; $btnNext.Visible = $true; $btnNext.Text = 'Install'; $btnCancel.Text = 'Cancel' }
    2 { $subtitle.Text = $(if ($resumeState) { 'Finishing after the restart' } else { 'Installing' }); $stepLbl.Text = $(if ($resumeState) { '' } else { 'Step 3 of 3' })
        $btnBack.Visible = $false; $btnNext.Visible = $false; $btnCancel.Text = 'Cancel' }
    3 { $btnBack.Visible = $false; $btnNext.Visible = $false; $btnCancel.Text = 'Close'; $stepLbl.Text = '' }
  }
}
$btnBack.Add_Click({ if ($script:page -gt 0) { Show-Page ($script:page - 1) } })
$btnNext.Add_Click({
  if ($script:page -eq 0) {
    if ($chkImport -and $chkImport.Checked -and -not (Test-Path (Join-Path $txtImport.Text 'config.toml'))) {
      [Windows.Forms.MessageBox]::Show($form, "That folder doesn't hold a YSSLabs setup (no config.toml in it).", $form.Text, 'OK', 'Warning') | Out-Null
      return
    }
    Show-Page 1
  } elseif ($script:page -eq 1) { Start-Install }
})

# ---------------------------------------------------------------- running install.ps1
$script:proc = $null; $script:t0 = $null; $script:restartWhy = ''; $script:done = $false; $script:errMsg = ''
$script:pos = @{ out = 0L; err = 0L }; $script:carry = @{ out = ''; err = '' }
$script:spinAt = 0
$tag = [guid]::NewGuid().ToString('N').Substring(0, 8)
$outFile = Join-Path $env:TEMP "yss-setup-$tag.out.txt"
$errFile = Join-Path $env:TEMP "yss-setup-$tag.err.txt"
$GLYPHS = @{ pending = @([char]0x25CB, $Pal.faint); ok = @([char]0x2714, $Pal.ok); skip = @([char]0x2013, $Pal.faint); warn = @('!', $Pal.warn)
             fail = @([char]0x2716, $Pal.danger); wait = @([char]0x21BB, $Pal.warn) }
$SPIN = @([char]0x25D0, [char]0x25D3, [char]0x25D1, [char]0x25D2)

function Set-Row([string]$id, [string]$state, [string]$text) {
  if (-not $rows.ContainsKey($id)) { return }
  $r = $rows[$id]; $r.state = $state
  if ($state -eq 'run') { $r.glyph.ForeColor = $Pal.accent; $r.text.ForeColor = $Pal.ink }
  else { $g = $GLYPHS[$state]; if (-not $g) { $g = $GLYPHS.pending }; $r.glyph.Text = [string]$g[0]; $r.glyph.ForeColor = $g[1]
         $r.text.ForeColor = $(if ($state -eq 'skip') { $Pal.muted } else { $Pal.ink }) }
  if ($text) { $r.detail.Text = $text; $nowLbl.Text = $text }
  $finished = @($rows.Values | Where-Object { $_.state -notin 'pending', 'run' }).Count
  $barFill.Width = [int](690 * $finished / [Math]::Max(1, $rows.Count))
}

function Add-Log([string]$line) {
  $logBox.AppendText($line + "`r`n")
  if ($line.Trim()) { $nowLbl.Text = $line.Trim() }
}

function Read-New([string]$path, [string]$key) {
  if (-not (Test-Path $path)) { return }
  $fs = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite')
  try {
    if ($fs.Length -le $script:pos[$key]) { return }
    [void]$fs.Seek($script:pos[$key], 'Begin')
    $buf = New-Object byte[] ($fs.Length - $script:pos[$key])
    $n = $fs.Read($buf, 0, $buf.Length)
    $script:pos[$key] += $n
    $text = $script:carry[$key] + [Text.Encoding]::UTF8.GetString($buf, 0, $n)
  } finally { $fs.Close() }
  $lines = @($text -split "`r?`n")
  $script:carry[$key] = $lines[-1]
  if ($lines.Count -lt 2) { return }
  foreach ($line in $lines[0..($lines.Count - 2)]) {
    if ($line -match '^##step (\S+) (\S+) ?(.*)$') { Set-Row $Matches[1] $Matches[2] $Matches[3]; $logBox.AppendText("$($Matches[3])`r`n") }
    elseif ($line -match '^##restart ?(.*)$') { $script:restartWhy = $Matches[1] }
    elseif ($line -eq '##done') { $script:done = $true }
    elseif ($line -match '^##error (.*)$') { $script:errMsg = $Matches[1]; $logBox.AppendText("error: $($Matches[1])`r`n") }
    else { Add-Log $line }
  }
}

function Start-Install {
  $a = @('-NoProfile', '-ExecutionPolicy', 'RemoteSigned', '-File', "`"$installer`"", '-Gui')
  if ($resumeState) {
    $a += '-Resume'; if ($FromApp) { $a += '-NoOpen' }
    $left = @($resumeState.todo.PSObject.Properties | Where-Object { $_.Value } | ForEach-Object { if ($_.Name -eq 'software') { "$($_.Value)" -split ',' } else { $_.Name } })
    Set-Steps @((@('docker') + $EXTRA_ORDER + @('wsb', 'open')) | Where-Object { $left -contains $_ })
  }
  else {
    if ($rbKeep) { $a += '-DataMode'; $a += $(if ($rbKeep.Checked) { 'Keep' } elseif ($rbCopy.Checked) { 'Copy' } else { 'Fresh' }) }
    else { $a += '-DataMode'; $a += 'Fresh' }
    if ($chkImport -and $chkImport.Checked -and $txtImport.Text) { $a += '-Import'; $a += "`"$($txtImport.Text)`"" }
    $a += '-Docker'; $a += $(if ($chkDocker.Checked) { 'Yes' } else { 'No' })
    $chosen = @($EXTRA_ORDER | Where-Object { Test-Chosen $_ })
    $a += '-Software'; $a += $(if ($chosen) { $chosen -join ',' } else { 'None' })
    Set-Steps (@('program', 'data', 'icons', 'apps', 'docker') + $chosen + @('wsb', 'open'))
    $a += '-WindowsSandbox'; $a += $(if ($chkWsb.Checked -and -not $info.wsb_on) { 'Yes' } else { 'No' })
    if (-not $chkIcons.Checked) { $a += '-NoShortcuts' }
    if (-not $chkOpen.Checked) { $a += '-NoOpen' }
  }
  if ($env:YSS_INSTALL_ROOT) { $a += '-Root'; $a += "`"$env:YSS_INSTALL_ROOT`"" }
  if ($isTest) { $a += '-Test' }
  if ($info.wsb_on -and $rows.ContainsKey('wsb') -and -not $resumeState) { Set-Row wsb ok 'Already on.' }
  Show-Page 2
  $script:t0 = Get-Date
  $script:proc = Start-Process -FilePath 'powershell.exe' -ArgumentList $a -RedirectStandardOutput $outFile `
    -RedirectStandardError $errFile -NoNewWindow -PassThru -WorkingDirectory ([IO.Path]::GetTempPath())
  $null = $script:proc.Handle  # keeps ExitCode readable after it ends
  $timer.Start()
}

function Show-End([string]$kind) {
  $timer.Stop()
  Show-Page 3
  $elapsed = (Get-Date) - $script:t0
  $took = '{0}:{1:00}' -f [int][Math]::Floor($elapsed.TotalMinutes), $elapsed.Seconds
  switch ($kind) {
    'ok' {
      $subtitle.Text = 'Done'
      $endGlyph.Text = [string][char]0x2714; $endGlyph.ForeColor = $Pal.ok
      $endTitle.Text = "$name is ready"
      $endText.Text = $(if ($resumeState) { "Finished what waited for the restart ($took)." } else { "Took $took." }) +
        $(if (-not $resumeState -and -not $info.update) { " The app's first screen creates your account; Settings -> Server picks which PC runs the AI." } else { '' }) +
        "`n`n" + (Get-Summary)
    }
    'restart' {
      $subtitle.Text = 'A restart finishes the setup'
      $endGlyph.Text = [string][char]0x21BB; $endGlyph.ForeColor = $Pal.warn
      $endTitle.Text = 'Windows needs to restart'
      $endText.Text = "Everything else is done ($took). Windows must restart $($script:restartWhy). After the restart, open $name from its desktop or Start-menu icon (or run Setup again): Setup finishes first, then the app opens. Save your work in other programs first."
      $btnRestartNow.Visible = $true; $btnRestartLater.Visible = $true
      if ($rbAuto.Checked) { $script:left = $countdownFrom; $btnRestartLater.Text = 'Cancel restart'; Update-Countdown; $countdown.Start() }
      else { $btnRestartLater.Text = $(if ($rbLater.Checked) { "OK, I'll restart later" } else { 'Later' }); if ($rbLater.Checked) { $btnRestartNow.Visible = $true } }
    }
    default {
      $subtitle.Text = 'Something went wrong'
      $endGlyph.Text = [string][char]0x2716; $endGlyph.ForeColor = $Pal.danger
      $endTitle.Text = "Setup didn't finish"
      $why = if ($script:errMsg) { $script:errMsg } else { ($logBox.Lines | Where-Object { $_.Trim() } | Select-Object -Last 1) }
      $endText.Text = "$why`n`nNothing of your data was removed. Run Setup again once it's fixed; the details are below."
      $logBox.Parent = $pEnd; $logBox.Location = New-Object Drawing.Point(0, 190); $logBox.Size = New-Object Drawing.Size(690, 150); $logBox.Visible = $true
    }
  }
}

function Get-Summary {
  $out = foreach ($k in $STEPS.Keys) {
    $r = $rows[$k]; $g = $GLYPHS[$r.state]; if (-not $g) { $g = $GLYPHS.pending }
    "$($g[0])  $($STEPS[$k])$(if ($r.detail.Text) { ': ' + $r.detail.Text })"
  }
  $out -join "`n"
}

function Update-Countdown { $endCount.Text = "Restarting in $($script:left) s" }
function Restart-Now {
  $countdown.Stop()
  if ($isTest) { $endCount.Text = '(test) Would restart now.'; $btnRestartNow.Enabled = $false; return }
  & shutdown.exe /r /t 5 /c "YSSLabs Setup is restarting the PC. Afterwards, open YSSLabs from its icon to finish."
  $endCount.Text = 'Restarting ...'
  $btnRestartNow.Enabled = $false; $btnRestartLater.Enabled = $false
}
$countdown = New-Object Windows.Forms.Timer; $countdown.Interval = 1000
$countdown.Add_Tick({ $script:left--; Update-Countdown; if ($script:left -le 0) { Restart-Now } })
$btnRestartNow.Add_Click({ Restart-Now })
$btnRestartLater.Add_Click({
  $countdown.Stop()
  $endCount.ForeColor = $Pal.muted
  $endCount.Font = $Fnt.body
  $endCount.Text = "OK. After your next restart, open $name from its icon: Setup finishes first."
  $btnRestartNow.Visible = $false; $btnRestartLater.Visible = $false
})

$timer = New-Object Windows.Forms.Timer; $timer.Interval = 200
$timer.Add_Tick({
  Read-New $outFile 'out'; Read-New $errFile 'err'
  $e = (Get-Date) - $script:t0
  $timeLbl.Text = '{0}:{1:00}' -f [int][Math]::Floor($e.TotalMinutes), $e.Seconds
  $script:spinAt = ($script:spinAt + 1) % $SPIN.Count
  foreach ($r in $rows.Values) { if ($r.state -eq 'run') { $r.glyph.Text = [string]$SPIN[$script:spinAt] } }
  if ($script:proc.HasExited) {
    Read-New $outFile 'out'; Read-New $errFile 'err'
    foreach ($k in 'out', 'err') { if ($script:carry[$k]) { Add-Log $script:carry[$k]; $script:carry[$k] = '' } }
    $code = $script:proc.ExitCode
    if ($code -eq 3010 -or $script:restartWhy) { Show-End 'restart' }
    elseif ($code -eq 0 -and -not $script:errMsg) { Show-End 'ok' }
    else { foreach ($r in $rows.Values) { if ($r.state -eq 'run') { $r.glyph.Text = [string][char]0x2716; $r.glyph.ForeColor = $Pal.danger; $r.state = 'fail' } }; Show-End 'fail' }
  }
})

$btnCancel.Add_Click({ $form.Close() })
$form.Add_FormClosing({
  param($s, $e)
  if ($script:proc -and -not $script:proc.HasExited) {
    $a = [Windows.Forms.MessageBox]::Show($form, "Setup is still working. Stop it now? What's done so far stays; run Setup again to finish.", $form.Text, 'YesNo', 'Warning')
    if ($a -ne 'Yes') { $e.Cancel = $true; return }
    & taskkill.exe /PID $script:proc.Id /T /F *> $null
  }
  $timer.Stop(); $countdown.Stop()
  foreach ($tmp in $outFile, $errFile) { Remove-Item $tmp -ErrorAction SilentlyContinue }
})

# Started minimised (Inno passes that start setting on to this window too) or from the app's icon: come up
# restored, centred and in front, so the window is never missed. A moment after Shown, when Windows is done
# applying the start setting.
$raise = New-Object Windows.Forms.Timer; $raise.Interval = 150
$raise.Add_Tick({
  $raise.Stop()
  $form.WindowState = 'Minimized'; $form.WindowState = 'Normal'
  $wa = [Windows.Forms.Screen]::PrimaryScreen.WorkingArea
  $form.Location = New-Object Drawing.Point(($wa.X + [Math]::Max(0, ($wa.Width - $form.Width) / 2)), ($wa.Y + [Math]::Max(0, ($wa.Height - $form.Height) / 2)))
  $form.TopMost = $true; $form.Activate(); $form.TopMost = $false
})
$form.Add_Shown({ $raise.Start() })
if ($resumeState) {
  $form.Add_Shown({ Start-Install })
  Show-Page 2
} else {
  Show-Page 0
}
[void]$form.ShowDialog()
