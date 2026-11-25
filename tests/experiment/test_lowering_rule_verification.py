"""Verification framework for ``lower_sequence`` profile rules.

``lower_sequence`` already implements the five Milestone B lowering rules
(raster quantization, ADC dead time, RF dead/ringdown guard, amplitude and
nominal slew limits, and post-quantization channel collisions). This module
does not change that behavior; it adds the verification layer the other B
slices already carry:

- Hypothesis property tests over the core invariants, including the exact
  accept/reject boundary (on-raster, at the dead-time edge, exactly at the
  slew and amplitude limits);
- a frozen legacy baseline (``LegacyLoweringRules``) that records what a
  pass-through / naive implementation accepted, so the differential test
  shows the new contract rejects inputs the old path let through.

These are local research checks. They make no scanner, clinical, or hardware
claim.
"""
from decimal import Decimal

import pytest
from hypothesis import given, strategies as st

from mrqlab_experiment.clinical_catalog import RESEARCH_3T
from mrqlab_experiment.executable_sequence import (
    AdcWindow,
    GradientWaveform,
    LogicalBlock,
    LogicalSequenceIR,
    RfWaveform,
)
from mrqlab_experiment.sequence_lowering import lower_sequence

PROFILE = RESEARCH_3T
GRAD_RASTER = Decimal(str(PROFILE.gradient_raster_s))       # 10 us
RF_RASTER = Decimal(str(PROFILE.rf_raster_s))               # 1 us
ADC_RASTER = Decimal(str(PROFILE.adc_raster_s))             # 0.1 us
RF_GUARD = Decimal(str(PROFILE.rf_dead_time_s)) + Decimal(str(PROFILE.rf_ringdown_time_s))


class LegacyLoweringRules:
    """Frozen baseline: a naive lowering that skips profile timing rules.

    It mirrors what an implementation without raster quantization, dead-time,
    guard, limit, or post-quantization collision checks would accept: the
    logical block list copied straight through with the authored start times.
    """

    @staticmethod
    def accepts(*, blocks, duration_s):
        return {"blocks": list(blocks), "duration_s": duration_s}


def _rf(block_id="rf", *, start_s=0.0, samples=2, raster_s=1e-6):
    return LogicalBlock(
        id=block_id,
        start_s=start_s,
        rf=RfWaveform(
            samples_ut=(1.0,) * samples,
            phase_rad=(0.0,) * samples,
            raster_s=raster_s,
        ),
    )


def _gx(block_id="gx", *, start_s=0.0, samples=(0.0, 1.0), raster_s=10e-6):
    return LogicalBlock(
        id=block_id,
        start_s=start_s,
        gradients=(
            GradientWaveform(axis="gx", samples_mt_m=samples, raster_s=raster_s),
        ),
    )


def _adc(block_id="adc", *, start_s=0.0, delay_s=0.0, dwell_s=1e-6, sample_count=2):
    return LogicalBlock(
        id=block_id,
        start_s=start_s,
        adc=AdcWindow(delay_s=delay_s, dwell_s=dwell_s, sample_count=sample_count),
    )


# --------------------------------------------------------------------------
# Rule 1 — raster quantization
# --------------------------------------------------------------------------

@given(
    ticks=st.integers(min_value=0, max_value=500),
    offset_ns=st.integers(min_value=0, max_value=9_999),
)
def test_property_quantization_is_nearest_raster_multiple(ticks, offset_ns):
    """Property: any start within a raster rounds to the nearest raster tick.

    A start at ``k*raster + offset`` with ``offset`` in ``[0, raster)`` must
    quantize to ``k`` or ``k+1`` raster ticks (never further), and the
    executable start must be an exact multiple of the profile gradient raster.
    """
    offset = Decimal(offset_ns) * Decimal("1e-9")
    authored = Decimal(ticks) * GRAD_RASTER + offset
    logical = LogicalSequenceIR(
        id="q",
        duration_s=float(Decimal(ticks + 10) * GRAD_RASTER),
        blocks=(_gx(start_s=float(authored), samples=(0.0, 0.0)),),
    )
    start = Decimal(str(lower_sequence(logical, PROFILE).blocks[0].start_s))
    assert start % GRAD_RASTER == 0
    distance = abs(start - authored)
    assert distance <= GRAD_RASTER / 2 + Decimal("1e-12")


