# Runs every quality gate: backend lint, format check, strict type check and tests; frontend
# type check, tests and build. CI (.github/workflows/check.yml) runs the same steps.
# Native tools (uv, npm) write progress to stderr; Windows PowerShell 5.1 would treat that as
# a terminating error under 'Stop'. Failures are detected through $LASTEXITCODE instead.
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'env.ps1')
Push-Location (Join-Path $PSScriptRoot '..\..\backend')
try {
    uv run ruff check src tests
    if ($LASTEXITCODE) { throw 'ruff check failed' }
    uv run ruff format --check src tests
    if ($LASTEXITCODE) { throw 'ruff format check failed' }
    uv run mypy
    if ($LASTEXITCODE) { throw 'mypy failed' }
    uv run pytest -q
    if ($LASTEXITCODE) { throw 'tests failed' }
} finally {
    Pop-Location
}
Push-Location (Join-Path $PSScriptRoot '..\..\frontend')
try {
    npm run typecheck
    if ($LASTEXITCODE) { throw 'frontend type check failed' }
    npm test
    if ($LASTEXITCODE) { throw 'frontend tests failed' }
    npm run build
    if ($LASTEXITCODE) { throw 'frontend build failed' }
} finally {
    Pop-Location
}
Write-Host 'All checks passed.' -ForegroundColor Green
