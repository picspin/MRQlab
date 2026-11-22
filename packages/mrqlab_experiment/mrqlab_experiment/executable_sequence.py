from __future__ import annotations

import math
from decimal import Decimal
from typing import Any, Literal, get_args, get_origin

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SequenceModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def reject_boolean_numbers(cls, data: Any) -> Any:
        """Keep JSON booleans from being coerced into physical numeric values.

        Python considers ``bool`` an ``int`` subtype. Pydantic consequently
        accepts ``true`` for ordinary float/int fields unless the transport
        boundary rejects it before coercion. This recursively covers tuples
        of samples as well as scalar timings and counts.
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


def _finite(values: tuple[float, ...], label: str) -> tuple[float, ...]:
    if not all(math.isfinite(value) for value in values):
        raise ValueError(f"{label} samples must be finite")
    return values


class RfWaveform(SequenceModel):
    samples_ut: tuple[float, ...]
    phase_rad: tuple[float, ...]
    raster_s: float = Field(gt=0)
    carrier_offset_hz: float = 0.0

    @model_validator(mode="after")
    def valid_samples(self):
        _finite(self.samples_ut, "RF amplitude")
        _finite(self.phase_rad, "RF phase")
        if not self.samples_ut or len(self.samples_ut) != len(self.phase_rad):
            raise ValueError("RF amplitude and phase sample counts must match")
        return self


class GradientWaveform(SequenceModel):
    axis: Literal["gx", "gy", "gz"]
    samples_mt_m: tuple[float, ...]
    raster_s: float = Field(gt=0)

    @model_validator(mode="after")
    def valid_samples(self):
        _finite(self.samples_mt_m, "gradient")
        if len(self.samples_mt_m) < 2:
            raise ValueError("gradient waveform requires at least two samples")
        return self


class AdcWindow(SequenceModel):
    delay_s: float = Field(ge=0)
    dwell_s: float = Field(gt=0)
    sample_count: int = Field(gt=0)
    frequency_offset_hz: float = 0.0
    phase_offset_rad: float = 0.0


class LogicalBlock(SequenceModel):
    id: str = Field(min_length=1)
    start_s: float = Field(ge=0)
    rf: RfWaveform | None = None
    gradients: tuple[GradientWaveform, ...] = ()
    adc: AdcWindow | None = None

    @model_validator(mode="after")
    def unique_gradient_axes(self):
        axes = [gradient.axis for gradient in self.gradients]
        if len(axes) != len(set(axes)):
            raise ValueError(
                "a logical block may contain at most one waveform per gradient axis"
            )
        if self.rf is None and not self.gradients and self.adc is None:
            raise ValueError("logical block must contain RF, gradient, or ADC content")
        return self


class LogicalSequenceIR(SequenceModel):
    schema_version: Literal["1.0"] = "1.0"
    id: str = Field(min_length=1)
    duration_s: float = Field(gt=0)
    blocks: tuple[LogicalBlock, ...]

    @model_validator(mode="after")
    def unique_block_ids(self):
        ids = [block.id for block in self.blocks]
        if len(ids) != len(set(ids)):
            raise ValueError("logical block ids must be unique")
        return self

    @model_validator(mode="after")
    def authored_content_within_duration(self):
        """Keep authored content inside the declared logical envelope.

        A ``LogicalSequenceIR`` can be constructed or deserialized without
        passing through ``lower_sequence``, so the model itself must reject a
        block whose authored RF, gradient, or ADC content — or start time —
        ends past ``duration_s``. This is the same transport-boundary bypass the
        executable and export IR models already close. Only authored content is
        considered here: profile-dependent effects such as raster quantization,
        ADC dead time, the RF dead/ringdown guard, amplitude/slew limits, and
        post-quantization collisions remain ``lower_sequence(profile)``
        responsibilities and are deliberately not folded into this model.
        """
        duration = Decimal(str(self.duration_s))
        for block in self.blocks:
            start = Decimal(str(block.start_s))
            ends = [start]
            if block.rf is not None:
                ends.append(
                    start + len(block.rf.samples_ut) * Decimal(str(block.rf.raster_s))
                )
            for gradient in block.gradients:
                ends.append(
                    start
                    + len(gradient.samples_mt_m) * Decimal(str(gradient.raster_s))
                )
            if block.adc is not None:
                ends.append(
                    start
                    + Decimal(str(block.adc.delay_s))
                    + Decimal(str(block.adc.dwell_s)) * block.adc.sample_count
                )
            if max(ends) > duration:
                raise ValueError(
                    f"logical block {block.id!r} content exceeds the sequence duration"
                )
        return self


class ExecutableBlock(SequenceModel):
    id: str
    start_s: float = Field(ge=0)
    duration_s: float = Field(gt=0)
    rf: RfWaveform | None = None
    gradients: tuple[GradientWaveform, ...] = ()
    adc: AdcWindow | None = None

    @model_validator(mode="after")
    def content_fits_the_block(self):
        """Reject content that outlasts the block or duplicates a gradient axis.

        ``lower_sequence`` derives ``duration_s`` from this content, so a
        transported or hand-built executable IR is the only place these can
        disagree. The logical block already forbids duplicate axes; the
        executable block must too, or a deserialized IR bypasses it.
        """
        axes = [gradient.axis for gradient in self.gradients]
        if len(axes) != len(set(axes)):
            raise ValueError(
                "an executable block may contain at most one waveform per gradient axis"
            )
        if self.rf is not None:
            rf_end = len(self.rf.samples_ut) * self.rf.raster_s
            if rf_end > self.duration_s:
                raise ValueError("RF waveform exceeds the block duration")
        for gradient in self.gradients:
            if len(gradient.samples_mt_m) * gradient.raster_s > self.duration_s:
                raise ValueError("gradient waveform exceeds the block duration")
        if self.adc is not None:
            adc_end = self.adc.delay_s + self.adc.dwell_s * self.adc.sample_count
            if adc_end > self.duration_s:
                raise ValueError("ADC window extends past the block duration")
        return self


def _block_channels(block: ExecutableBlock):
    """Half-open [start, end) Decimal intervals per physical channel for one block.

    Decimal timing mirrors ``lower_sequence`` so exactly adjacent intervals are
    not falsely rejected by a floating-point sum (for example three 10 us samples
    ending at 30 us meeting a block that starts at 30 us).
    """
    start = Decimal(str(block.start_s))
    if block.rf is not None:
        end = start + len(block.rf.samples_ut) * Decimal(str(block.rf.raster_s))
        yield "rf", start, end
    for gradient in block.gradients:
        end = start + len(gradient.samples_mt_m) * Decimal(str(gradient.raster_s))
        yield gradient.axis, start, end
    if block.adc is not None:
        adc_start = start + Decimal(str(block.adc.delay_s))
        adc_end = adc_start + Decimal(str(block.adc.dwell_s)) * block.adc.sample_count
        yield "adc", adc_start, adc_end


class ExecutableSequenceIR(SequenceModel):
    schema_version: Literal["1.0"] = "1.0"
    logical_sequence_id: str
    scanner_profile: str
    duration_s: float = Field(gt=0)
    blocks: tuple[ExecutableBlock, ...]
    timing_adjustments: tuple[str, ...] = ()

    @model_validator(mode="after")
    def valid_executable_layout(self):
        """Enforce the lowering invariants on any constructed or deserialized IR.

        ``lower_sequence`` checks unique ids, in-duration blocks, and same-channel
        collisions before returning; a JSON round-trip or direct construction
        bypasses that function, so the model re-checks them here. The same
        interval convention as the lowering pass is used: half-open Decimal
        intervals, so exactly adjacent same-channel events and concurrent
        distinct gradient axes pass.
        """
        ids = [block.id for block in self.blocks]
        if len(ids) != len(set(ids)):
            raise ValueError("unique block ids are required")
        duration = Decimal(str(self.duration_s))
        channels: dict[str, list[tuple[Decimal, Decimal, str]]] = {}
        for block in self.blocks:
            if Decimal(str(block.start_s)) + Decimal(str(block.duration_s)) > duration:
                raise ValueError(
                    f"block {block.id!r} extends past the sequence duration"
                )
            for channel, start, end in _block_channels(block):
                channels.setdefault(channel, []).append((start, end, block.id))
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