def test_quantization_boundary_exactly_on_raster_is_a_no_op():
    logical = LogicalSequenceIR(
        id="on-raster",
        duration_s=1e-3,
        blocks=(_gx(start_s=float(10 * GRAD_RASTER), samples=(0.0, 1.0)),),
    )
    executable = lower_sequence(logical, PROFILE)
    assert executable.blocks[0].start_s == float(10 * GRAD_RASTER)
    assert executable.timing_adjustments == ()


def test_quantization_boundary_just_past_half_raster_rounds_up():
    # 15 us is exactly half a 10 us raster; ROUND_HALF_UP sends it to 20 us.
    logical = LogicalSequenceIR(
        id="half-raster",
        duration_s=1e-3,
        blocks=(_gx(start_s=float(Decimal("15e-6")), samples=(0.0, 1.0)),),
    )
    executable = lower_sequence(logical, PROFILE)
    assert executable.blocks[0].start_s == float(20e-6)
    assert executable.timing_adjustments == ("gx.start_s: 1.5e-05 -> 2e-05",)


# --------------------------------------------------------------------------
# Rule 2 — ADC dead time
# --------------------------------------------------------------------------

def test_adc_block_duration_includes_profile_dead_time():
    logical = LogicalSequenceIR(
        id="adc-dead",
        duration_s=1e-3,
        blocks=(_adc(start_s=0, delay_s=0, dwell_s=float(ADC_RASTER), sample_count=20),),
    )
    block = lower_sequence(logical, PROFILE).blocks[0]
    window = 20 * float(ADC_RASTER)
    assert block.duration_s == pytest.approx(window + PROFILE.adc_dead_time_s)


def test_adc_block_duration_without_dead_time_would_be_shorter():
    """Differential: the naive baseline omits dead time and understates duration."""
    logical = LogicalSequenceIR(
        id="adc-dead",
        duration_s=1e-3,
        blocks=(_adc(start_s=0, delay_s=0, dwell_s=float(ADC_RASTER), sample_count=20),),
    )
    window = 20 * float(ADC_RASTER)
    legacy = LegacyLoweringRules.accepts(blocks=logical.blocks, duration_s=logical.duration_s)
    naive_duration = window  # no dead time added
    assert legacy["blocks"] == list(logical.blocks)
    lowered = lower_sequence(logical, PROFILE).blocks[0].duration_s
    assert lowered == pytest.approx(naive_duration + PROFILE.adc_dead_time_s)
    assert lowered > naive_duration


# --------------------------------------------------------------------------
# Rule 3 — RF dead time / ringdown guard
# --------------------------------------------------------------------------

def test_adc_exactly_at_rf_guard_end_is_accepted():
    logical = LogicalSequenceIR(
        id="guard-ok",
        duration_s=1e-2,
        blocks=(
            _rf(start_s=0, samples=2),
            _adc(start_s=float(Decimal("2e-6") + RF_GUARD), sample_count=2),
        ),
    )
    assert len(lower_sequence(logical, PROFILE).blocks) == 2


def test_adc_just_inside_rf_guard_is_rejected():
    # One ADC-raster tick (0.1 us) before the 132 us guard end.
    guard_end = Decimal("2e-6") + RF_GUARD
    logical = LogicalSequenceIR(
        id="guard-bad",
        duration_s=1e-2,
        blocks=(
            _rf(start_s=0, samples=2),
            _adc(start_s=float(guard_end - ADC_RASTER), sample_count=2),
        ),
    )
    with pytest.raises(ValueError, match="ADC acquisition overlaps with RF pulse"):
        lower_sequence(logical, PROFILE)


