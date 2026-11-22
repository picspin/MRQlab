"""Logical-IR declared-envelope contract.

``LogicalSequenceIR`` is a serializable, directly constructible boundary at the
head of the Milestone B path (``LogicalSequenceIR -> lower_sequence ->
ExecutableSequenceIR -> ExportIR``). Before this slice it validated only unique
block ids, so a hand-built or JSON-deserialized logical sequence could carry RF,
gradient, or ADC content that outlasts its declared ``duration_s`` and only be
rejected later, inside ``lower_sequence``. The model must reject that itself,
exactly as the executable and export IR models already do for their own
boundaries.
"""
from decimal import Decimal

import pytest
from hypothesis import given, strategies as st
from pydantic import ValidationError

from mrqlab_experiment.clinical_catalog import RESEARCH_3T
from mrqlab_experiment.executable_sequence import (
    AdcWindow,
    GradientWaveform,
    LogicalBlock,
    LogicalSequenceIR,
    RfWaveform,
)
from mrqlab_experiment.export_ir import ExportIR, build_export_ir
from mrqlab_experiment.sequence_lowering import lower_sequence

RASTER = 1e-6


class LegacyLogicalEnvelope:
    """Frozen baseline: the previous logical IR checked ids only, not extents."""

    @staticmethod
    def accepts(*, duration_s, blocks):
        ids = [block.id for block in blocks]
        assert len(ids) == len(set(ids))
        return {"duration_s": duration_s, "blocks": blocks}


def _rf_block(block_id="rf", *, start_s=0.0, samples=2, raster_s=RASTER):
    return LogicalBlock(
        id=block_id,
        start_s=start_s,
        rf=RfWaveform(
            samples_ut=(1.0,) * samples,
            phase_rad=(0.0,) * samples,
            raster_s=raster_s,
        ),
    )


def _gradient_block(block_id="gx", *, start_s=0.0, samples=3, raster_s=10e-6):
    return LogicalBlock(
        id=block_id,
        start_s=start_s,
        gradients=(
            GradientWaveform(
                axis="gx", samples_mt_m=(0.0,) * samples, raster_s=raster_s
            ),
        ),
    )


def _adc_block(block_id="adc", *, start_s=0.0, dwell_s=RASTER, sample_count=4):
    return LogicalBlock(
        id=block_id,
        start_s=start_s,
        adc=AdcWindow(delay_s=0, dwell_s=dwell_s, sample_count=sample_count),
    )


@pytest.mark.parametrize(
    "label, duration_s, block",
    [
        ("RF content", 1e-6, _rf_block(samples=2)),
        ("gradient content", 10e-6, _gradient_block(samples=3)),
        ("ADC window", 1e-6, _adc_block(sample_count=100)),
        ("block start", 1e-6, _rf_block(start_s=1.0, samples=2)),
    ],
)
def test_logical_ir_rejects_content_past_declared_duration(label, duration_s, block):
    with pytest.raises(ValidationError, match="exceeds the sequence duration"):
        LogicalSequenceIR(id="logical", duration_s=duration_s, blocks=(block,))


def test_logical_ir_extent_is_enforced_for_transported_json():
    """A JSON mapping reaches the same rejection as a direct construction."""
    payload = {
        "id": "transported",
        "duration_s": 1e-6,
        "blocks": [
            {
                "id": "rf",
                "start_s": 0,
                "rf": {
                    "samples_ut": [1.0, 1.0],
                    "phase_rad": [0.0, 0.0],
                    "raster_s": 1e-6,
                },
            }
        ],
    }
    with pytest.raises(ValidationError, match="exceeds the sequence duration"):
        LogicalSequenceIR.model_validate(payload)


def test_logical_ir_accepts_content_ending_exactly_at_duration_and_roundtrips():
    # Half-open content: RF ending exactly at duration_s is valid.
    logical = LogicalSequenceIR(
        id="boundary",
        duration_s=2e-6,
        blocks=(_rf_block(samples=2),),
    )
    assert LogicalSequenceIR.model_validate_json(logical.model_dump_json()) == logical


def test_logical_ir_accepts_parallel_axes_within_duration():
    logical = LogicalSequenceIR(
        id="parallel",
        duration_s=100e-6,
        blocks=(
            LogicalBlock(
                id="both",
                start_s=0,
                gradients=(
                    GradientWaveform(axis="gx", samples_mt_m=(0.0, 1.0), raster_s=10e-6),
                    GradientWaveform(axis="gy", samples_mt_m=(0.0, 1.0), raster_s=10e-6),
                ),
            ),
        ),
    )
    assert len(logical.blocks) == 1


@given(
    duration_ticks=st.integers(min_value=1, max_value=200),
    start_ticks=st.integers(min_value=0, max_value=200),
    sample_count=st.integers(min_value=1, max_value=200),
)
def test_property_rf_content_fits_iff_end_within_duration(
    duration_ticks, start_ticks, sample_count
):
    """Property: acceptance is exactly ``start + count*raster <= duration``.

    RF content is a half-open interval, so content ending exactly at the
    declared duration is accepted; anything past it is rejected.
    """
    raster = Decimal("0.000001")
    duration_s = float(Decimal(duration_ticks) * raster)
    start_s = float(Decimal(start_ticks) * raster)
    block = _rf_block(start_s=start_s, samples=sample_count, raster_s=float(raster))
    fits = (start_ticks + sample_count) <= duration_ticks
    if fits:
        sequence = LogicalSequenceIR(id="prop", duration_s=duration_s, blocks=(block,))
        assert len(sequence.blocks) == 1
    else:
        with pytest.raises(ValidationError, match="exceeds the sequence duration"):
            LogicalSequenceIR(id="prop", duration_s=duration_s, blocks=(block,))


def test_differential_legacy_logical_envelope_would_accept_newly_rejected_content():
    """Frozen baseline shows the old id-only check accepted overflowing content."""
    block = _rf_block(samples=2)
    legacy = LegacyLogicalEnvelope.accepts(duration_s=1e-6, blocks=(block,))
    assert legacy["duration_s"] == 1e-6
    with pytest.raises(ValidationError, match="exceeds the sequence duration"):
        LogicalSequenceIR(id="logical", duration_s=1e-6, blocks=(block,))


def test_shadow_walkthrough_authored_logical_sequence_to_export_roundtrip():
    """Real path: a valid logical sequence lowers, exports, and round-trips.

    The same authored object is also confirmed to be rejected once its declared
    duration is trimmed below its content, showing the model gate sits ahead of
    the producer without altering the accepted research flow.
    """
    logical = LogicalSequenceIR(
        id="shadow-logical",
        duration_s=40e-6,
        blocks=(
            LogicalBlock(
                id="excite",
                start_s=0,
                rf=RfWaveform(
                    samples_ut=(0.0, 1.0, 0.0),
                    phase_rad=(0.0, 0.0, 0.0),
                    raster_s=1e-6,
                ),
            ),
            LogicalBlock(
                id="readout",
                start_s=10e-6,
                gradients=(
                    GradientWaveform(
                        axis="gx", samples_mt_m=(0.0, 1.0), raster_s=10e-6
                    ),
                ),
            ),
        ),
    )
    executable = lower_sequence(logical, RESEARCH_3T)
    export = build_export_ir(executable)
    assert ExportIR.model_validate_json(export.model_dump_json()) == export
    # Same content, under-declared envelope -> rejected at the model boundary.
    with pytest.raises(ValidationError, match="exceeds the sequence duration"):
        LogicalSequenceIR(
            id="shadow-logical",
            duration_s=1e-6,
            blocks=logical.blocks,
        )
