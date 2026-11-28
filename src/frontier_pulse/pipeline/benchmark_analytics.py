"""Benchmarks are comparable only within a layer and a documented scoring scope."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby
from math import isclose
from statistics import median
from typing import Literal

from ..collectors.benchmarks import BenchmarkEntry, BenchmarkLayer, SourceFetchResult
from ..collectors.benchmarks.models import ScoreUnit

EventKind = Literal[
    "new_leader",
    "entered_top3",
    "rank_jump",
    "score_jump",
    "cost_drop",
    "new_entry",
]


@dataclass(frozen=True)
class CompositeScore:
    domain: str
    layer: BenchmarkLayer
    entity_key: str
    model_name: str | None
    harness_name: str | None
    percentile_median: float
    board_count: int
    percentiles: dict[str, float]


def composite_index(boards: Iterable[SourceFetchResult]) -> list[CompositeScore]:
    """Rank unique entities by their best published configuration on each board."""
    newest = {}
    for board in boards:
        if board.status != "ok":
            continue
        first = board.entries[0]
        scope = first.domain, board.layer, board.source_id
        existing = newest.get(scope)
        if existing is None or board.observed_at > existing.observed_at:
            newest[scope] = board

    evidence = defaultdict(dict)
    labels = {}
    for (domain, layer, source_id), board in sorted(newest.items()):
        if len({entry.score_unit for entry in board.entries}) != 1:
            continue
        best = {}
        for entry in sorted(board.entries, key=lambda entry: (-entry.score, entry.identity)):
            best.setdefault(entry.entity_key, entry)
        cohort = list(best.values())
        size, ahead = len(cohort), 0
        for _, ties in groupby(cohort, key=lambda entry: entry.score):
            tied = list(ties)
            midrank = ahead + (len(tied) + 1) / 2
            percentile = (size - midrank) * 100 / (size - 1) if size > 1 else 50.0
            for entry in tied:
                scope = domain, layer, entry.entity_key
                evidence[scope][source_id] = percentile
                labels.setdefault(scope, (entry.model_name, entry.harness_name))
            ahead += len(tied)

    result = []
    for (domain, layer, entity_key), percentiles in evidence.items():
        if len(percentiles) >= 2:
            model, harness = labels[domain, layer, entity_key]
            result.append(
                CompositeScore(
                    domain,
                    layer,
                    entity_key,
                    model,
                    harness,
                    median(percentiles.values()),
                    len(percentiles),
                    percentiles,
                )
            )
    return sorted(
        result,
        key=lambda row: (
            row.domain,
            row.layer,
            -row.percentile_median,
            -row.board_count,
            row.entity_key,
        ),
    )


@dataclass(frozen=True)
class ParetoPoint:
    entry: BenchmarkEntry
    flagship: bool
    sweet_spot: bool


@dataclass(frozen=True)
class ParetoFrontier:
    domain: str
    layer: BenchmarkLayer
    source_id: str
    board_version: str
    score_unit: ScoreUnit
    cost_basis: str
    points: list[ParetoPoint]


def _positive_cost(entry: BenchmarkEntry) -> float:
    assert entry.cost_usd is not None and entry.cost_usd > 0
    return entry.cost_usd


def _cost_basis(entry: BenchmarkEntry) -> str:
    return str(entry.raw_metadata.get("cost_basis") or "usd")


def _pareto_points(entries: list[BenchmarkEntry]) -> list[ParetoPoint]:
    ordered = sorted(
        entries, key=lambda entry: (_positive_cost(entry), -entry.score, entry.identity)
    )
    frontier = []
    best_cheaper = float("-inf")
    for _, same_price in groupby(ordered, key=_positive_cost):
        group = list(same_price)
        best = group[0].score
        if best > best_cheaper:
            frontier.extend(entry for entry in group if entry.score == best)
            best_cheaper = best
    flagship = max(frontier, key=lambda entry: (entry.score, -_positive_cost(entry)))
    sweet = max(frontier, key=lambda entry: (entry.score / _positive_cost(entry), entry.score))
    return [ParetoPoint(entry, entry is flagship, entry is sweet) for entry in frontier]


def pareto_frontiers(boards: Iterable[SourceFetchResult]) -> list[ParetoFrontier]:
    """Compute dominance separately for each board observation, score unit, and cost basis."""
    result = []
    for board in boards:
        by_metric = defaultdict(list)
        for entry in board.entries:
            if entry.cost_usd is not None and entry.cost_usd > 0:
                by_metric[entry.score_unit, _cost_basis(entry)].append(entry)
        for (unit, cost_basis), entries in sorted(by_metric.items()):
            first = entries[0]
            result.append(
                ParetoFrontier(
                    first.domain,
                    first.layer,
                    first.source_id,
                    first.board_version,
                    unit,
                    cost_basis,
                    _pareto_points(entries),
                )
            )
    return sorted(
        result,
        key=lambda row: (
            row.domain,
            row.layer,
            row.source_id,
            row.board_version,
            row.score_unit,
            row.cost_basis,
        ),
    )


@dataclass(frozen=True)
class BenchmarkEvent:
    kind: EventKind
    domain: str
    layer: BenchmarkLayer
    source_id: str
    source_url: str
    board_version: str
    observed_at: datetime
    previous_observed_at: datetime
    entity_key: str
    model_name: str | None
    harness_name: str | None
    effort: str | None
    variant: str | None
    rank: int
    previous_rank: int | None
    score: float
    previous_score: float | None
    score_unit: ScoreUnit
    cost_usd: float | None
    previous_cost_usd: float | None
    cost_basis: str


def _at_least(value: float, threshold: float) -> bool:
    return value >= threshold or isclose(value, threshold, abs_tol=1e-12)


def _change_types(entry: BenchmarkEntry, before: BenchmarkEntry | None) -> Iterable[EventKind]:
    if before is None:
        yield "new_entry"
    if entry.rank == 1 and (before is None or before.rank > 1):
        yield "new_leader"
    if entry.rank <= 3 and (before is None or before.rank > 3):
        yield "entered_top3"
    if before is None:
        return
    if before.rank - entry.rank >= 3:
        yield "rank_jump"
    gain = entry.score - before.score
    absolute = {"percent": 2, "index": 2, "elo": 25}[entry.score_unit]
    if _at_least(abs(gain), absolute) or (
        before.score > 0 and _at_least(gain / before.score, 0.02)
    ):
        yield "score_jump"
    if (
        before.cost_usd
        and entry.cost_usd
        and _cost_basis(entry) == _cost_basis(before)
        and _at_least((before.cost_usd - entry.cost_usd) / before.cost_usd, 0.20)
    ):
        yield "cost_drop"


def detect_events(
    current: SourceFetchResult,
    previous: SourceFetchResult | None,
) -> list[BenchmarkEvent]:
    if previous is None or current.status != "ok" or previous.status != "ok":
        return []
    if (
        current.source_id != previous.source_id
        or current.layer != previous.layer
        or current.board_version != previous.board_version
        or not current.board_version
        or current.board_version.endswith(":unversioned")
        or current.observed_at <= previous.observed_at
    ):
        return []
    if current.entries[0].domain != previous.entries[0].domain or {
        entry.score_unit for entry in current.entries
    } != {entry.score_unit for entry in previous.entries}:
        return []

    old = {entry.identity: entry for entry in previous.entries}
    events = []
    for entry in sorted(current.entries, key=lambda entry: (entry.rank, entry.identity)):
        before = old.get(entry.identity)
        if before is not None and entry.score_unit != before.score_unit:
            continue
        for kind in _change_types(entry, before):
            events.append(
                BenchmarkEvent(
                    kind=kind,
                    domain=entry.domain,
                    layer=entry.layer,
                    source_id=entry.source_id,
                    source_url=str(entry.source_url),
                    board_version=entry.board_version,
                    observed_at=entry.observed_at,
                    previous_observed_at=previous.observed_at,
                    entity_key=entry.entity_key,
                    model_name=entry.model_name,
                    harness_name=entry.harness_name,
                    effort=entry.effort,
                    variant=entry.identity[2] or None,
                    rank=entry.rank,
                    previous_rank=before.rank if before else None,
                    score=entry.score,
                    previous_score=before.score if before else None,
                    score_unit=entry.score_unit,
                    cost_usd=entry.cost_usd,
                    previous_cost_usd=before.cost_usd if before else None,
                    cost_basis=_cost_basis(entry),
                )
            )
    return events
