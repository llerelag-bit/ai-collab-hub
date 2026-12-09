# Lance l'application ai-collab-hub en local : http://127.0.0.1:8642
# Utilisation : clic droit > « Exécuter avec PowerShell », ou dans PowerShell : .\start-hub.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# 1. Dépendances Python du Hub (une seule fois)
python -c "import fastapi, sqlmodel, uvicorn" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installation des dépendances Python du Hub..." -ForegroundColor Cyan
    python -m pip install --user -r hub\requirements.txt
}

# 2. Interface React compilée (une seule fois, ou après une mise à jour)
if (-not (Test-Path "hub\frontend\dist\index.html")) {
    Write-Host "Compilation de l'interface..." -ForegroundColor Cyan
    Push-Location hub\frontend
    npm install
    npm run build
    Pop-Location
}

# 3. Démarrage (usage local uniquement : 127.0.0.1)
Write-Host "ai-collab-hub démarre sur http://127.0.0.1:8642 (Ctrl+C pour arrêter)" -ForegroundColor Green
Start-Process "http://127.0.0.1:8642"
python -m uvicorn --factory hub.backend.app:create_app --host 127.0.0.1 --port 8642
