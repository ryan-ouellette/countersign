<#
  Runs the pipeline end to end: load FEC data -> dbt build (models + tests) ->
  MetricFlow validation -> export the marts for Power BI Desktop -> profile -> organization settings -> Service scan -> tenant capture -> Service rules -> Power BI model files -> catalog -> warehouse reads -> lineage -> governance check -> sign-off ledger check -> commit identity -> unit tests ->
  AI safety checks (these two with CI=true and COUNTERSIGN_OFFLINE=1, as in CI) -> AI exposure report. Stops at the first failure.

  The ledger check stops the run on a broken chain, an invalid entry or an altered or missing snapshot
  (--strict-ledger, the same as CI). Items edited since signing are only a warning; add -Strict to make
  them a failure too.

      powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1               # 2024 cycle
      powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -Cycle 2026 -Force
      powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad -Strict
#>
param(
    [int]$Cycle = 2024,
    [switch]$Force,        # download the FEC files again even if they are already in data\raw
    [switch]$SkipLoad,     # reuse what is already loaded in data\fec.duckdb
    [switch]$Strict        # also fail on an item edited since signing (a broken chain always fails)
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
Invoke-Step "Export the marts to Parquet for Power BI Desktop (data/powerbi, git-ignored)" { & $venvPython scripts\export_marts.py }

Invoke-Step "Profile the fact table" { & $venvPython scripts\profile_data.py }
Invoke-Step "Organization settings (every key present and valid)" { & $venvPython scripts\check_settings.py }
Invoke-Step "Power BI Service scan (read only; the adapter in organization.yml)" { & $venvPython scripts\scan_service.py --if-configured }
Invoke-Step "Tenant capture (read only; the adapter in organization.yml)" { & $venvPython scripts\scan_service.py --tenant --if-configured }
Invoke-Step "Activity capture (read only; counts only, never people; the adapter in organization.yml)" { & $venvPython scripts\scan_service.py --activity --if-configured }
Invoke-Step "Service rules on the latest scan (findings on the made-up tenant are expected; a different result fails)" { & $venvPython scripts\scan_service.py --rules --if-configured --expect-fixture }
Invoke-Step "Power BI model files (read only, no network; allow-listed files only, never .pbi/)" { & $venvPython scripts\scan_model.py --read --if-configured }
Invoke-Step "Power BI model checks (findings on the made-up model are expected; a different result fails)" { & $venvPython scripts\scan_model.py --checks --if-configured --expect-fixture }
Invoke-Step "Governance catalog read (read only, no network; the adapter in organization.yml)" { & $venvPython scripts\scan_catalog.py --read --if-configured }
Invoke-Step "Catalog checks (findings on the made-up catalog are expected; a different result fails)" { & $venvPython scripts\scan_catalog.py --checks --if-configured --expect-fixture }
Invoke-Step "Warehouse reads (recorded, made-up answers; no network)" { & $venvPython scripts\scan_warehouse.py --read --if-configured }
Invoke-Step "Lineage (each Power BI table back to its source; files only; a different result for the demo models fails)" { & $venvPython scripts\scan_lineage.py --checks --if-configured --expect-fixture }
Invoke-Step "Lineage picture (docs/lineage/fec_lineage.svg matches a fresh one; writes nothing)" { & $venvPython scripts\scan_lineage.py --svg FEC --check }
Invoke-Step "AI drafting for Power BI items (dry run: counts only, nothing is sent)" { & $venvPython scripts\draft_model.py draft --dry-run --if-configured }
Invoke-Step "Governance check (rubric as code)" { & $venvPython scripts\check_governance.py }
$verifyArgs = @("scripts\sign.py", "verify")
if ($Strict) { $verifyArgs += "--strict" } else { $verifyArgs += "--strict-ledger" }
Invoke-Step "Sign-off ledger (chain intact, nothing edited since signing)" { & $venvPython @verifyArgs }
Invoke-Step "Sign-off ledger is append-only (every committed version, and the working file)" { & $venvPython scripts\sign.py check-append }
Invoke-Step "Commit identity (every commit carries a listed signer's email)" { & $venvPython scripts\check_commit_identity.py --history }
# The unit tests and safety checks run as CI runs them (GitHub sets CI=true; the workflow sets COUNTERSIGN_OFFLINE=1),
# so a test that only passes on a laptop fails here first. Both variables are put back afterwards.
$savedCi, $savedOffline = $env:CI, $env:COUNTERSIGN_OFFLINE
$env:CI = "true"; $env:COUNTERSIGN_OFFLINE = "1"
try {
    Invoke-Step "Unit tests (ledger, fingerprints, signing; as in CI)" { & $venvPython -m unittest discover -s tests -t . }
    Invoke-Step "AI safety checks (planted sensitive data must never reach a model or agent; as in CI)" { & $venvPython scripts\check_ai_safety.py }
}
finally { $env:CI = $savedCi; $env:COUNTERSIGN_OFFLINE = $savedOffline }
Invoke-Step "AI exposure report (what AI has been shown, from the audit log)" { & $venvPython scripts\ai_exposure_report.py }

Write-Host "`nPipeline finished. Try a query from the fec_semantic folder:" -ForegroundColor Green
Write-Host "    mf query --metrics total_independent_expenditures --group-by metric_time__month"
