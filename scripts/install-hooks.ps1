# Point this clone at scripts/hooks (local git config, not committed).
# Skip the hook later with: git push --no-verify
$ErrorActionPreference = "Stop"

if ($PSScriptRoot) {
    $Root = Split-Path -Parent $PSScriptRoot
} else {
    $Root = Resolve-Path (Join-Path $PWD "..")
}
Set-Location $Root

git rev-parse --is-inside-work-tree | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Error "error: not inside a git work tree"
    exit 1
}

git config core.hooksPath scripts/hooks
if ($LASTEXITCODE -ne 0) {
    Write-Error "error: git config core.hooksPath failed (exit $LASTEXITCODE)"
    exit $LASTEXITCODE
}

Write-Host "Installed local hooks: git config core.hooksPath scripts/hooks"
Write-Host "  default pre-push: Python 3.13 only"
Write-Host "  full matrix:      `$env:BENCH_RUN_CI_MATRIX=1; git push"
Write-Host "  skip once:        git push --no-verify"
