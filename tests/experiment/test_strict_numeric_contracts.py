"""Regression and generative checks for physical-number boolean rejection.

Python treats ``bool`` as an ``int`` subtype. The old Pydantic contracts therefore
silently rewrote signed/serialized JSON ``true`` into physical ``1`` values. The
sequence and export IR boundaries must reject that representation before coercion.
"""
from typing import Annotated

import pytest
from hypothesis import given, strategies as st
from pydantic import BaseModel, ValidationError

from mrqlab_experiment.executable_sequence import (
    AdcWindow,
    ExecutableBlock,
    ExecutableSequenceIR,
    GradientWaveform,
    LogicalBlock,
    LogicalSequenceIR,
    RfWaveform,
)
from mrqlab_experiment.clinical_catalog import RESEARCH_3T
from mrqlab_experiment.export_ir import ExportBlock, ExportIR, ExportShape, build_export_ir
from mrqlab_experiment.sequence_lowering import lower_sequence


class LegacyPhysicalValues(BaseModel):
    """The pre-hardening Pydantic coercion behavior, frozen as a baseline."""

    scalar: float
    count: int


@pytest.mark.parametrize(
    "label, build",
    [
        ("RF samples", lambda: RfWaveform(samples_ut=(True,), phase_rad=(0,), raster_s=1e-6)),
        ("RF phase", lambda: RfWaveform(samples_ut=(0,), phase_rad=(False,), raster_s=1e-6)),
        ("RF raster", lambda: RfWaveform(samples_ut=(0,), phase_rad=(0,), raster_s=True)),
        ("gradient samples", lambda: GradientWaveform(axis="gx", samples_mt_m=(False, 1), raster_s=1e-6)),
        ("gradient raster", lambda: GradientWaveform(axis="gx", samples_mt_m=(0, 1), raster_s=True)),
        ("ADC delay", lambda: AdcWindow(delay_s=True, dwell_s=1e-6, sample_count=1)),
        ("ADC dwell", lambda: AdcWindow(delay_s=0, dwell_s=True, sample_count=1)),
        ("ADC count", lambda: AdcWindow(delay_s=0, dwell_s=1e-6, sample_count=True)),
        ("logical block start", lambda: LogicalBlock(id="b", start_s=True, adc=AdcWindow(delay_s=0, dwell_s=1e-6, sample_count=1))),
        ("logical sequence duration", lambda: LogicalSequenceIR(id="s", duration_s=True, blocks=())),
        ("executable block start", lambda: ExecutableBlock(id="b", start_s=True, duration_s=1e-6)),
        ("executable block duration", lambda: ExecutableBlock(id="b", start_s=0, duration_s=True)),
        ("executable sequence duration", lambda: ExecutableSequenceIR(logical_sequence_id="s", scanner_profile="p", duration_s=True, blocks=())),
        ("export shape samples", lambda: ExportShape(id="g", kind="gradient", axis="gx", samples=(False, 1), raster_s=1e-6)),
        ("export shape phase", lambda: ExportShape(id="r", kind="rf", axis="rf", samples=(0,), phase=(True,), raster_s=1e-6)),
        ("export shape raster", lambda: ExportShape(id="g", kind="gradient", axis="gx", samples=(0, 1), raster_s=True)),
        ("export block start", lambda: ExportBlock(id="b", start_s=True, duration_s=1e-6)),
        ("export block duration", lambda: ExportBlock(id="b", start_s=0, duration_s=True)),
        ("export IR duration", lambda: ExportIR(source_logical_sequence_id="s", scanner_profile="p", duration_s=True, shapes=(), blocks=())),
    ],
)
def test_physical_numeric_contracts_reject_constructor_booleans(label, build):
    with pytest.raises(ValidationError, match="boolean"):
        build()


def test_physical_numeric_contracts_reject_boolean_json_mappings_recursively():
    with pytest.raises(ValidationError, match="boolean"):
        ExecutableSequenceIR.model_validate(
            {
                "logical_sequence_id": "s",
                "scanner_profile": "p",
                "duration_s": 1e-3,
                "blocks": [
                    {
                        "id": "g",
                        "start_s": 0,
                        "duration_s": 2e-6,
                        "gradients": [
                            {"axis": "gx", "samples_mt_m": [False, 1], "raster_s": 1e-6}
                        ],
                    }
                ],
            }
        )
    with pytest.raises(ValidationError, match="boolean"):
        ExportIR.model_validate(
            {
                "source_logical_sequence_id": "s",
                "scanner_profile": "p",
                "duration_s": 1e-3,
                "shapes": [
                    {
                        "id": "g",
                        "kind": "gradient",
                        "axis": "gx",
                        "samples": [False, 1],
                        "raster_s": 1e-6,
                    }
                ],
                "blocks": [],
            }
        )


@given(st.lists(st.booleans(), min_size=1, max_size=16))
def test_any_boolean_waveform_samples_are_rejected(values):
    """Property: every boolean-bearing physical waveform is invalid."""
    with pytest.raises(ValidationError, match="boolean"):
        RfWaveform(
            samples_ut=tuple(values),
            phase_rad=(0.0,) * len(values),
            raster_s=1e-6,
        )


def test_differential_legacy_coercion_baseline_is_not_the_new_contract():
    """The old coercive path yielded physical ones; the new path must reject."""
    legacy = LegacyPhysicalValues(scalar=True, count=True)
    assert legacy.model_dump() == {"scalar": 1.0, "count": 1}
    with pytest.raises(ValidationError, match="boolean"):
        AdcWindow(delay_s=0, dwell_s=1e-6, sample_count=True)


def test_shadow_walkthrough_real_sequence_to_export_round_trip():
    """Shadow walkthrough: accepted physical input survives the entire B flow."""
    logical = LogicalSequenceIR(
        id="shadow-sequence",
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
                id="readout-gradient",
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
