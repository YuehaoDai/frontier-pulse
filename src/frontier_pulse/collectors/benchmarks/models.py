"""Typed data exchanged by the benchmark collectors, storage, and consumers."""

from datetime import UTC, timedelta
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from ...config.models import Identifier, NonEmptyText, SourceUrl

Rate = Annotated[float, Field(ge=0, le=100)]
NonNegative = Annotated[float, Field(ge=0)]
Rank = Annotated[int, Field(ge=1)]
ScoreUnit = Literal["percent", "index", "elo"]
Metadata = dict[str, str | int | float | bool | None]


class BenchmarkLayer(StrEnum):
    MODEL = "model"
    CODING_AGENT = "coding_agent"
    HARNESS = "harness"


class _StrictModel(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", allow_inf_nan=False, hide_input_in_errors=True
    )


class BenchmarkRow(_StrictModel):
    model_name: NonEmptyText | None = None
    harness_name: NonEmptyText | None = None
    effort: NonEmptyText | None = None
    rank: Rank | None = None
    score: float
    score_unit: ScoreUnit
    pass_rate: Rate | None = None
    cost_usd: NonNegative | None = None
    duration_seconds: NonNegative | None = None
    cache_hit_rate: Rate | None = None
    output_tokens: NonNegative | None = None
    raw_metadata: Annotated[Metadata, Field(max_length=24)] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_score_scale(self) -> Self:
        if self.score_unit == "percent" and not 0 <= self.score <= 100:
            raise ValueError("percent scores must be between 0 and 100")
        return self


def _to_utc(value: AwareDatetime) -> AwareDatetime:
    if value.utcoffset() != timedelta(0):
        raise ValueError("observed_at must be in UTC")
    return value.astimezone(UTC)


class BenchmarkEntry(BenchmarkRow):
    domain: Identifier
    source_id: Identifier
    source_url: SourceUrl
    observed_at: AwareDatetime
    board_version: NonEmptyText
    layer: BenchmarkLayer
    entity_key: NonEmptyText
    rank: Rank

    _utc = field_validator("observed_at")(_to_utc)

    @property
    def identity(self) -> tuple[str, str, str]:
        """Configuration identity within a board, preserving effort and known variants."""
        return self.entity_key, self.effort or "", str(self.raw_metadata.get("variant") or "")

    @property
    def sub_benchmark(self) -> str:
        if self.source_id == "benchmark_almanac":
            return str(self.raw_metadata.get("sub_benchmark") or self.board_version.split(":")[0])
        return ""

    @model_validator(mode="after")
    def check_layer(self) -> Self:
        if self.layer != BenchmarkLayer.HARNESS and self.model_name is None:
            raise ValueError("model and coding_agent entries require model_name")
        if (self.layer == BenchmarkLayer.MODEL) != (self.harness_name is None):
            raise ValueError("harness_name must match the benchmark layer")
        return self


class SourceFetchResult(_StrictModel):
    source_id: Identifier
    source_url: SourceUrl
    layer: BenchmarkLayer
    status: Literal["ok", "failed"]
    observed_at: AwareDatetime
    board_version: NonEmptyText | None = None
    entries: list[BenchmarkEntry] = Field(default_factory=list)
    http_status: Annotated[int, Field(ge=100, le=599)] | None = None
    error: NonEmptyText | None = None

    _utc = field_validator("observed_at")(_to_utc)

    @model_validator(mode="after")
    def check_result(self) -> Self:
        if self.status == "failed":
            if self.entries or not self.error:
                raise ValueError("failed attempts require an error and empty entries")
            return self
        if not self.entries or not self.board_version or self.error is not None:
            raise ValueError("successful attempts require a version, entries, and no error")
        signature = (
            self.source_id,
            self.source_url,
            self.layer,
            self.board_version,
            self.observed_at,
        )
        for entry in self.entries:
            if signature != (
                entry.source_id,
                entry.source_url,
                entry.layer,
                entry.board_version,
                entry.observed_at,
            ):
                raise ValueError("entries must match their source attempt")
        identities = {(entry.sub_benchmark, entry.identity) for entry in self.entries}
        if len(identities) != len(self.entries):
            raise ValueError("duplicate configuration within a board")
        if len({entry.domain for entry in self.entries}) != 1:
            raise ValueError("all entries must belong to one domain")
        return self
