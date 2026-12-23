import math

import pytest
from pydantic import ValidationError

from mrqlab_experiment.executable_sequence import (
    AdcWindow,
    ExecutableBlock,
    ExecutableSequenceIR,
    GradientWaveform,
    LogicalBlock,
    LogicalSequenceIR,
    RfWaveform,
)


def test_logical_ir_carries_shaped_rf_arbitrary_g_and_adc_sampling():
    sequence = LogicalSequenceIR(
        id="tse-logical",
        duration_s=0.02,
        blocks=(
            LogicalBlock(
                id="b0",
                start_s=0,
                rf=RfWaveform(
                    samples_ut=(0, 2, 4, 2, 0),
                    phase_rad=(0, 0, 0, 0, 0),
                    raster_s=1e-6,
                    carrier_offset_hz=0,
                ),
                gradients=(
                    GradientWaveform(
                        axis="gz", samples_mt_m=(0, 10, 10, 0), raster_s=10e-6
                    ),
                ),
                adc=AdcWindow(
                    delay_s=0.005,
                    dwell_s=2e-6,
                    sample_count=128,
                    frequency_offset_hz=0,
                    phase_offset_rad=0,
                ),
            ),
        ),
    )
    assert sequence.blocks[0].adc.sample_count == 128
    assert sequence.blocks[0].rf.samples_ut[2] == 4
    assert sequence.blocks[0].gradients[0].axis == "gz"


def test_contract_rejects_mismatched_rf_samples_and_non_finite_gradient():
    with pytest.raises(
        ValidationError, match="RF amplitude and phase sample counts must match"
    ):
        RfWaveform(samples_ut=(1, 2), phase_rad=(0,), raster_s=1e-6)
    with pytest.raises(ValidationError, match="finite"):
        GradientWaveform(
            axis="gx", samples_mt_m=(0, math.inf), raster_s=10e-6
        )


def _gx(axis="gx", samples=(0, 1), raster=10e-6):
    return GradientWaveform(axis=axis, samples_mt_m=samples, raster_s=raster)


def _rf():
    return RfWaveform(samples_ut=(1, 1), phase_rad=(0, 0), raster_s=1e-6)


def test_executable_block_enforces_internal_geometry():
    # A waveform that outlasts its block, a negative start, and a duplicated
    # gradient axis are all invalid on the block itself.
    with pytest.raises(ValidationError, match="exceeds the block duration"):
        ExecutableBlock(id="b", start_s=0, duration_s=5e-6, gradients=(_gx(samples=(0, 1, 1, 1)),))
    with pytest.raises(ValidationError, match="exceeds the block duration"):
        ExecutableBlock(id="b", start_s=0, duration_s=1e-6, rf=_rf())
    with pytest.raises(ValidationError, match="greater than or equal to 0"):
        ExecutableBlock(id="b", start_s=-1e-6, duration_s=10e-6, gradients=(_gx(),))
    with pytest.raises(ValidationError, match="one waveform per gradient axis"):
        ExecutableBlock(id="b", start_s=0, duration_s=10e-6, gradients=(_gx(), _gx()))
    with pytest.raises(ValidationError, match="ADC window extends past"):
        ExecutableBlock(
            id="b", start_s=0, duration_s=1e-6,
            adc=AdcWindow(delay_s=0, dwell_s=1e-6, sample_count=4),
        )


def test_executable_ir_rejects_duplicate_ids_and_out_of_duration_blocks():
    with pytest.raises(ValidationError, match="unique block ids"):
        ExecutableSequenceIR(
            logical_sequence_id="x", scanner_profile="p", duration_s=.01, blocks=(
                ExecutableBlock(id="dup", start_s=0, duration_s=20e-6, gradients=(_gx(),)),
                ExecutableBlock(id="dup", start_s=20e-6, duration_s=20e-6, gradients=(_gx(),)),
            ),
        )
    with pytest.raises(ValidationError, match="past the sequence duration"):
        ExecutableSequenceIR(
            logical_sequence_id="x", scanner_profile="p", duration_s=5e-6, blocks=(
                ExecutableBlock(id="b", start_s=0, duration_s=10e-6, gradients=(_gx(raster=1e-6),)),
            ),
        )


@pytest.mark.parametrize("channel", ["rf", "gx", "adc"])
def test_executable_ir_rejects_same_channel_overlap(channel):
    content = {
        "rf": {"rf": RfWaveform(samples_ut=(1,) * 8, phase_rad=(0,) * 8, raster_s=1e-6)},
        "gx": {"gradients": (_gx(),)},
        "adc": {"adc": AdcWindow(delay_s=0, dwell_s=1e-6, sample_count=8)},
    }[channel]
    with pytest.raises(ValidationError, match=f"overlapping {channel} channel"):
        ExecutableSequenceIR(
            logical_sequence_id="x", scanner_profile="p", duration_s=.01, blocks=(
                ExecutableBlock(id="a", start_s=0, duration_s=20e-6, **content),
                ExecutableBlock(id="b", start_s=5e-6, duration_s=20e-6, **content),
            ),
        )


def test_executable_ir_allows_adjacent_same_channel_and_parallel_axes():
    # Half-open intervals: exactly adjacent same-channel events are fine, and
    # distinct gradient axes may overlap.
    sequence = ExecutableSequenceIR(
        logical_sequence_id="x", scanner_profile="p", duration_s=.01, blocks=(
            ExecutableBlock(id="x1", start_s=0, duration_s=20e-6, gradients=(_gx("gx"),)),
            ExecutableBlock(id="y", start_s=0, duration_s=20e-6, gradients=(_gx("gy"),)),
            ExecutableBlock(id="x2", start_s=20e-6, duration_s=20e-6, gradients=(_gx("gx"),)),
        ),
    )
    assert len(sequence.blocks) == 3
    # A deserialized executable IR is validated identically to a constructed one.
    assert ExecutableSequenceIR.model_validate_json(sequence.model_dump_json()) == sequence
