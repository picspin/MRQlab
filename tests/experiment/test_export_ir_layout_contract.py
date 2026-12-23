"""Transport-boundary layout checks for export IR.

``ExportIR`` may arrive by JSON without passing through ``lower_sequence``.
It must therefore preserve the executable boundary's content extent and
same-channel half-open timing invariants before it can be assessed exportable.
"""
from decimal import Decimal

import pytest
from hypothesis import given, strategies as st
from pydantic import ValidationError

from mrqlab_experiment.export_ir import ExportBlock, ExportIR, ExportShape, build_export_ir
from mrqlab_experiment.executable_sequence import (
    ExecutableBlock,
    ExecutableSequenceIR,
    GradientWaveform,
    RfWaveform,
)


class LegacyExportLayout:
    """Frozen baseline of the previous pass-through export layout behavior."""

    @staticmethod
    def accepts(*, shapes, blocks):
        return {"shapes": shapes, "blocks": blocks}


def _rf(shape_id="rf", *, samples=(0.0, 1.0, 0.0), raster_s=1e-6):
    return ExportShape(
        id=shape_id,
        kind="rf",
        axis="rf",
        samples=samples,
        phase=(0.0,) * len(samples),
        raster_s=raster_s,
    )


def _gradient(shape_id="gx", *, axis="gx", samples=(0.0, 1.0), raster_s=10e-6):
    return ExportShape(
        id=shape_id,
        kind="gradient",
        axis=axis,
        samples=samples,
        raster_s=raster_s,
    )


def _export(*, shapes, blocks, duration_s=1e-3):
    return ExportIR(
        source_logical_sequence_id="transported",
        scanner_profile="research-3t@1.0.0",
        duration_s=duration_s,
        shapes=shapes,
        blocks=blocks,
    )


@pytest.mark.parametrize(
    "label, shapes, block",
    [
        (
            "RF extent",
            (_rf(samples=(1.0, 1.0)),),
            ExportBlock(id="rf", start_s=0, duration_s=1e-6, rf_shape_id="rf"),
        ),
        (
            "gradient extent",
            (_gradient(samples=(0.0, 1.0, 1.0)),),
            ExportBlock(id="gx", start_s=0, duration_s=20e-6, gradient_shape_ids=("gx",)),
        ),
    ],
)
def test_export_block_rejects_shape_content_outlasting_its_duration(label, shapes, block):
    with pytest.raises(ValidationError, match="exceeds the block duration"):
        _export(shapes=shapes, blocks=(block,))


@pytest.mark.parametrize("channel", ["rf", "gx", "adc"])
def test_export_ir_rejects_same_channel_overlap(channel):
    shapes = ()
    first = ExportBlock(id="first", start_s=0, duration_s=20e-6)
    second = ExportBlock(id="second", start_s=10e-6, duration_s=20e-6)
    if channel == "rf":
        shapes = (_rf(samples=(1.0,) * 20),)
        first = first.model_copy(update={"rf_shape_id": "rf"})
        second = second.model_copy(update={"rf_shape_id": "rf"})
    elif channel == "gx":
        shapes = (_gradient(samples=(0.0,) * 2),)
        first = first.model_copy(update={"gradient_shape_ids": ("gx",)})
        second = second.model_copy(update={"gradient_shape_ids": ("gx",)})
    else:
        from mrqlab_experiment.executable_sequence import AdcWindow

        first = first.model_copy(update={"adc": AdcWindow(delay_s=0, dwell_s=1e-6, sample_count=20)})
        second = second.model_copy(update={"adc": AdcWindow(delay_s=0, dwell_s=1e-6, sample_count=20)})
    with pytest.raises(ValidationError, match=f"overlapping {channel} channel"):
        _export(shapes=shapes, blocks=(first, second))


def test_export_ir_rejects_duplicate_block_ids():
    with pytest.raises(ValidationError, match="unique block ids"):
        _export(
            shapes=(),
            blocks=(
                ExportBlock(id="duplicate", start_s=0, duration_s=1e-6),
                ExportBlock(id="duplicate", start_s=1e-6, duration_s=1e-6),
            ),
        )


def test_export_ir_allows_adjacent_channels_and_parallel_gradient_axes_roundtrip():
    export = _export(
        shapes=(
            _rf(samples=(1.0, 1.0)),
            _gradient("gx", axis="gx"),
            _gradient("gy", axis="gy"),
        ),
        blocks=(
            ExportBlock(id="rf-a", start_s=0, duration_s=2e-6, rf_shape_id="rf"),
            ExportBlock(id="rf-b", start_s=2e-6, duration_s=2e-6, rf_shape_id="rf"),
            ExportBlock(id="parallel", start_s=10e-6, duration_s=20e-6, gradient_shape_ids=("gx", "gy")),
        ),
    )
    assert ExportIR.model_validate_json(export.model_dump_json()) == export


@given(
    start_ticks=st.integers(min_value=0, max_value=50),
    first_ticks=st.integers(min_value=1, max_value=20),
    second_ticks=st.integers(min_value=1, max_value=20),
)
def test_property_half_open_adjacent_rf_intervals_are_valid(start_ticks, first_ticks, second_ticks):
    """Property: exact Decimal adjacency never creates a false RF collision."""
    raster = Decimal("0.000001")
    start = Decimal(start_ticks) * raster
    first_duration = Decimal(first_ticks) * raster
    second_duration = Decimal(second_ticks) * raster
    first_shape = _rf("first", samples=(1.0,) * first_ticks, raster_s=float(raster))
    second_shape = _rf("second", samples=(1.0,) * second_ticks, raster_s=float(raster))
    export = _export(
        shapes=(first_shape, second_shape),
        blocks=(
            ExportBlock(id="first", start_s=float(start), duration_s=float(first_duration), rf_shape_id="first"),
            ExportBlock(id="second", start_s=float(start + first_duration), duration_s=float(second_duration), rf_shape_id="second"),
        ),
    )
    assert len(export.blocks) == 2


def test_differential_legacy_export_layout_would_accept_newly_rejected_overlap():
    shape = _rf(samples=(1.0,) * 20)
    blocks = (
        ExportBlock(id="first", start_s=0, duration_s=20e-6, rf_shape_id="rf"),
        ExportBlock(id="second", start_s=10e-6, duration_s=20e-6, rf_shape_id="rf"),
    )
    assert LegacyExportLayout.accepts(shapes=(shape,), blocks=blocks)["blocks"] == blocks
    with pytest.raises(ValidationError, match="overlapping rf channel"):
        _export(shapes=(shape,), blocks=blocks)


def test_shadow_walkthrough_lowered_sequence_export_and_transport_roundtrip():
    """Real path: valid executable IR exports and survives transported JSON."""
    executable = ExecutableSequenceIR(
        logical_sequence_id="shadow",
        scanner_profile="research-3t@1.0.0",
        duration_s=40e-6,
        blocks=(
            ExecutableBlock(
                id="rf",
                start_s=0,
                duration_s=2e-6,
                rf=RfWaveform(samples_ut=(1.0, 1.0), phase_rad=(0.0, 0.0), raster_s=1e-6),
            ),
            ExecutableBlock(
                id="gx",
                start_s=10e-6,
                duration_s=20e-6,
                gradients=(GradientWaveform(axis="gx", samples_mt_m=(0.0, 1.0), raster_s=10e-6),),
            ),
        ),
    )
    export = build_export_ir(executable)
    assert ExportIR.model_validate_json(export.model_dump_json()) == export
