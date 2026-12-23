from pathlib import Path

import pytest
from pydantic import ValidationError

from mrqlab_experiment.clinical_catalog import RESEARCH_3T
from mrqlab_experiment.executable_sequence import AdcWindow, GradientWaveform
from mrqlab_experiment.executable_sequence import (
    LogicalBlock,
    LogicalSequenceIR,
    RfWaveform,
)
from mrqlab_experiment.export_ir import (
    ExportBlock,
    ExportIR,
    ExportShape,
    ExportState,
    assess_export,
    build_export_ir,
)
from mrqlab_experiment.sequence_lowering import lower_sequence


def test_export_ir_deduplicates_shapes_and_stops_at_hardware_review():
    rf = RfWaveform(samples_ut=(0, 1, 0), phase_rad=(0, 0, 0), raster_s=1e-6)
    logical = LogicalSequenceIR(
        id="export",
        duration_s=0.01,
        blocks=(
            LogicalBlock(id="a", start_s=0, rf=rf),
            LogicalBlock(id="b", start_s=0.001, rf=rf),
        ),
    )
    export_ir = build_export_ir(lower_sequence(logical, RESEARCH_3T))
    assert len(export_ir.shapes) == 1
    assert export_ir.blocks[0].rf_shape_id == export_ir.blocks[1].rf_shape_id
    assessment = assess_export(export_ir, target_profile_valid=True)
    assert assessment.states == (
        ExportState.SIMULATION_VALID,
        ExportState.IR_VALID,
        ExportState.EXPORTABLE,
        ExportState.TARGET_PROFILE_VALID,
        ExportState.HARDWARE_REVIEW_REQUIRED,
    )


def test_frontend_and_kernel_do_not_gain_a_pulseq_adapter_in_b_core():
    assert not Path("apps/web/lib/pulseq.ts").exists()
    assert not Path(
        "packages/mrqlab_experiment/mrqlab_experiment/pulseq_adapter.py"
    ).exists()


def test_export_shape_preserves_gradient_axis_in_hash():
    logical = LogicalSequenceIR(id="axis-hash", duration_s=.01, blocks=(LogicalBlock(
        id="g", start_s=0,
        gradients=(
            GradientWaveform(axis="gx", samples_mt_m=(0, 1), raster_s=10e-6),
            GradientWaveform(axis="gy", samples_mt_m=(0, 1), raster_s=10e-6),
        ),
    ),))
    export_ir = build_export_ir(lower_sequence(logical, RESEARCH_3T))
    assert len(export_ir.shapes) == 2
    shape_axes = {s.axis for s in export_ir.shapes}
    assert shape_axes == {"gx", "gy"}


def test_export_ir_carries_total_sequence_duration_and_rf_carrier_offset():
    rf = RfWaveform(samples_ut=(1, 1), phase_rad=(0, 0), raster_s=1e-6, carrier_offset_hz=500.0)
    logical = LogicalSequenceIR(id="export-dur", duration_s=0.02, blocks=(LogicalBlock(id="a", start_s=0, rf=rf),))
    export_ir = build_export_ir(lower_sequence(logical, RESEARCH_3T))
    assert export_ir.duration_s == 0.02
    assert export_ir.shapes[0].carrier_offset_hz == 500.0


def _rf_shape(shape_id="rf", samples=(0.0, 1.0, 0.0), phase=(0.0, 0.0, 0.0)):
    return ExportShape(id=shape_id, kind="rf", axis="rf", samples=samples, phase=phase, raster_s=1e-6)


def _gradient_shape(shape_id="gx"):
    return ExportShape(id=shape_id, kind="gradient", axis="gx", samples=(0.0, 1.0), raster_s=10e-6)


def test_export_models_reject_non_finite_timing_offsets_and_samples():
    # The executable IR rejects non-finite values; the export IR must too, or a
    # NaN/inf export can still be assessed EXPORTABLE.
    with pytest.raises(ValidationError, match="finite"):
        ExportIR(source_logical_sequence_id="x", scanner_profile="p", duration_s=float("inf"), shapes=(), blocks=())
    with pytest.raises(ValidationError, match="finite"):
        ExportBlock(id="b", start_s=float("nan"), duration_s=1e-6)
    with pytest.raises(ValidationError, match="finite"):
        ExportShape(id="s", kind="rf", axis="rf", samples=(float("inf"),), phase=(0.0,), raster_s=1e-6)
    with pytest.raises(ValidationError, match="finite"):
        ExportShape(id="s", kind="rf", axis="rf", samples=(0.0,), phase=(float("nan"),), raster_s=1e-6)
    with pytest.raises(ValidationError, match="finite"):
        ExportShape(id="s", kind="rf", axis="rf", samples=(0.0,), phase=(0.0,), raster_s=1e-6, carrier_offset_hz=float("inf"))


