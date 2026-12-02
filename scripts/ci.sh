#!/usr/bin/env bash
# Local CI: install bench-run[dev] with uv and run pytest for one or more Python versions.
# Usage:
#   scripts/ci.sh                 # 3.11 and 3.13 (same as the GitHub Actions matrix)
#   scripts/ci.sh 3.13            # one version
#   BENCH_RUN_CI_PYTHON="3.11 3.13" scripts/ci.sh
#   BENCH_RUN_CI_FRESH=1 scripts/ci.sh   # recreate venvs
# Requires uv on PATH. This script does not install uv.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT"

usage() {
  cat <<'EOF'
Usage: scripts/ci.sh [PYTHON_VERSION ...]

Run the test suite in throwaway uv venvs (under .ci-venvs/) for each Python
version. Defaults to 3.11 and 3.13, matching .github/workflows/ci.yml.

Options / environment:
  PYTHON_VERSION...          e.g. 3.13 or 3.11 3.13 (overrides the default)
  BENCH_RUN_CI_PYTHON        Space- or comma-separated versions if no args
  BENCH_RUN_CI_VENV_DIR      Venv parent directory (default: .ci-venvs)
  BENCH_RUN_CI_FRESH=1       Delete and recreate each venv before install
  -h, --help                 Show this help

uv is required and will not be installed automatically. If it is missing:
  curl -LsSf https://astral.sh/uv/install.sh | sh
  # or: pip install --user uv
  # docs: https://docs.astral.sh/uv/getting-started/installation/
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

if ! command -v uv >/dev/null 2>&1; then
  cat >&2 <<'EOF'
error: uv is not installed or not on PATH.

This script will not install it for you. User-level install (no sudo):
  curl -LsSf https://astral.sh/uv/install.sh | sh
  # or: pip install --user uv
  # docs: https://docs.astral.sh/uv/getting-started/installation/

Reopen the terminal so `uv` is on PATH, then re-run scripts/ci.sh.
EOF
  exit 127
fi

split_versions() {
  # stdin or args: commas/spaces -> words
  local raw="$1"
  raw="${raw//,/ }"
  # shellcheck disable=SC2086
  set -- $raw
  printf '%s
' "$@"
}

versions=()
if [[ "$#" -gt 0 ]]; then
  versions=("$@")
elif [[ -n "${BENCH_RUN_CI_PYTHON:-}" ]]; then
  while IFS= read -r v; do
    [[ -n "$v" ]] && versions+=("$v")
  done < <(split_versions "$BENCH_RUN_CI_PYTHON")
else
  versions=(3.11 3.13)
fi

if [[ "${#versions[@]}" -eq 0 ]]; then
  echo "error: no Python versions to run" >&2
  exit 2
fi

VENV_ROOT="${BENCH_RUN_CI_VENV_DIR:-$ROOT/.ci-venvs}"
export UV_LINK_MODE="${UV_LINK_MODE:-copy}"

# Avoid `set -e` aborting the matrix mid-loop.
run_one() {
  # Do not rely on `set -e` here: this function is called from `if run_one`.
  local ver="$1"
  local venv="$VENV_ROOT/py$ver"
  echo "======== Python ${ver} ========"
  if ! uv python install "$ver"; then
    echo "error: could not install Python ${ver} with uv" >&2
    return 1
  fi
  if [[ "${BENCH_RUN_CI_FRESH:-}" == "1" && -d "$venv" ]]; then
    rm -rf "$venv" || return 1
  fi
  if [[ ! -d "$venv" ]]; then
    uv venv "$venv" --python "$ver" || return 1
  fi
  uv pip install --python "$venv" -e ".[dev]" || return 1
  # --no-project: do not create or replace the repo .venv
  uv run --no-project --python "$venv" python -m pytest -q --tb=short || return 1
  return 0
}

passed=()
failed=()
for ver in "${versions[@]}"; do
  if run_one "$ver"; then
    passed+=("$ver")
    echo "Python ${ver}: PASS"
  else
    failed+=("$ver")
    echo "Python ${ver}: FAIL"
  fi
  echo
done

echo "-------- summary --------"
if [[ "${#passed[@]}" -gt 0 ]]; then
  echo "passed: ${passed[*]}"
else
  echo "passed: (none)"
fi
if [[ "${#failed[@]}" -gt 0 ]]; then
  echo "failed: ${failed[*]}"
  exit 1
fi
echo "failed: (none)"
exit 0
