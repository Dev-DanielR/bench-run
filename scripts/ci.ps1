# Local CI: install bench-run[dev] with uv and run pytest for one or more Python versions.
# Usage (Windows PowerShell 5.1 or PowerShell 7+):
#   ./scripts/ci.ps1
#   ./scripts/ci.ps1 3.13
#   ./scripts/ci.ps1 3.11 3.13
#   $env:BENCH_RUN_CI_PYTHON = "3.11,3.13"; ./scripts/ci.ps1
#   $env:BENCH_RUN_CI_FRESH = "1"; ./scripts/ci.ps1
# Requires uv on PATH. This script does not install uv.
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PythonVersion,
    [switch]$Fresh
)

$ErrorActionPreference = "Stop"
# Native commands (uv, pytest) do not throw in Windows PowerShell 5.1; check $LASTEXITCODE.

if ($PSScriptRoot) {
    $Root = Split-Path -Parent $PSScriptRoot
} else {
    $Root = Resolve-Path (Join-Path $PWD "..")
}
Set-Location $Root

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    $msg = @"
error: uv is not installed or not on PATH.

This script will not install it for you. User-level install (no admin):
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  # or: pip install --user uv
  # docs: https://docs.astral.sh/uv/getting-started/installation/

Reopen the terminal so uv is on PATH, then re-run scripts/ci.ps1.
"@
    [Console]::Error.WriteLine($msg)
    exit 127
}

function Get-VersionList {
    param([string[]]$FromArgs)
    $list = @()
    if ($FromArgs -and $FromArgs.Count -gt 0) {
        foreach ($item in $FromArgs) {
            if ($null -eq $item) { continue }
            $list += ($item -split '[,\s]+' | Where-Object { $_ -ne "" })
        }
    } elseif ($env:BENCH_RUN_CI_PYTHON) {
        $list += ($env:BENCH_RUN_CI_PYTHON -split '[,\s]+' | Where-Object { $_ -ne "" })
    } else {
        $list = @("3.11", "3.13")
    }
    return @($list)
}

$versions = @(Get-VersionList -FromArgs $PythonVersion)
if ($versions.Count -eq 0) {
    Write-Error "error: no Python versions to run"
    exit 2
}

if ($env:BENCH_RUN_CI_VENV_DIR) {
    $VenvRoot = $env:BENCH_RUN_CI_VENV_DIR
} else {
    $VenvRoot = Join-Path $Root ".ci-venvs"
}

if (-not $env:UV_LINK_MODE) {
    $env:UV_LINK_MODE = "copy"
}

$fresh = $Fresh -or ($env:BENCH_RUN_CI_FRESH -eq "1")

$passed = New-Object System.Collections.Generic.List[string]
$failed = New-Object System.Collections.Generic.List[string]

function Invoke-Uv {
    param([Parameter(Mandatory = $true)][string[]]$UvArgs)
    & uv @UvArgs
    if ($LASTEXITCODE -ne 0) {
        throw "uv $($UvArgs -join ' ') failed (exit $LASTEXITCODE)"
    }
}

foreach ($ver in $versions) {
    Write-Host "======== Python $ver ========"
    try {
        Invoke-Uv -UvArgs @("python", "install", $ver)
        $venv = Join-Path $VenvRoot "py$ver"
        if ($fresh -and (Test-Path -LiteralPath $venv)) {
            Remove-Item -LiteralPath $venv -Recurse -Force
        }
        if (-not (Test-Path -LiteralPath $venv)) {
            Invoke-Uv -UvArgs @("venv", $venv, "--python", $ver)
        }
        Invoke-Uv -UvArgs @("pip", "install", "--python", $venv, "-e", ".[dev]")
        # --no-project: do not create or replace the repo .venv
        Invoke-Uv -UvArgs @("run", "--no-project", "--python", $venv, "python", "-m", "pytest", "-q", "--tb=short")
        $passed.Add($ver) | Out-Null
        Write-Host "Python ${ver}: PASS"
    } catch {
        $failed.Add($ver) | Out-Null
        Write-Host "Python ${ver}: FAIL - $($_.Exception.Message)"
    }
    Write-Host ""
}

Write-Host "-------- summary --------"
if ($passed.Count -gt 0) {
    Write-Host ("passed: " + ($passed -join " "))
} else {
    Write-Host "passed: (none)"
}
if ($failed.Count -gt 0) {
    Write-Host ("failed: " + ($failed -join " "))
    exit 1
}
Write-Host "failed: (none)"
exit 0
