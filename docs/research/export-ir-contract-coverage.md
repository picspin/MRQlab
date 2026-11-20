# Export IR boundary contract

Starting anchor: `ec3355f` (`codex/pr67-aligned`), branch
`feat/mini-b-executable-sequence-export`. This is a bounded Milestone B
continuation slice on the export boundary named as not-yet-covered in
[B/C continuation](milestone-bc-continuation.md) ("scanner-specific export").
Teaching/research software only; no scanner waveform execution, no clinical
quality claim, and `HARDWARE_REVIEW_REQUIRED` remains an open review gate, not
an authorization.

## Gap closed

`lower_sequence` and the executable IR already reject non-finite timings,
same-channel collisions, off-raster rasters and over-limit slew. The **export**
layer (`export_ir.py`) that consumes that executable IR was not equally strict:
a hand-built or transported `ExportIR` could carry non-finite values, a dangling
or duplicated shape reference, a kind/axis/phase mismatch, or a block or ADC
window extending past the declared sequence duration, and `assess_export` would
still report `SIMULATION_VALID / IR_VALID / EXPORTABLE`. The export contract now
enforces the same invariants the lowering path guarantees.

## Enforced invariants

| Model | Rejected |
|---|---|
| `ExportModel` (base) | non-finite floats in every field (`allow_inf_nan=False`) |
| `ExportShape` | empty sample list; non-finite samples or phase; `rf` shape on a gradient axis; `gradient` shape on the `rf` axis; rf phase/sample count mismatch; phase samples on a gradient shape; `raster_s <= 0` |
| `ExportBlock` | negative `start_s`; `duration_s <= 0`; ADC window (`delay_s + dwell_s*sample_count`) past the block duration |
| `ExportIR` | duplicate shape ids; a block ending past `duration_s`; a reference to an unknown shape; an `rf_shape_id` resolving to a gradient shape (or vice versa); a block driving the same gradient axis twice |

Half-open block intervals are preserved: a block ending exactly at `duration_s`
is accepted. `build_export_ir` output for a real lowered sequence continues to
validate and assess as before; no producer-side behavior changed.

## Verification

`tests/experiment/test_export_ir.py` gains five cases (non-finite rejection;
kind/axis/phase contract; dangling/duplicate/mismatched references; block and ADC
duration overflow plus the negative-start field guard; and two acceptance cases
covering a valid reference and the exact half-open duration boundary).

- Focused sequence/lowering/export/family set: **96 passed**
  (`test_sequence_lowering.py`, `test_executable_sequence_contract.py`,
  `test_export_ir.py`, `test_sequence_family_e2e.py`).
- Full source-bound Python suite
  (`PYTHONPATH=packages/sequence-ir:packages/physics:packages/recon:packages/mrqlab_experiment:services/api:services/local_agent`,
  `pytest -q -p no:cacheprovider`): **1195 passed, 15 skipped**, one
  Starlette/httpx deprecation warning. The `export_ir.py` change adds no test
  file; the five new cases live in `tests/experiment/test_export_ir.py`.

These are local results, not CI or scanner validation. Remaining export-boundary
work includes a real vendor format (for example Pulseq) adapter, continuous
gradient ramps, RF power/SAR, and independent hardware review; this slice does
not add a Pulseq adapter (asserted by an existing test) and makes no scanner
claim.
