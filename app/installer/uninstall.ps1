# Uninstalls YSSLabs (Apps & features → Uninstall). Removes the program, its icons and its
# Apps & features entry. Your data (settings, chats, accounts, logs, engine, models) is kept: the
# folder is shown at the end, so you can delete it yourself if you really want to.
$ErrorActionPreference = 'Continue'
$name = 'YSSLabs'
$prog = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $prog 'python\python.exe'
$ai = Join-Path $prog 'app\aictl.py'
$data = (& $py $ai where 2>$null | Select-String '^Data:\s+(.+)$').Matches.Groups[1].Value

Add-Type -AssemblyName PresentationFramework
$ok = [Windows.MessageBox]::Show("Uninstall $name?`n`nYour chats, settings and models are kept.", "$name", 'OKCancel', 'Question')
if ($ok -ne 'OK') { exit 1 }

& $py $ai stop *> $null
foreach ($folder in 'Desktop', 'Programs') {
  $d = [Environment]::GetFolderPath($folder)
  foreach ($lnk in "$name.lnk", "Stop $name.lnk", 'YSSVirus Assistant.lnk', 'Stop YSSVirus Assistant.lnk') { Remove-Item (Join-Path $d $lnk) -ErrorAction SilentlyContinue }
}
Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\YSSVirusAssistant' -Recurse -ErrorAction SilentlyContinue
# a Setup still waiting for a restart has nothing left to finish
if ($data) { Remove-Item (Join-Path $data '.run\setup-resume.json') -ErrorAction SilentlyContinue }
# The program folder, right here: PowerShell has already read this script, and nothing in the folder runs any more.
Set-Location $env:TEMP
$left = ''
for ($i = 0; $i -lt 5 -and (Test-Path $prog); $i++) {
  try { Remove-Item $prog -Recurse -Force -ErrorAction Stop } catch { $left = $_.Exception.Message; Start-Sleep -Seconds 1 }
}
if (Test-Path $prog) {
  [Windows.MessageBox]::Show("$name is uninstalled, but some program files were still in use and stayed in:`n$prog`n`n" +
    "Delete that folder after a restart. Your data is still in:`n$data`n`n($left)", "$name") | Out-Null
} else {
  [Windows.MessageBox]::Show("$name is uninstalled.`n`nYour data is still in:`n$data", "$name") | Out-Null
}
