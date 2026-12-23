from __future__ import annotations

import hashlib
import json
import math
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal, get_args, get_origin

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .executable_sequence import AdcWindow, ExecutableSequenceIR


class ExportState(StrEnum):
    SIMULATION_VALID = "SIMULATION_VALID"
    IR_VALID = "IR_VALID"
    EXPORTABLE = "EXPORTABLE"
    TARGET_PROFILE_VALID = "TARGET_PROFILE_VALID"
    HARDWARE_REVIEW_REQUIRED = "HARDWARE_REVIEW_REQUIRED"


class ExportModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def reject_boolean_numbers(cls, data: Any) -> Any:
        """Reject JSON booleans before Pydantic can coerce them to 0/1.

        Export IR is a serializable physical boundary. Scalar timing values and
        sample arrays must preserve the same representation contract as the
        executable IR rather than treating JSON ``true`` as a physical value.
        """
        if isinstance(data, dict):
            for name, field in cls.model_fields.items():
                if name in data and _numeric_field(field.annotation) and _contains_boolean(data[name]):
                    raise ValueError(f"{name} must be a number, not a boolean")
        return data


def _numeric_field(annotation: Any) -> bool:
    if annotation in (float, int):
        return True
    origin = get_origin(annotation)
    if origin is tuple:
        args = get_args(annotation)
        return bool(args) and args[0] in (float, int)
    return False


def _contains_boolean(value: Any) -> bool:
    if isinstance(value, bool):
        return True
    if isinstance(value, (list, tuple)):
        return any(_contains_boolean(item) for item in value)
    return False


def _finite(values: tuple[float, ...], label: str) -> None:
    if not all(math.isfinite(value) for value in values):
        raise ValueError(f"{label} samples must be finite")


class ExportShape(ExportModel):
    id: str
    kind: Literal["rf", "gradient"]
    axis: Literal["rf", "gx", "gy", "gz"] = "rf"
    samples: tuple[float, ...]
    phase: tuple[float, ...] = ()
    raster_s: float = Field(gt=0)
    carrier_offset_hz: float = 0.0

    @model_validator(mode="after")
    def consistent_kind_and_samples(self):
        _finite(self.samples, "shape")
        _finite(self.phase, "shape phase")
        if not self.samples:
            raise ValueError("export shape requires at least one sample")
        if self.kind == "rf":
            if self.axis != "rf":
                raise ValueError(f"an rf shape must use the rf axis, got {self.axis!r}")
            if len(self.phase) != len(self.samples):
                raise ValueError("rf shape phase and sample counts must match")
        else:
            if self.axis == "rf":
                raise ValueError("a gradient shape must name a gradient axis")
            if self.phase:
                raise ValueError("a gradient shape carries no rf phase samples")
        return self


class ExportBlock(ExportModel):
    id: str
    start_s: float = Field(ge=0)
    duration_s: float = Field(gt=0)
    rf_shape_id: str | None = None
    gradient_shape_ids: tuple[str, ...] = ()
    adc: AdcWindow | None = None

    @model_validator(mode="after")
    def adc_within_block_duration(self):
        if self.adc is not None:
            adc_end = self.adc.delay_s + self.adc.dwell_s * self.adc.sample_count
            if adc_end > self.duration_s:
                raise ValueError("ADC window extends past the block duration")
        return self


