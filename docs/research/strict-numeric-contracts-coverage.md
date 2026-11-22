# Strict numeric contracts at serializable sequence boundaries

Starting anchor: `ec3355f` (`codex/pr67-aligned`). This bounded Milestone B
slice is research/teaching software only. It makes no scanner-execution,
hardware-safety, clinical-quality, or scanner-validation claim.

## Problem

Python makes `bool` a subtype of `int`. Without a pre-coercion guard,
Pydantic's ordinary `float` and `int` handling accepted serialized JSON `true`
and silently rewrote it as physical `1` (for example, one second, one sample,
or one mT/m). The two serializable IR boundaries must not turn a representation
error into a different MRI-sequence input.

## What is enforced

`SequenceModel` and `ExportModel` now reject booleans before coercion for every
direct `float`/`int` field and every tuple element of physical samples. The
inherited guard covers:

- RF amplitudes/phases/raster/offset, gradient samples/raster, and ADC timing,
  count, frequency/phase offsets;
- logical and executable block starts/durations plus sequence duration;
- export shape samples/phase/raster/offset, export block timing, and export IR
  duration.

The same guard runs for constructors and `model_validate` JSON-shaped mappings,
so nested waveform values are covered rather than only top-level fields. It
complements, rather than replaces, the existing finite-value, duration,
shape-reference, collision, raster, and nominal-slew validation.

## Differential and property evidence

The fixed baseline is a minimal ordinary Pydantic model: it demonstrates the
pre-hardening behavior exactly (`True` becomes `1.0` for a float and `1` for an
integer). The new ADC contract rejects the same input with a boolean-specific
validation error.

A Hypothesis property test generates non-empty boolean RF sample vectors and
asserts every such vector is rejected. Constructor and JSON-mapping regressions
cover all scalar and nested physical fields at both IR boundaries.

## Shadow walkthrough

`test_shadow_walkthrough_real_sequence_to_export_round_trip` records a complete
representative flow: a valid RF excitation plus gradient readout logical
sequence is lowered against `RESEARCH_3T`, exported, JSON round-tripped, and
compared for equality. The executed walkthrough's compact record is
`.pi/workspace/strict-numeric-shadow-walkthrough.json` (local handoff data,
not product input). The test demonstrates that representation hardening rejects
malformed input without changing the accepted research sequence flow.

## Verify loop and pre-commit smoke

`scripts/verify_strict_numeric_contracts.sh` is a source-bound focused verifier
for the strict-contract and sequence/export regression set. The shared staged-diff
pre-commit framework is owned by the aligned Milestone A branch: its
`.githooks/pre-commit` invokes `scripts/check_staged.py`, which has an isolated
repository smoke test. This B-line branch deliberately does not add a competing
hook file; the two branches compose cleanly. When the branches are integrated,
that hook's staged-diff checklist directs sequence/experiment changes to this
focused verifier.

The project-level Claude hooks remain in `.claude/settings.json` on the active
workspace: edit-time linting, stop-time sanity checks, and the SubagentStop
review/regular-rule checks. This slice adds no hook that publishes data or
modifies other worktrees.

## Diff-triggered rule decision

The same boolean-to-physical-number defect has now appeared twice: first in the
sequence IR (`R3`, `d5feb7d`) and then at the export IR boundary in this slice.
That meets the user-directed "same issue twice" threshold. The shared
`MRQlab-review-handoff/regular.md` R3 rule was expanded to require the guard at
every serializable physical boundary. The existing SubagentStop
`lint-against-regular.py` retains the review-handoff path; its line-oriented
regex cannot prove a missing guard, so this absence-oriented rule is checked by
review and the focused regression rather than claimed as automatic detection.

## Boundaries

This does not add a Pulseq or other vendor adapter, continuous gradient ramps,
RF power/SAR calculation, or independent hardware review. It does not expand
any physical safety threshold. `HARDWARE_REVIEW_REQUIRED` remains a review gate,
not an authorization.
