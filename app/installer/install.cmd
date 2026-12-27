@echo off
rem Runs inside the IExpress build of "YSSVirus Assistant Setup.exe" (only when Inno Setup isn't installed on the
rem build PC; see README): opens the Setup window. Its console starts minimised, never hidden.
rem For the old console setup instead: powershell -ExecutionPolicy RemoteSigned -File install.ps1
start "" /wait /min "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0setup-gui.ps1"
exit /b 0
