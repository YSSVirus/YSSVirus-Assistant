# Windows launcher for local-ai. Examples:
#   .\ai.ps1 doctor        .\ai.ps1 pull        .\ai.ps1 start cli -p code
#   .\ai.ps1 start web     .\ai.ps1 start app   .\ai.ps1 stop
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) { Write-Error "Python 3.11+ is needed: winget install Python.Python.3.12"; exit 1 }
& $py.Source (Join-Path $PSScriptRoot "aictl.py") @args
exit $LASTEXITCODE
