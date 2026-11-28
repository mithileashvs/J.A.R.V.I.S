<#
  make_safe_zip.ps1  -  build a zip of the project that is safe to share.

  What it does
    1. Takes ONLY files committed to git on the chosen branch (git archive). Untracked files such as
       .env, databases, logs, recordings, venv, build output are never included.
    2. Removes anything sensitive-looking that might have been committed by mistake.
    3. Scans the result: (a) key/secret patterns, (b) the REAL values from your own .env.
       Output shows FILE NAMES and variable NAMES only - never a secret value.
    4. Writes the zip to your Desktop. If the scan reports a problem, DO NOT share the zip.

  Usage (PowerShell, from the project folder):
      cd C:\Users\USER\Desktop\J.A.R.V.I.S
      powershell -ExecutionPolicy Bypass -File .\scripts\make_safe_zip.ps1
      powershell -ExecutionPolicy Bypass -File .\scripts\make_safe_zip.ps1 -Branch fix/voice-audit
#>
param(
    [string]$Branch = "HEAD",
    [string]$OutZip = "$env:USERPROFILE\Desktop\JARVIS-safe-share.zip"
)

$ErrorActionPreference = "Continue"   # native tools (git/tar) are checked via $LASTEXITCODE
$root  = (Get-Location).Path
$tmp   = Join-Path $env:TEMP ("jarvis_share_" + [guid]::NewGuid().ToString("N").Substring(0,8))
$raw   = Join-Path $tmp "raw.zip"
$stage = Join-Path $tmp "stage"
New-Item -ItemType Directory -Path $stage -Force | Out-Null

if (-not (Test-Path (Join-Path $root ".git"))) { throw "Run this from the project folder (no .git found here)." }
$commit = (git rev-parse --short $Branch).Trim()
if ($LASTEXITCODE -ne 0) { throw "Unknown branch/ref: $Branch" }
Write-Host "Branch/ref: $Branch   commit: $commit"

# 1) committed files only
git archive --format=zip -o $raw $Branch
if ($LASTEXITCODE -ne 0) { throw "git archive failed" }
Expand-Archive -Path $raw -DestinationPath $stage -Force

# 2) remove sensitive / bulky files even if they were committed by mistake
$dirNames  = @("venv",".venv","node_modules",".dart_tool",".idea","__pycache__",".pytest_cache",".ruff_cache",
               "logs",".jarvis","voice_debug","backups","attachments","build",".gradle")
$fileGlobs = @(".env",".env.*","*.env","*.db","*.db-wal","*.db-shm","*.sqlite","*.sqlite3","*.pem","*.key","*.pfx","*.p12",
               "*.jks","*.keystore","id_rsa*","id_ed25519*","*.ppk","credentials*","secrets*","secret.*","*.token",
               "key.properties","local.properties","google-services.json","GoogleService-Info.plist",
               "*.bak*","*.log","*.wav","*.webm","*.onnx","*.gguf","*.safetensors","*.pyc")
$removed = @()
Get-ChildItem -Path $stage -Recurse -Directory -Force | Where-Object { $dirNames -contains $_.Name } |
    Sort-Object FullName -Descending | ForEach-Object { $removed += $_.FullName; Remove-Item $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
foreach ($g in $fileGlobs) {
    Get-ChildItem -Path $stage -Recurse -File -Force -Filter $g -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -ne "env.example" -and $_.Name -ne ".env.example" } |
        ForEach-Object { $removed += $_.FullName; Remove-Item $_.FullName -Force -ErrorAction SilentlyContinue }
}
Write-Host ""
Write-Host "Removed from the share copy ($($removed.Count) items):"
$removed | ForEach-Object { "   " + $_.Substring($stage.Length) } | Select-Object -First 60

# 3a) pattern scan (prints file:line only, never the matched text)
$patterns = @(
    'gsk_[A-Za-z0-9]{20,}',                       # Groq
    'AIza[0-9A-Za-z_\-]{30,}',                    # Google / Gemini
    'sk-[A-Za-z0-9]{30,}',                        # OpenAI-style
    'ghp_[A-Za-z0-9]{30,}','github_pat_[A-Za-z0-9_]{30,}',
    'xox[baprs]-[A-Za-z0-9-]{10,}',               # Slack
    'AKIA[0-9A-Z]{16}',                           # AWS access key id
    'BEGIN (RSA |OPENSSH |EC |DSA )?PRIVATE KEY',
    '(?i)(api[_-]?key|secret|token|password|passwd)\s*[=:]\s*[''"][A-Za-z0-9_\-\./+]{16,}[''"]'
)
$problems = 0
$files = Get-ChildItem -Path $stage -Recurse -File -Force
Write-Host ""
Write-Host "Pattern scan (file:line only):"
foreach ($pat in $patterns) {
    $hits = $files | Select-String -Pattern $pat -ErrorAction SilentlyContinue
    foreach ($h in $hits) { "   POSSIBLE SECRET  " + $h.Path.Substring($stage.Length) + ":" + $h.LineNumber; $problems++ }
}
if ($problems -eq 0) { Write-Host "   none found" }

# 3b) check your REAL secret values from .env against every shared file (prints variable NAME + file only)
$envPath = Join-Path $root ".env"
$leaks = 0
if (Test-Path $envPath) {
    Write-Host ""
    Write-Host "Checking your real .env secret values against the share copy (names only):"
    $secretName = '(?i)(KEY|SECRET|TOKEN|PASSWORD|PASS|CREDENTIAL|AUTH)'
    foreach ($line in (Get-Content $envPath)) {
        if ($line -match '^\s*#') { continue }
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') {
            $name = $Matches[1]; $val = $Matches[2].Trim().Trim('"').Trim("'")
        } else { continue }
        if ($name -notmatch $secretName -or $val.Length -lt 8) { continue }
        $hit = $files | Select-String -SimpleMatch -Pattern $val -List -ErrorAction SilentlyContinue
        foreach ($h in $hit) { "   LEAK: value of $name appears in " + $h.Path.Substring($stage.Length); $leaks++ }
    }
    if ($leaks -eq 0) { Write-Host "   no real secret values found in the share copy" }
} else {
    Write-Host "(no .env in this folder to compare against)"
}

# 4) zip with forward slashes (tar.exe ships with Windows 10/11)
if (Test-Path $OutZip) { Remove-Item $OutZip -Force }
tar.exe -a -c -f $OutZip -C $stage .
if ($LASTEXITCODE -ne 0) { throw "tar.exe failed to create the zip" }
$sizeMb = [math]::Round((Get-Item $OutZip).Length / 1MB, 2)
$count  = (Get-ChildItem -Path $stage -Recurse -File -Force).Count
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue

Write-Host ""
Write-Host "Zip: $OutZip   ($sizeMb MB, $count files, commit $commit)"
if ($problems -gt 0 -or $leaks -gt 0) {
    Write-Host "STOP: the scan reported problems above. Do NOT share this zip. Send me only the file names listed." -ForegroundColor Red
} else {
    Write-Host "Scan clean. Safe to share (committed files only; no .env, databases, logs, recordings, models)." -ForegroundColor Green
}
