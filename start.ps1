# Lance tout le projet : diagnostic, API (port 8000) et interface web (port 5173).
#   .\start.ps1
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $root "backend\venv\Scripts\python.exe"
if (-not (Test-Path $py)) { Write-Host "venv introuvable : cd backend; python -m venv venv; .\venv\Scripts\pip install -r requirements.txt"; exit 1 }

& $py (Join-Path $root "backend\doctor.py")
if ($LASTEXITCODE -ne 0) { Write-Host "Corrigez les points KO ci-dessus puis relancez .\start.ps1"; exit 1 }

if (-not (Test-Path (Join-Path $root "frontend\node_modules"))) { Push-Location (Join-Path $root "frontend"); npm install; Pop-Location }

Start-Process powershell -ArgumentList "-NoExit","-Command","cd '$root\backend'; & '$py' -m uvicorn main:app --port 8000"
Start-Process powershell -ArgumentList "-NoExit","-Command","cd '$root\frontend'; npm run dev"
Start-Sleep -Seconds 4
Start-Process "http://localhost:5173"
Write-Host "API : http://localhost:8000/docs   |   Interface : http://localhost:5173"
