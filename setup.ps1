<#
  One-time setup on Windows. From this folder, in PowerShell, run:

      powershell -ExecutionPolicy Bypass -File .\setup.ps1

  What it does: finds Python 3.10-3.13 (3.12 preferred), creates .venv, installs
  requirements.txt, sets this repo's commit identity from governance/signers.yml (and turns on the
  pre-push hook), then runs `dbt debug` to confirm dbt can reach the DuckDB file. Safe to run again.

  With more than one signer listed in governance/signers.yml, pick who commits from this clone:

      powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Signer <signer ID>
#>
param(
    [string]$Signer        # the signer ID to commit as; needed only when signers.yml lists several
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$env:PYTHONUTF8 = "1"   # dbt and MetricFlow print symbols the default Windows code page can't show

function Invoke-Step([string]$Description, [scriptblock]$Command) {
    Write-Host "`n> $Description" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "Step failed: $Description (exit code $LASTEXITCODE)" }
}

function Find-Python {
    $ErrorActionPreference = "SilentlyContinue"
    if (Get-Command py) {
        foreach ($v in "3.12", "3.13", "3.11", "3.10") {
            $exe = & py "-$v" -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $exe) { return "$exe".Trim() }
        }
    }
    if (Get-Command python) {
        $ver = & python -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($ver -in "3.10", "3.11", "3.12", "3.13") {
            return ("" + (& python -c "import sys; print(sys.executable)")).Trim()
        }
    }
    return $null
}

Write-Host "== Countersign: setup ==" -ForegroundColor Green

$python = Find-Python
if (-not $python) {
    Write-Host @"
Python 3.10-3.13 was not found. Install Python 3.12, then run this script again:
    winget install Python.Python.3.12
or download it from https://www.python.org/downloads/windows/ (tick "Add python.exe to PATH").
"@ -ForegroundColor Yellow
    exit 1
}
Write-Host "Using Python at $python"

if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    Invoke-Step "Create virtual environment (.venv)" { & $python -m venv .venv }
}
$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"

Invoke-Step "Upgrade pip" { & $venvPython -m pip install --upgrade pip --quiet }
Invoke-Step "Install dbt, MetricFlow and DuckDB (a few minutes the first time)" {
    & $venvPython -m pip install -r requirements.txt
}

# Writes only this repo's .git/config: user.name, user.email, user.useConfigOnly and core.hooksPath.
Invoke-Step "Set this repo's commit identity from governance/signers.yml" {
    if ($Signer) { & $venvPython scripts\check_commit_identity.py --configure --signer $Signer }
    else { & $venvPython scripts\check_commit_identity.py --configure }
}

New-Item -ItemType Directory -Force -Path ".\data\raw" | Out-Null

Push-Location ".\fec_semantic"
try {
    Invoke-Step "Check dbt can connect (dbt debug)" { & "$PSScriptRoot\.venv\Scripts\dbt.exe" debug }
}
finally { Pop-Location }

Write-Host @"

Setup complete.

Next:
  1. Activate the environment in each new terminal:
         .\.venv\Scripts\Activate.ps1
     (If Windows blocks it: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned)
  2. Run the whole pipeline for the 2024 cycle:
         powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1
  3. Open metrics_worksheet.md and write your five gold-standard metrics.
"@ -ForegroundColor Green