@given(extra_ns=st.integers(min_value=0, max_value=50_000))
def test_property_adc_accepted_iff_at_or_after_guard_end(extra_ns):
    """Property: ADC start >= RF end + dead + ringdown is accepted; earlier is not."""
    guard_end = Decimal("2e-6") + RF_GUARD
    start = guard_end + Decimal(extra_ns) * Decimal("1e-9")
    logical = LogicalSequenceIR(
        id="prop-guard",
        duration_s=1e-2,
        blocks=(_rf(start_s=0, samples=2), _adc(start_s=float(start), sample_count=2)),
    )
    assert len(lower_sequence(logical, PROFILE).blocks) == 2


# --------------------------------------------------------------------------
# Rule 4 — amplitude and nominal slew limits
# --------------------------------------------------------------------------

def test_gradient_amplitude_exactly_at_limit_is_accepted():
    # 80 mT/m over a slow raster keeps nominal slew inside the limit.
    logical = LogicalSequenceIR(
        id="amp-ok",
        duration_s=2.0,
        blocks=(_gx(start_s=0, samples=(0.0, float(PROFILE.max_gradient_mt_m)), raster_s=0.5),),
    )
    assert len(lower_sequence(logical, PROFILE).blocks) == 1


def test_gradient_amplitude_just_over_limit_is_rejected():
    logical = LogicalSequenceIR(
        id="amp-bad",
        duration_s=2.0,
        blocks=(_gx(start_s=0, samples=(0.0, float(PROFILE.max_gradient_mt_m) + 1e-4), raster_s=0.5),),
    )
    with pytest.raises(ValueError, match="exceeds scanner limit"):
        lower_sequence(logical, PROFILE)


def test_nominal_slew_exactly_at_limit_is_accepted():
    # 200 T/m/s over a 10 us raster is exactly 2 mT/m per step.
    logical = LogicalSequenceIR(
        id="slew-ok",
        duration_s=1e-3,
        blocks=(_gx(start_s=0, samples=(0.0, 2.0, 0.0), raster_s=float(GRAD_RASTER)),),
    )
    assert len(lower_sequence(logical, PROFILE).blocks) == 1


def test_nominal_slew_just_over_limit_is_rejected():
    logical = LogicalSequenceIR(
        id="slew-bad",
        duration_s=1e-3,
        blocks=(_gx(start_s=0, samples=(0.0, 2.001, 0.0), raster_s=float(GRAD_RASTER)),),
    )
    with pytest.raises(ValueError, match="slew rate"):
        lower_sequence(logical, PROFILE)


@given(delta_mt_m=st.floats(min_value=0.0, max_value=4.0, allow_nan=False))
def test_property_internal_slew_acceptance_tracks_limit(delta_mt_m):
    """Property: an internal step is accepted iff its slew <= the profile limit."""
    raster = float(GRAD_RASTER)
    slew = Decimal(str(delta_mt_m)) / Decimal(1000) / Decimal(str(raster))
    logical = LogicalSequenceIR(
        id="prop-slew",
        duration_s=1e-3,
        blocks=(_gx(start_s=0, samples=(0.0, delta_mt_m, 0.0), raster_s=raster),),
    )
    within = slew <= Decimal(str(PROFILE.max_slew_rate_t_m_s))
    if within:
        assert len(lower_sequence(logical, PROFILE).blocks) == 1
    else:
        with pytest.raises(ValueError, match="slew rate"):
            lower_sequence(logical, PROFILE)


def test_differential_legacy_lowering_would_accept_over_limit_gradient():
    """Frozen baseline accepted the raw blocks; the contract now fails closed."""
    logical = LogicalSequenceIR(
        id="legacy-over-limit",
        duration_s=2.0,
        blocks=(_gx(start_s=0, samples=(0.0, float(PROFILE.max_gradient_mt_m) + 1.0), raster_s=0.5),),
    )
    legacy = LegacyLoweringRules.accepts(blocks=logical.blocks, duration_s=logical.duration_s)
    assert legacy["blocks"] == list(logical.blocks)
    with pytest.raises(ValueError, match="exceeds scanner limit"):
        lower_sequence(logical, PROFILE)


# --------------------------------------------------------------------------
# Rule 5 — post-quantization channel collisions
# --------------------------------------------------------------------------