def test_export_models_enforce_shape_kind_sample_contract():
    with pytest.raises(ValidationError, match="phase"):
        _rf_shape(samples=(0.0, 1.0, 0.0), phase=(0.0,))
    with pytest.raises(ValidationError, match="phase"):
        ExportShape(id="g", kind="gradient", axis="gx", samples=(0.0, 1.0), phase=(0.0, 0.0), raster_s=10e-6)
    with pytest.raises(ValidationError, match="axis"):
        ExportShape(id="s", kind="rf", axis="gx", samples=(0.0, 1.0), phase=(0.0, 0.0), raster_s=1e-6)
    with pytest.raises(ValidationError, match="axis"):
        ExportShape(id="s", kind="gradient", axis="rf", samples=(0.0, 1.0), raster_s=10e-6)


def test_export_ir_rejects_dangling_duplicate_and_mismatched_shape_references():
    with pytest.raises(ValidationError, match="unknown shape"):
        ExportIR(
            source_logical_sequence_id="x", scanner_profile="p", duration_s=0.01, shapes=(),
            blocks=(ExportBlock(id="b", start_s=0, duration_s=1e-6, rf_shape_id="missing"),),
        )
    with pytest.raises(ValidationError, match="duplicate"):
        ExportIR(
            source_logical_sequence_id="x", scanner_profile="p", duration_s=0.01,
            shapes=(_gradient_shape("dup"), _gradient_shape("dup")), blocks=(),
        )
    # An rf reference that resolves to a gradient shape is a kind mismatch.
    with pytest.raises(ValidationError, match="kind"):
        ExportIR(
            source_logical_sequence_id="x", scanner_profile="p", duration_s=0.01,
            shapes=(_gradient_shape("g"),),
            blocks=(ExportBlock(id="b", start_s=0, duration_s=1e-6, rf_shape_id="g"),),
        )
    # Two gradient references resolving to the same axis collide in one block.
    with pytest.raises(ValidationError, match="axis"):
        ExportIR(
            source_logical_sequence_id="x", scanner_profile="p", duration_s=0.01,
            shapes=(_gradient_shape("g"),),
            blocks=(ExportBlock(id="b", start_s=0, duration_s=20e-6, gradient_shape_ids=("g", "g")),),
        )


def test_export_ir_rejects_blocks_and_adc_extending_past_declared_duration():
    with pytest.raises(ValidationError, match="duration"):
        ExportIR(
            source_logical_sequence_id="x", scanner_profile="p", duration_s=1e-6, shapes=(),
            blocks=(ExportBlock(id="b", start_s=0, duration_s=1e-3),),
        )
    with pytest.raises(ValidationError, match="duration"):
        ExportIR(
            source_logical_sequence_id="x", scanner_profile="p", duration_s=0.01, shapes=(),
            blocks=(ExportBlock(
                id="b", start_s=0, duration_s=1e-6,
                adc=AdcWindow(delay_s=0, dwell_s=1e-6, sample_count=100),
            ),),
        )
    # A block that starts at or after zero but ends past the duration is rejected
    # by the container; a negative start is already rejected on the block itself.
    with pytest.raises(ValidationError, match="duration"):
        ExportIR(
            source_logical_sequence_id="x", scanner_profile="p", duration_s=0.01, shapes=(),
            blocks=(ExportBlock(id="b", start_s=1e-6, duration_s=0.01),),
        )
    with pytest.raises(ValidationError, match="greater than or equal to 0"):
        ExportBlock(id="b", start_s=-1e-6, duration_s=1e-6)


def test_export_ir_accepts_a_valid_reference_and_still_assesses_exportable():
    export_ir = ExportIR(
        source_logical_sequence_id="x", scanner_profile="p", duration_s=0.01,
        shapes=(_rf_shape("rf"), _gradient_shape("gx")),
        blocks=(ExportBlock(id="b", start_s=0, duration_s=20e-6, rf_shape_id="rf", gradient_shape_ids=("gx",)),),
    )
    assert assess_export(export_ir, target_profile_valid=False).states == (
        ExportState.SIMULATION_VALID,
        ExportState.IR_VALID,
        ExportState.EXPORTABLE,
    )


def test_export_ir_accepts_adjacent_block_at_exact_duration_boundary():
    # Half-open intervals: a block ending exactly at the declared duration is valid.
    export_ir = ExportIR(
        source_logical_sequence_id="x", scanner_profile="p", duration_s=2e-6, shapes=(),
        blocks=(ExportBlock(id="b", start_s=1e-6, duration_s=1e-6),),
    )
    assert export_ir.duration_s == 2e-6
