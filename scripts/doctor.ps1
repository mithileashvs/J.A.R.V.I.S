# scripts/doctor.ps1 - PowerShell entrypoint for J.A.R.V.I.S. Doctor
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$ProjectRoot = Split-Path -Parent $ScriptDir
Set-Location $ProjectRoot

$VenvPython = Join-Path $ProjectRoot "venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    $VenvPython = "python"
}

Write-Host "Running J.A.R.V.I.S. System Doctor..." -ForegroundColor Cyan
& $VenvPython (Join-Path $ScriptDir "doctor.py")
exit $LASTEXITCODE
