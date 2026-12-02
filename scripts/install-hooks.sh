#!/usr/bin/env bash
# Point this clone at scripts/hooks (local git config, not committed).
# Skip the hook later with: git push --no-verify
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT"

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "error: not inside a git work tree" >&2
  exit 1
fi

chmod +x scripts/ci.sh scripts/pre-push scripts/hooks/pre-push scripts/install-hooks.sh
git config core.hooksPath scripts/hooks

echo "Installed local hooks: git config core.hooksPath scripts/hooks"
echo "  default pre-push: Python 3.13 only"
echo "  full matrix:      BENCH_RUN_CI_MATRIX=1 git push"
echo "  skip once:        git push --no-verify"
