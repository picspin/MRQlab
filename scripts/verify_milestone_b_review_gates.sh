#!/usr/bin/env bash
# Independent static gates for the Milestone B review findings.
# This script parses repository metadata only; it imports no protected IR code.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

"${MRQLAB_PYTHON:-/Users/hilbert/work/MRQlab-mainfix/.venv/bin/python}" -I - <<'PY'
from pathlib import Path
import subprocess
import tomllib

root = Path.cwd()
project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
dev = project["project"]["optional-dependencies"]["dev"]
errors = []

if "hypothesis==6.170.17" not in dev:
    errors.append("dev dependencies must pin hypothesis==6.170.17")
if "packaging>=23" not in dev:
    errors.append("dev dependencies must retain packaging>=23")

tracked_workspace = subprocess.check_output(
    ["git", "ls-files", ".pi/workspace"], cwd=root, text=True
).splitlines()
if tracked_workspace:
    errors.append(
        ".pi/workspace is local handoff data and must not be tracked: "
        + ", ".join(tracked_workspace)
    )
ignore_rules = (root / ".gitignore").read_text(encoding="utf-8").splitlines()
if ".pi/workspace/" not in ignore_rules:
    errors.append(".gitignore must isolate .pi/workspace/")

if errors:
    raise SystemExit("\n".join(errors))
PY
