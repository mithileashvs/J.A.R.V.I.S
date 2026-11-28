# scripts/check_all.ps1 - Complete test and verification suite runner
$ErrorActionPreference = "Stop"

$pythonExe = if (Test-Path ".\venv\Scripts\python.exe") { ".\venv\Scripts\python.exe" } else { "python" }

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "1. Running J.A.R.V.I.S. System Doctor..." -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
& $pythonExe scripts/doctor.py
if ($LASTEXITCODE -ne 0) {
    Write-Error "Doctor checks failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "2. Running HUD Chat & WebSocket Regression Tests..." -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
& $pythonExe -m pytest tests/unit/test_hud_chat_regression.py -q
if ($LASTEXITCODE -ne 0) {
    Write-Error "HUD chat regression tests failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "3. Running Audit Reproducibility Probes..." -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
& $pythonExe audit_scripts/run_probes.py
if ($LASTEXITCODE -ne 0) {
    Write-Error "Audit probes failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "4. Running Golden Characterization Suite..." -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
& $pythonExe -m pytest tests/golden/ -q
if ($LASTEXITCODE -ne 0) {
    Write-Error "Golden suite failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "5. Running Flutter Companion Unit & Widget Tests..." -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Push-Location android_companion
try {
    flutter test
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Flutter tests failed with exit code $LASTEXITCODE"
        exit $LASTEXITCODE
    }
} finally {
    Pop-Location
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "6. Running Full Pytest Suite (excluding golden)..." -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
& $pythonExe -m pytest -q --ignore=tests/golden
if ($LASTEXITCODE -ne 0) {
    Write-Error "Pytest suite failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

$commit = (git rev-parse --short HEAD).Trim()
$dateStr = (Get-Date -Format "yyyy-MM-dd HH:mm:ss")
Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "ALL CHECKS PASSED: Date=$dateStr, Commit=$commit" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
