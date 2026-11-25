# Lowering rule verification coverage

Starting anchor: the Milestone B tip `6d2b699` (branch
`feat/mini-b-lowering-verification` off `feat/mini-b-logical-extent`). Teaching/
research software only; no scanner execution, clinical quality, or hardware
claim, and `HARDWARE_REVIEW_REQUIRED` remains an open review gate.

## Scope

`lower_sequence(profile)` already implements the five Milestone B lowering
rules, and the Milestone B task plan (Tasks 8–10) is complete. This slice adds
**no product behavior**. It closes a verification gap: `test_sequence_lowering.py`
carried only example-based cases, with no Hypothesis property tests and no
frozen differential baseline, while the other B slices
(`strict-numeric`, `export-layout`, `logical-extent`) all carry both. This
module brings the lowering rules to the same standard.

## The five rules and where they live

| Rule | Implementation (`packages/mrqlab_experiment/mrqlab_experiment/sequence_lowering.py`) |
|---|---|
| 1. Raster quantization | `_quantize`/`_quantize_ceil`/`_block_raster`/`_raster_lcm_s` (lines 11–44), applied at 99–100 and 176 |
| 2. ADC dead time | line 162: `+ profile.adc_dead_time_s` in the ADC block duration |
| 3. RF dead/ringdown guard | lines 95, 105–106, 159–161: `rf_guards` built from the quantized RF start |
| 4. Amplitude / nominal slew | lines 143–149 (internal sampled slew) and 47–89 (`_validate_gradient_boundaries`) |
| 5. Post-quantization channel collision | lines 96–122: same-channel half-open Decimal intervals |

## Verification added (`tests/experiment/test_lowering_rule_verification.py`)

Twenty cases; each rule has an "exactly passes" and an "exactly rejected"
boundary case, a Hypothesis property where the invariant is generative, and a
frozen-baseline differential case.

- **Rule 1 — raster quantization.** Property: any authored start within a raster
  rounds to the nearest raster tick and lands on an exact raster multiple
  (`test_property_quantization_is_nearest_raster_multiple`). Boundary: an
  on-raster start is a no-op; exactly half a raster rounds up (ROUND_HALF_UP).
- **Rule 2 — ADC dead time.** The lowered block duration equals the sample
  window plus `adc_dead_time_s`; the differential case shows the naive baseline
  omits dead time and understates duration.
- **Rule 3 — RF dead/ringdown.** Property: an ADC start at or after
  `rf_end + dead + ringdown` is accepted
  (`test_property_adc_accepted_iff_at_or_after_guard_end`). Boundary: exactly at
  the 132 us guard end is accepted; one ADC-raster tick inside is rejected.
- **Rule 4 — amplitude / nominal slew.** Boundary: 80 mT/m accepted, 80.0001
  rejected; slew exactly 200 T/m/s accepted, 200.1 rejected. Property: an
  internal step is accepted iff its slew is within the profile limit
  (`test_property_internal_slew_acceptance_tracks_limit`). Differential: the
  frozen baseline accepted an over-limit gradient; the contract fails closed.
- **Rule 5 — post-quantization collision.** Parametrized over RF/gradient/ADC:
  two distinct logical starts that quantize to the same tick collide. Property:
  exactly adjacent same-axis gradient blocks never falsely collide. Differential:
  the frozen baseline accepted the pre-quantization overlap.

Plus a shadow walkthrough that lowers one representative authored sequence
(excitation, ADC at the exact guard end, gradient) through all five rules and
round-trips the executable IR through JSON.

## Differential and property evidence

`LegacyLoweringRules` is the frozen baseline: a pass-through lowering that
copies the logical blocks without profile timing, dead time, limits, or
post-quantization collision checks. The differential cases assert it accepted
each input the hardened contract now rejects. The property tests use the
branch's existing Hypothesis dependency.

## Shadow walkthrough

`test_shadow_walkthrough_real_sequence_through_all_five_rules` records a
complete flow; its compact record is
`.pi/workspace/lowering-rules-shadow-walkthrough.json` (local handoff data, not
product input). It shows each rule firing at its boundary on the real
`RESEARCH_3T` profile.

## Verify loop and pre-commit smoke

`scripts/verify_lowering_rules.sh` is the source-bound focused verifier
(**165 passed** across the lowering, logical, executable, export, strict-numeric,
and family sets). The full source-bound Python suite passes **1264 passed,
15 skipped**, one Starlette/httpx deprecation warning. The shared staged-diff
pre-commit framework is owned by the
aligned Milestone A branch (`.githooks/pre-commit` → `scripts/check_staged.py`),
whose isolated smoke test exercises the real hook; this branch adds no competing
hook file, keeping B and A composable.

## Diff-triggered checklist decision

No new `regular.md` rule: this slice adds no defect class, only verification of
existing behavior, so the two-occurrence threshold is not met.

## Boundaries

No Pulseq or vendor adapter, no continuous gradient ramps, no RF power/SAR, no
new physical threshold. `HARDWARE_REVIEW_REQUIRED` remains a review gate, not an
authorization.
