<#
  Starts the Countersign review app on this machine only.

      powershell -ExecutionPolicy Bypass -File .\run_app.ps1

  Then open http://127.0.0.1:8501. Press Ctrl+C here to stop it.

  The settings below are also in .streamlit/config.toml. They are passed again as flags because flags
  override any personal ~/.streamlit/config.toml: the app listens on 127.0.0.1 only (not reachable from
  other devices on your network), runs headless, sends no usage statistics to Streamlit, and hides
  Streamlit's Deploy button (the app is never published).
  scripts/check_ai_safety.py fails if these flags are removed.
#>
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$env:PYTHONUTF8 = "1"

$streamlit = Join-Path $PSScriptRoot ".venv\Scripts\streamlit.exe"
if (-not (Test-Path $streamlit)) { throw "Streamlit is not installed in .venv. Run setup.ps1 first." }

Write-Host "Countersign review app: open http://127.0.0.1:8501 (Ctrl+C to stop)" -ForegroundColor Cyan
& $streamlit run scripts\review_app\app.py --server.address 127.0.0.1 --server.port 8501 --browser.gatherUsageStats false --server.headless true --client.toolbarMode minimal
