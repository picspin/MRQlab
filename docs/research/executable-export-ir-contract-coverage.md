# Executable/export IR boundary contract

Starting anchor: `ec3355f` (`codex/pr67-aligned`), branch
`feat/mini-b-executable-sequence-export`. Bounded Milestone B continuation slices
on the boundaries named as not-yet-covered in
[B/C continuation](milestone-bc-continuation.md). Teaching/research software
only; no scanner waveform execution, no clinical quality claim, and
`HARDWARE_REVIEW_REQUIRED` remains an open review gate, not an authorization.

`lower_sequence` is the only producer of an executable IR, and it validates
unique ids, in-duration blocks, same-channel collisions, off-raster rasters,
over-limit slew and the RF/ADC guard before returning. The two serializable
boundaries around it — the executable IR and the export IR — could be
constructed or deserialized directly and therefore bypassed those checks. Both
now enforce the invariants on the model itself.

## Slice 1 — export IR (`export_ir.py`)

A hand-built or transported `ExportIR` could carry non-finite values, a dangling
or duplicated shape reference, a kind/axis/phase mismatch, or a block or ADC
window extending past the declared sequence duration, and `assess_export` would
still report `SIMULATION_VALID / IR_VALID / EXPORTABLE`.

| Model | Rejected |
|---|---|
| `ExportModel` (base) | non-finite floats in every field (`allow_inf_nan=False`) |
| `ExportShape` | empty sample list; non-finite samples or phase; `rf` shape on a gradient axis; `gradient` shape on the `rf` axis; rf phase/sample count mismatch; phase samples on a gradient shape; `raster_s <= 0` |
| `ExportBlock` | negative `start_s`; `duration_s <= 0`; ADC window (`delay_s + dwell_s*sample_count`) past the block duration |
| `ExportIR` | duplicate shape or block ids; a block ending past `duration_s`; a reference to an unknown shape; an `rf_shape_id` resolving to a gradient shape (or vice versa); a block driving the same gradient axis twice; referenced RF/gradient waveform content outlasting its block; overlapping same-channel RF, same-axis gradient, or ADC intervals across blocks |

## Slice 2 — executable IR (`executable_sequence.py`)

`ExecutableSequenceIR` round-tripped through JSON while enforcing no cross-block
invariants, so a transported executable IR could carry same-axis gradient
overlaps, ADC overlaps, duplicate block ids, blocks past the declared duration,
or a waveform outlasting its own block. `ExecutableBlock` also lacked the
logical block's duplicate-axis guard, and `start_s`/`duration_s` were unbounded.

| Model | Rejected |
|---|---|
| `ExecutableBlock` | negative `start_s`; `duration_s <= 0`; two waveforms on one gradient axis; RF, gradient, or ADC content outlasting the block duration |
| `ExecutableSequenceIR` | duplicate block ids; a block ending past `duration_s`; overlapping same-channel (RF, same-axis gradient, ADC) half-open intervals from separate blocks |

Both slices use the same convention as `lower_sequence`: half-open **Decimal**
intervals, so exactly adjacent same-channel events and concurrent distinct
gradient axes pass, and a float sum such as three 10 us samples ending at 30 us
meeting a 30 us block start is not falsely rejected. The follow-up applies that
same content-extent and channel-collision rule to `ExportIR`, rather than merely
to `ExecutableSequenceIR`: a transported export JSON otherwise bypassed the
executable boundary. `build_export_ir` output for a real lowered sequence
continues to validate and assess as before; no producer-side behavior changed.

## Verification

- Slice 1 adds five cases to `tests/experiment/test_export_ir.py` (non-finite
  rejection; kind/axis/phase contract; dangling/duplicate/mismatched references;
  block and ADC duration overflow plus the negative-start field guard; and two
  acceptance cases covering a valid reference and the exact half-open duration
  boundary).
- Slice 2 adds four cases to `tests/experiment/test_executable_sequence_contract.py`
  (block-internal geometry; duplicate ids and out-of-duration blocks; a
  parametrized RF/gradient/ADC overlap; and an acceptance case for adjacent
  same-channel events plus parallel axes with a JSON round-trip).
- The export-layout follow-up adds `tests/experiment/test_export_ir_layout_contract.py`:
  referenced RF/gradient extent rejection; parametrized RF/gradient/ADC
  collisions; an exact-adjacency Hypothesis property; frozen legacy-layout
  differential evidence; and a real executable-to-export-to-JSON shadow
  walkthrough.

| Check | Result |
|---|---|
| Focused sequence/lowering/export/family set | **102 passed** (`test_sequence_lowering.py`, `test_executable_sequence_contract.py`, `test_export_ir.py`, `test_sequence_family_e2e.py`) |
| Full source-bound Python suite | **1201 passed, 15 skipped**, one Starlette/httpx deprecation warning |

The full run used
`PYTHONPATH=packages/sequence-ir:packages/physics:packages/recon:packages/mrqlab_experiment:services/api:services/local_agent`
with `pytest -q -p no:cacheprovider`. No frontend files changed in either slice,
so frontend tests and the build were not rerun.

These are local results, not CI or scanner validation. The verification
framework for the follow-up uses the branch's existing Hypothesis dependency and
focused verifier, the shared staged-diff pre-commit workflow on the aligned
Milestone A branch, and the existing SubagentStop/`regular.md` review path. This
is the first observed export-layout propagation gap, so it does not add a new
regular rule under the two-occurrence threshold.

Remaining boundary work includes a real vendor format (for example Pulseq) adapter, continuous gradient
ramps, RF power/SAR, and independent hardware review; neither slice adds a Pulseq
adapter (asserted by an existing test) and neither makes a scanner claim.
