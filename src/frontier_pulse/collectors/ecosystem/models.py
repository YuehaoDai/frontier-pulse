"""Normalized ecosystem observations. Upstream HTML/XML and bodies stay in memory."""

from datetime import datetime, timedelta
from typing import Literal, Self

from pydantic import AwareDatetime, model_validator

from ...publication.schema import (
    Count,
    DeltaWindow,
    EventKind,
    Evidence,
    HttpsUrl,
    Id,
    IssueCode,
    Record,
    UtcTime,
)


class Signal(Record):
    url: HttpsUrl
    name: str
    title: str
    summary: str
    evidence: Evidence
    repository: str | None = None
    tool_url: HttpsUrl | None = None
    category_id: Id | None = None
    event_kind: EventKind | None = None
    version: str | None = None
    revision: str | None = None
    counter: Count | None = None
    rescan: bool = False
    stars: Count | None = None
    stars_delta: int | None = None
    delta_window: DeltaWindow | None = None
    forks: Count | None = None
    language: str | None = None
    license: str | None = None
    topics: list[str] | None = None
    pushed_at: UtcTime | None = None
    created_at: UtcTime | None = None
    fork: bool | None = None
    readme: str | None = None
    comments: Count | None = None
    highlights: list[str] | None = None


class SourceResult(Record):
    source_id: Id
    observed_at: AwareDatetime
    status: Literal["ok", "degraded", "failed"] = "ok"
    issue_code: IssueCode | None = None
    signals: tuple[Signal, ...] = ()
    sitemap: dict[HttpsUrl, str | None] | None = None

    @model_validator(mode="after")
    def consistent_result(self) -> Self:
        if (self.status == "ok") != (self.issue_code is None):
            raise ValueError("source status must agree with issue code")
        if self.status == "failed" and (self.signals or self.sitemap is not None):
            raise ValueError("failed sources cannot contain observations")
        if any(signal.evidence.source_id != self.source_id for signal in self.signals):
            raise ValueError("signal provenance must agree with source ID")
        return self


class Observation(Record):
    source_id: Id
    identity: str
    first_seen_at: AwareDatetime
    last_seen_at: AwareDatetime
    last_checked_at: AwareDatetime | None = None
    status: Literal["pending", "confirmed"] = "pending"
    signal: Signal
    verification: Signal | None = None

    def is_due(self, at: datetime, delay: timedelta) -> bool:
        last_check = self.last_checked_at or self.first_seen_at
        return self.status == "pending" and at - last_check >= delay
