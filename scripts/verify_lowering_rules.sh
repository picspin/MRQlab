#!/usr/bin/env bash
# Source-bound focused verifier for the lower_sequence profile-rule contracts.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${PYTHON:-/Users/hilbert/work/MRQlab-mainfix/.venv/bin/python}"
export PYTHONPATH="$ROOT/packages/sequence-ir:$ROOT/packages/physics:$ROOT/packages/recon:$ROOT/packages/mrqlab_experiment:$ROOT/services/api:$ROOT/services/local_agent${PYTHONPATH:+:$PYTHONPATH}"

exec "$PYTHON" -m pytest -q -p no:cacheprovider \
  "$ROOT/tests/experiment/test_lowering_rule_verification.py" \
  "$ROOT/tests/experiment/test_sequence_lowering.py" \
  "$ROOT/tests/experiment/test_logical_ir_extent_contract.py" \
  "$ROOT/tests/experiment/test_executable_sequence_contract.py" \
  "$ROOT/tests/experiment/test_export_ir.py" \
  "$ROOT/tests/experiment/test_export_ir_layout_contract.py" \
  "$ROOT/tests/experiment/test_strict_numeric_contracts.py" \
  "$ROOT/tests/experiment/test_sequence_family_e2e.py"
