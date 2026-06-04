$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $Root '.venv\Scripts\python.exe'

if (-not (Test-Path $VenvPython)) {
  Write-Host 'Virtual environment not found. Creating .venv...'
  py -3 -m venv (Join-Path $Root '.venv')
}

& $VenvPython -m pip install -r (Join-Path $Root 'backend\requirements.txt')
& $VenvPython -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8010 --app-dir (Join-Path $Root 'backend')