class ExportIR(ExportModel):
    schema_version: Literal["1.0"] = "1.0"
    source_logical_sequence_id: str
    scanner_profile: str
    duration_s: float = Field(gt=0)
    shapes: tuple[ExportShape, ...]
    blocks: tuple[ExportBlock, ...]

    @model_validator(mode="after")
    def consistent_shape_references(self):
        """Validate transport-side content extents and physical-channel layout.

        An ExportIR can be built from JSON rather than ``build_export_ir``. Its
        referenced shapes must therefore fit each block and retain the lowered
        executable IR's same-channel half-open Decimal collision rule.
        """
        by_id = {}
        for shape in self.shapes:
            if shape.id in by_id:
                raise ValueError(f"duplicate shape id {shape.id!r}")
            by_id[shape.id] = shape
        block_ids = [block.id for block in self.blocks]
        if len(block_ids) != len(set(block_ids)):
            raise ValueError("unique block ids are required")
        channels: dict[str, list[tuple[Decimal, Decimal, str]]] = {}
        for block in self.blocks:
            if block.start_s + block.duration_s > self.duration_s:
                raise ValueError(
                    f"block {block.id!r} extends past the sequence duration"
                )
            start = Decimal(str(block.start_s))
            duration = Decimal(str(block.duration_s))
            if block.rf_shape_id is not None:
                shape = by_id.get(block.rf_shape_id)
                if shape is None:
                    raise ValueError(f"unknown shape {block.rf_shape_id!r}")
                if shape.kind != "rf":
                    raise ValueError(
                        f"rf reference {block.rf_shape_id!r} is not an rf kind shape"
                    )
                end = Decimal(len(shape.samples)) * Decimal(str(shape.raster_s))
                if end > duration:
                    raise ValueError("RF shape exceeds the block duration")
                channels.setdefault("rf", []).append((start, start + end, block.id))
            axes = set()
            for shape_id in block.gradient_shape_ids:
                shape = by_id.get(shape_id)
                if shape is None:
                    raise ValueError(f"unknown shape {shape_id!r}")
                if shape.kind != "gradient":
                    raise ValueError(
                        f"gradient reference {shape_id!r} is not a gradient kind shape"
                    )
                if shape.axis in axes:
                    raise ValueError(
                        f"block {block.id!r} drives axis {shape.axis!r} twice"
                    )
                axes.add(shape.axis)
                end = Decimal(len(shape.samples)) * Decimal(str(shape.raster_s))
                if end > duration:
                    raise ValueError("gradient shape exceeds the block duration")
                channels.setdefault(shape.axis, []).append((start, start + end, block.id))
            if block.adc is not None:
                adc_start = start + Decimal(str(block.adc.delay_s))
                adc_end = adc_start + Decimal(str(block.adc.dwell_s)) * block.adc.sample_count
                channels.setdefault("adc", []).append((adc_start, adc_end, block.id))
        for channel, intervals in channels.items():
            intervals.sort(key=lambda item: (item[0], item[1], item[2]))
            for (_, previous_end, previous_id), (start, _, block_id) in zip(
                intervals, intervals[1:]
            ):
                if start < previous_end:
                    raise ValueError(
                        f"overlapping {channel} channel in blocks "
                        f"{previous_id!r} and {block_id!r}"
                    )
        return self


class ExportAssessment(ExportModel):
    states: tuple[ExportState, ...]
    messages: tuple[str, ...]


def _shape_id(
    kind: str,
    axis: str,
    samples: tuple[float, ...],
    phase: tuple[float, ...],
    raster_s: float,
    carrier_offset_hz: float = 0.0,
) -> str:
    raw = json.dumps([kind, axis, samples, phase, raster_s, carrier_offset_hz], separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def build_export_ir(sequence: ExecutableSequenceIR) -> ExportIR:
    shapes = {}
    blocks = []
    for block in sequence.blocks:
        rf_id = None
        if block.rf is not None:
            rf_id = _shape_id(
                "rf", "rf", block.rf.samples_ut, block.rf.phase_rad, block.rf.raster_s, block.rf.carrier_offset_hz
            )
            shapes[rf_id] = ExportShape(
                id=rf_id,
                kind="rf",
                axis="rf",
                samples=block.rf.samples_ut,
                phase=block.rf.phase_rad,
                raster_s=block.rf.raster_s,
                carrier_offset_hz=block.rf.carrier_offset_hz,
            )
        gradient_ids = []
        for gradient in block.gradients:
            shape_id = _shape_id(
                "gradient", gradient.axis, gradient.samples_mt_m, (), gradient.raster_s, 0.0
            )
            shapes[shape_id] = ExportShape(
                id=shape_id,
                kind="gradient",
                axis=gradient.axis,
                samples=gradient.samples_mt_m,
                raster_s=gradient.raster_s,
                carrier_offset_hz=0.0,
            )
            gradient_ids.append(shape_id)
        blocks.append(
            ExportBlock(
                id=block.id,
                start_s=block.start_s,
                duration_s=block.duration_s,
                rf_shape_id=rf_id,
                gradient_shape_ids=tuple(gradient_ids),
                adc=block.adc,
            )
        )
    return ExportIR(
        source_logical_sequence_id=sequence.logical_sequence_id,
        scanner_profile=sequence.scanner_profile,
        duration_s=sequence.duration_s,
        shapes=tuple(shapes[key] for key in sorted(shapes)),
        blocks=tuple(blocks),
    )


def assess_export(
    export_ir: ExportIR, *, target_profile_valid: bool
) -> ExportAssessment:
    states = [
        ExportState.SIMULATION_VALID,
        ExportState.IR_VALID,
        ExportState.EXPORTABLE,
    ]
    messages = ["simulation and IR validation do not imply scanner safety"]
    if target_profile_valid:
        states.extend(
            (
                ExportState.TARGET_PROFILE_VALID,
                ExportState.HARDWARE_REVIEW_REQUIRED,
            )
        )
        messages.append("independent hardware review remains required")
    return ExportAssessment(states=tuple(states), messages=tuple(messages))
