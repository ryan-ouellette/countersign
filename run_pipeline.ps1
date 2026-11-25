<#
  Runs the pipeline end to end: load FEC data -> dbt build (models + tests) ->
  MetricFlow validation -> governance check -> profile. Stops at the first failure.

      powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1               # 2024 cycle
      powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -Cycle 2026 -Force
#>
param(
    [int]$Cycle = 2024,
    [switch]$Force,        # download the FEC files again even if they are already in data\raw
    [switch]$SkipLoad      # reuse what is already loaded in data\fec.duckdb
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$env:PYTHONUTF8 = "1"   # dbt and MetricFlow print symbols the default Windows code page can't show

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) { throw "No .venv found. Run setup.ps1 first." }
$env:Path = (Join-Path $PSScriptRoot ".venv\Scripts") + ";" + $env:Path   # so dbt and mf resolve

function Invoke-Step([string]$Description, [scriptblock]$Command) {
    Write-Host "`n> $Description" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "Step failed: $Description (exit code $LASTEXITCODE)" }
}

if (-not $SkipLoad) {
    $loadArgs = @("scripts\load_fec.py", "--cycle", $Cycle)
    if ($Force) { $loadArgs += "--force" }
    Invoke-Step "Load FEC files (independent expenditures, candidates, committees), $Cycle cycle" { & $venvPython @loadArgs }
}

Push-Location ".\fec_semantic"
try {
    Invoke-Step "Build models and run data tests (dbt build)" { dbt build }
    Invoke-Step "Validate the semantic layer (mf validate-configs)" { mf validate-configs }
}
finally { Pop-Location }

Invoke-Step "Profile the fact table" { & $venvPython scripts\profile_data.py }
Invoke-Step "Governance check (rubric as code)" { & $venvPython scripts\check_governance.py }

Write-Host "`nPipeline finished. Try a query from the fec_semantic folder:" -ForegroundColor Green
Write-Host "    mf query --metrics total_independent_expenditures --group-by metric_time__month"
