# Continuous integration

Local-first test runs for Linux, WSL, and Windows. The same commands appear in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) if you ever enable GitHub-hosted runners. There is no required cloud runner.

The test extra is **`dev`** (`pip`/`uv` install `-e ".[dev]"`). That extra already includes pytest and the optional figures, coordinator, and MCP dependencies.

## Prerequisites: `uv`

Both scripts use [uv](https://docs.astral.sh/uv/) to fetch Python 3.11 and 3.13 and to create throwaway venvs under `.ci-venvs/` (gitignored). They will **not** install `uv` for you.

Linux / WSL:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Or `pip install --user uv`. See [uv's install guide](https://docs.astral.sh/uv/getting-started/installation/). Reopen the terminal so `uv` is on `PATH`.

## Scripts (recommended)

From the repo root, after `uv` is on `PATH`:

```bash
# WSL or Linux — Python 3.11 and 3.13 (same matrix as the workflow)
scripts/ci.sh

# One version
scripts/ci.sh 3.13
```

```powershell
# Windows (PowerShell 5.1 or 7+)
./scripts/ci.ps1
./scripts/ci.ps1 3.13
```

Environment (both scripts):

| Variable | Effect |
|---|---|
| `BENCH_RUN_CI_PYTHON` | Space- or comma-separated versions if you pass no args (`3.11,3.13`) |
| `BENCH_RUN_CI_VENV_DIR` | Venv parent directory (default `.ci-venvs`) |
| `BENCH_RUN_CI_FRESH=1` | Delete and recreate each venv before install |

Each version is installed with `uv python install`, a venv is created at `.ci-venvs/py<version>`, the project is installed with `uv pip install --python <venv> -e ".[dev]"`, and tests run with `uv run --no-project --python <venv> python -m pytest -q --tb=short` (`--no-project` keeps uv from replacing a repo `.venv`). The script prints a pass/fail summary and exits nonzero if any version failed.

## Pre-push hook

The hook is [`scripts/pre-push`](../scripts/pre-push). Enable it once per clone (this writes **local** git config only, not a commit):

```bash
# WSL or Linux
scripts/install-hooks.sh
```

```powershell
# Windows
./scripts/install-hooks.ps1
```

That runs `git config core.hooksPath scripts/hooks`. The file `scripts/hooks/pre-push` just execs `scripts/pre-push`.

- **Default:** Python **3.13** only, so a push stays fast.
- **Full matrix:** `BENCH_RUN_CI_MATRIX=1 git push` (3.11 and 3.13).
- **Custom versions:** `BENCH_RUN_CI_PYTHON=3.13 git push`.
- **Skip once:** `git push --no-verify`.

On WSL/Linux the hook calls `scripts/ci.sh`. On Git for Windows (`MINGW`/`MSYS`) it calls `scripts/ci.ps1` via `powershell.exe`.

## Running the workflow locally with `act`

[nektos/act](https://github.com/nektos/act) can run `.github/workflows/ci.yml` in Docker from WSL (or Linux). Install Docker in WSL (or Docker Desktop with WSL integration), then [install act](https://nektosact.com/installation/index.html).

```bash
# All jobs act can run
act

# One job name from the workflow
act -j 'test (ubuntu-latest, 3.13)'
```

**Limit:** `act` only runs **Linux** containers. It cannot execute the `windows-latest` legs of the matrix. Use `scripts/ci.ps1` on Windows for that half, and `scripts/ci.sh` or `act` for Linux/WSL.

## GitHub Actions (optional)

The workflow in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs on `push` to `main` and on `pull_request`. It is a 2×2 matrix: `ubuntu-latest` and `windows-latest` × Python 3.11 and 3.13. You do not have to enable or pay for it.

- Public repositories get GitHub-hosted runners at no charge, with no minute cap.
- Private repositories get a monthly allowance of minutes. Windows minutes are billed at **2×**, macOS at **10×** (this workflow does not use macOS).
- Set a **$0 spending limit** in the repo or org billing settings if you want to be sure it can never charge you.
- The same YAML works on a self-hosted runner later if you ever leave GitHub-hosted machines; the local scripts stay the default path.

## Troubleshooting

- **`uv: command not found` / uv missing in PowerShell:** install `uv` as above and reopen the terminal. The scripts refuse to auto-install it.
- **`uv python install 3.11` fails:** check network access; `uv` downloads official CPython builds. The script records that version as failed and continues the rest of the matrix, then exits 1.
- **Line endings:** `.gitattributes` forces LF for `*.sh`, `scripts/pre-push`, and `scripts/hooks/pre-push`, and CRLF on checkout for `*.ps1`. If a hook fails with `$'\r': command not found`, the script was checked out as CRLF; re-checkout after the attributes file is in place, or run `git add --renormalize .`.