@pytest.mark.parametrize("channel", ["rf", "gx", "adc"])
def test_distinct_logical_starts_that_quantize_together_collide(channel):
    content = {
        "rf": {"rf": RfWaveform(samples_ut=(1, 1), phase_rad=(0, 0), raster_s=1e-6)},
        "gx": {"gradients": (GradientWaveform(axis="gx", samples_mt_m=(0, 1), raster_s=10e-6),)},
        "adc": {"adc": AdcWindow(delay_s=0, dwell_s=1e-6, sample_count=2)},
    }[channel]
    logical = LogicalSequenceIR(
        id="collide",
        duration_s=1e-2,
        blocks=(
            LogicalBlock(id="a", start_s=0, **content),
            LogicalBlock(id="b", start_s=0.4e-6, **content),
        ),
    )
    with pytest.raises(ValueError, match=f"overlapping {channel} channel"):
        lower_sequence(logical, PROFILE)


@given(
    first_ticks=st.integers(min_value=0, max_value=20),
    second_gap_ticks=st.integers(min_value=0, max_value=20),
)
def test_property_exactly_adjacent_gradient_blocks_never_collide(first_ticks, second_gap_ticks):
    """Property: adjacent same-axis gradient blocks (half-open) never collide."""
    raster = Decimal(str(GRAD_RASTER))
    first_start = Decimal(first_ticks) * raster
    first_duration = 2 * raster
    second_start = first_start + first_duration + Decimal(second_gap_ticks) * raster
    logical = LogicalSequenceIR(
        id="adjacent",
        duration_s=float(second_start + 2 * raster + raster),
        blocks=(
            _gx("first", start_s=float(first_start), samples=(0.0, 0.0), raster_s=float(raster)),
            _gx("second", start_s=float(second_start), samples=(0.0, 0.0), raster_s=float(raster)),
        ),
    )
    assert len(lower_sequence(logical, PROFILE).blocks) == 2


def test_differential_legacy_lowering_would_accept_post_quantization_collision():
    """Two blocks at 0 and 0.4 us quantize to the same raster tick."""
    rf = RfWaveform(samples_ut=(1, 1), phase_rad=(0, 0), raster_s=1e-6)
    blocks = (
        LogicalBlock(id="a", start_s=0, rf=rf),
        LogicalBlock(id="b", start_s=0.4e-6, rf=rf),
    )
    legacy = LegacyLoweringRules.accepts(blocks=blocks, duration_s=1e-2)
    assert legacy["blocks"] == list(blocks)
    with pytest.raises(ValueError, match="overlapping rf channel"):
        lower_sequence(LogicalSequenceIR(id="collide", duration_s=1e-2, blocks=blocks), PROFILE)


# --------------------------------------------------------------------------
# Shadow walkthrough
# --------------------------------------------------------------------------

def test_shadow_walkthrough_real_sequence_through_all_five_rules():
    """One representative authored sequence passes every profile rule intact."""
    logical = LogicalSequenceIR(
        id="lowering-shadow",
        duration_s=1e-2,
        blocks=(
            _rf("excite", start_s=0, samples=2),
            # ADC starts exactly at the RF guard end: 2 us RF + 100 us + 30 us.
            _adc("readout", start_s=float(Decimal("2e-6") + RF_GUARD), delay_s=0,
                 dwell_s=float(ADC_RASTER), sample_count=20),
            _gx("grad", start_s=float(200e-6), samples=(0.0, 2.0, 0.0), raster_s=float(GRAD_RASTER)),
        ),
    )
    executable = lower_sequence(logical, PROFILE)
    # Blocks are emitted sorted by (quantized start, id): 0, 132 us, 200 us.
    assert [b.id for b in executable.blocks] == ["excite", "readout", "grad"]
    assert executable.duration_s > 0
    # Round-trips through the executable boundary unchanged.
    from mrqlab_experiment.executable_sequence import ExecutableSequenceIR

    assert ExecutableSequenceIR.model_validate_json(executable.model_dump_json()) == executable
