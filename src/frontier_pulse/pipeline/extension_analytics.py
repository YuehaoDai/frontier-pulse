"""Deduplicate extension observations and rank compatible activity signals."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import islice, zip_longest
from typing import Literal

from pydantic import BaseModel

from ..collectors.extensions.models import (
    JEV_CATEGORY_REASON,
    ExtensionItem,
    ExtensionMetrics,
    SecurityAssessment,
)
from ..config.models import UNCATEGORIZED

_SOURCE_PRIORITY = {
    "official_mcp_registry": 0,
    "skills_sh_leaderboard": 0,
    "skills_sh_trending": 1,
    "smithery_skills": 2,
    "smithery_servers": 2,
    "mcp_toplist": 3,
}
_SECURITY_PRIORITY = {"red": 0, "green": 1, "yellow": 2, "unreviewed": 3}
_CHANGE_METRICS = ("total_installs", "activations")
_RANK_LIMIT = 20

ActivityCounter = Literal["total_installs", "activations"]


class MetricChange(BaseModel):
    metric: ActivityCounter
    source_id: str
    baseline_at: datetime
    previous: int
    current: int
    delta: int
    growth_rate: float | None


class ExtensionEvidence(BaseModel):
    canonical_id: str
    source_id: str
    source_url: str
    observed_at: datetime
    metrics: ExtensionMetrics
    security: SecurityAssessment


class ExtensionListing(ExtensionItem):
    observations: tuple[ExtensionEvidence, ...]
    metric_sources: dict[str, str]
    changes: tuple[MetricChange, ...]
    is_new: bool | None


class RankedExtension(BaseModel):
    canonical_id: str
    basis: Literal["cumulative", "snapshot_delta", "upstream_weekly", "upstream_recent", "new"]
    metric: Literal["total_installs", "weekly_installs", "recent_installs", "activations"] | None
    source_id: str
    value: int | None
    growth_rate: float | None = None


@dataclass(frozen=True)
class ExtensionAnalysis:
    items: tuple[ExtensionListing, ...]
    top_all_time: tuple[RankedExtension, ...]
    rising_stars: tuple[RankedExtension, ...]


def _repo_alias(item: ExtensionItem) -> tuple[str, str, str] | None:
    if item.extension_type != "mcp" or not item.repo_url:
        return None
    slug = item.canonical_id.rsplit("/", 1)[-1].removeprefix("mcp-").removesuffix("-mcp")
    return (item.domain, item.repo_url, slug) if slug else None


def group_extensions(items: Sequence[ExtensionItem]) -> dict[tuple[str, str], list[ExtensionItem]]:
    groups = defaultdict(list)
    for item in items:
        groups[(item.domain, item.canonical_id)].append(item)
    by_alias = defaultdict(list)
    for key, rows in groups.items():
        aliases = {alias for row in rows if (alias := _repo_alias(row)) is not None}
        if len(aliases) == 1:
            (alias,) = aliases
            by_alias[alias].append(key)
    mirrors = {"mcp:smithery.ai", "mcp:glama", "mcp:mcp.so"}
    for keys in by_alias.values():
        families = [
            prefix if (prefix := key[1].partition("/")[0]) in mirrors else "registry"
            for key in keys
        ]
        # Distinct IDs from the same catalog family cannot be resolved by this alias.
        if len(keys) < 2 or len(set(families)) != len(families):
            continue
        target = keys[families.index("registry")] if "registry" in families else min(keys)
        for key in keys:
            if key != target:
                groups[target].extend(groups.pop(key))
    return groups


def _merge_security(rows: Sequence[ExtensionItem]) -> SecurityAssessment:
    assessments = [row.security for row in rows]
    primary = min(assessments, key=lambda record: _SECURITY_PRIORITY[record.status])
    return SecurityAssessment(
        status=primary.status,
        is_verified=any(record.is_verified for record in assessments),
        has_public_repo=any(record.has_public_repo for record in assessments),
        verification_signals=tuple(
            dict.fromkeys(
                signal for record in assessments for signal in record.verification_signals
            )
        ),
        audit_signals=tuple(
            {
                (signal.provider, signal.url, signal.outcome): signal
                for record in assessments
                for signal in record.audit_signals
            }.values()
        ),
        risk_notes=primary.risk_notes,
    )


def _compare(row: ExtensionItem, previous: ExtensionItem) -> list[MetricChange]:
    age = row.observed_at - previous.observed_at
    if not timedelta(days=7) <= age <= timedelta(days=8):
        return []
    changes = []
    for metric in _CHANGE_METRICS:
        before, after = getattr(previous.metrics, metric), getattr(row.metrics, metric)
        if before is None or after is None:
            continue
        delta = after - before
        changes.append(
            MetricChange(
                metric=metric,
                source_id=row.source_id,
                baseline_at=previous.observed_at,
                previous=before,
                current=after,
                delta=delta,
                growth_rate=delta / before if before else None,
            )
        )
    return changes


def _merge(
    canonical_id: str,
    rows: list[ExtensionItem],
    previous: Mapping[tuple[str, str, str], ExtensionItem],
    baselines: Mapping[str, tuple[ExtensionItem, ...]],
    known_ids: set[tuple[str, str]],
    known_aliases: set[tuple[str, str, str]],
) -> ExtensionListing:
    rows.sort(
        key=lambda row: (
            _SOURCE_PRIORITY.get(row.source_id, 100),
            row.source_id,
            row.metrics.rank if row.metrics.rank is not None else float("inf"),
            row.canonical_id,
        )
    )
    primary = rows[0]
    metrics = {}
    metric_sources = {}
    changes = []
    for row in rows:
        for metric, value in row.metrics.model_dump(exclude_none=True).items():
            if metric not in metrics:
                metrics[metric], metric_sources[metric] = value, row.source_id
        if old := previous.get((row.domain, row.source_id, row.canonical_id)):
            changes.extend(_compare(row, old))
    classification = max(
        rows,
        key=lambda row: (
            row.category != UNCATEGORIZED and JEV_CATEGORY_REASON not in row.category_reasons,
            row.category_confidence,
        ),
    )
    known = any(
        (row.domain, row.canonical_id) in known_ids or _repo_alias(row) in known_aliases
        for row in rows
    )
    is_new = False if known else (True if all(row.source_id in baselines for row in rows) else None)
    return ExtensionListing(
        **{
            **primary.model_dump(),
            "canonical_id": canonical_id,
            "description": next((row.description for row in rows if row.description), ""),
            "repo_url": next((row.repo_url for row in rows if row.repo_url), None),
            "install_command": next(
                (row.install_command for row in rows if row.install_command), None
            ),
            "topics": tuple(dict.fromkeys(topic for row in rows for topic in row.topics)),
            "category": classification.category,
            "category_confidence": classification.category_confidence,
            "category_reasons": classification.category_reasons,
            "metrics": ExtensionMetrics(**metrics),
            "security": _merge_security(rows),
            "metric_sources": metric_sources,
            "changes": tuple(changes),
            "is_new": is_new,
            "observations": tuple(
                ExtensionEvidence(
                    canonical_id=row.canonical_id,
                    source_id=row.source_id,
                    source_url=row.source_url,
                    observed_at=row.observed_at,
                    metrics=row.metrics,
                    security=row.security,
                )
                for row in rows
            ),
        }
    )


def _all_time(item: ExtensionListing) -> RankedExtension | None:
    for metric in _CHANGE_METRICS:
        if (value := getattr(item.metrics, metric)) is not None:
            return RankedExtension(
                canonical_id=item.canonical_id,
                basis="cumulative",
                metric=metric,
                source_id=item.metric_sources[metric],
                value=value,
            )
    return None


def _rising(item: ExtensionListing) -> RankedExtension | None:
    # Prefer measured positive changes. Keep source-reported weekly and 24h activity explicit.
    for change in item.changes:
        if change.delta > 0:
            return RankedExtension(
                canonical_id=item.canonical_id,
                basis="snapshot_delta",
                metric=change.metric,
                source_id=change.source_id,
                value=change.delta,
                growth_rate=change.growth_rate,
            )
    for metric, basis in (
        ("weekly_installs", "upstream_weekly"),
        ("recent_installs", "upstream_recent"),
    ):
        if (value := getattr(item.metrics, metric)) is not None and value > 0:
            return RankedExtension(
                canonical_id=item.canonical_id,
                basis=basis,
                metric=metric,
                source_id=item.metric_sources[metric],
                value=value,
            )
    if item.is_new:
        return RankedExtension(
            canonical_id=item.canonical_id,
            basis="new",
            metric=None,
            source_id=item.source_id,
            value=None,
        )
    return None


_RANK_STREAM_ORDER = {
    "cumulative": 0,
    "snapshot_delta": 0,
    "upstream_weekly": 1,
    "upstream_recent": 2,
    "new": 3,
}
_RANK_METRIC_ORDER = {
    "total_installs": 0,
    "activations": 1,
    "weekly_installs": 2,
    "recent_installs": 3,
}


def _interleave(ranks: Sequence[RankedExtension]) -> tuple[RankedExtension, ...]:
    # Interleave comparable within-source leaderboards rather than comparing different units.
    streams = defaultdict(list)
    for rank in ranks:
        stream = (
            _RANK_STREAM_ORDER[rank.basis],
            _RANK_METRIC_ORDER.get(rank.metric, 4),
            rank.source_id,
        )
        streams[stream].append(rank)
    ordered = [
        sorted(
            streams[key],
            key=lambda rank: (
                -(rank.value or 0),
                -(rank.growth_rate or 0),
                rank.canonical_id,
            ),
        )
        for key in sorted(streams)
    ]
    return tuple(
        islice(
            (rank for group in zip_longest(*ordered) for rank in group if rank is not None),
            _RANK_LIMIT,
        )
    )


def analyze_extensions(
    current: Sequence[ExtensionItem],
    baselines: Mapping[str, tuple[ExtensionItem, ...]],
) -> ExtensionAnalysis:
    history = [item for rows in baselines.values() for item in rows]
    previous = {(row.domain, row.source_id, row.canonical_id): row for row in history}
    known_ids = {(row.domain, row.canonical_id) for row in history}
    known_aliases = {alias for row in history if (alias := _repo_alias(row)) is not None}
    items = tuple(
        _merge(canonical_id, rows, previous, baselines, known_ids, known_aliases)
        for (_, canonical_id), rows in sorted(group_extensions(current).items())
    )
    return ExtensionAnalysis(
        items=items,
        top_all_time=_interleave([rank for item in items if (rank := _all_time(item))]),
        rising_stars=_interleave([rank for item in items if (rank := _rising(item))]),
    )
