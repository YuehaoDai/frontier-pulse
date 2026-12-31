"""Publish measured extension popularity and source-specific activity rankings."""

import math
from collections import defaultdict
from collections.abc import Sequence
from datetime import timedelta

from ..collectors.extensions.models import ExtensionItem, ExtensionSourceResult
from ..config import FrontierConfig
from ..config.models import UNCATEGORIZED
from ..public_data import clean_text, public_url, stable_id, utc_time
from ..publication.schema import Evidence
from .ecosystem import merge_evidence
from .extension_analytics import analyze_extensions

_COUNTERS = {"total_installs": "installs", "stars": "stars"}
_POPULARITY = {**_COUNTERS, "recent_installs": "trending", "rank": "rank"}


def _evidence(row, *, metric: bool = False) -> Evidence | None:
    url = public_url(row.source_url)
    if not url:
        return None
    return Evidence(
        source_id=row.source_id,
        source_url=url,
        external_id=clean_text(row.canonical_id) or None,
        observed_at=utc_time(row.observed_at),
        published_at=None,
        kind="primary" if metric else "discovery",
    )


def _review(row, evidence: list[dict]) -> dict:
    # Catalog scanner badges do not establish versioned permissions, data access or network scope.
    status = {"unreviewed": "unreviewed", "red": "blocked"}.get(
        row.security.status,
        "needs_review",
    )
    audit_evidence = [
        Evidence(
            source_id=observation.source_id,
            source_url=url,
            observed_at=utc_time(observation.observed_at),
            published_at=None,
            external_id=None,
            kind="primary" if audit.outcome == "fail" else "discovery",
        )
        for observation in row.observations
        for audit in observation.security.audit_signals
        if (url := public_url(audit.url))
    ]
    return {
        "status": status,
        "summary": "；".join(text for note in row.security.risk_notes if (text := clean_text(note)))
        or "暂无精确版本的权限、数据和网络范围复核。",
        "reviewed_at": None,
        "reviewed_version": None,
        "permissions": None,
        "data_access": None,
        "network_targets": None,
        "evidence": merge_evidence(audit_evidence) or (evidence if status == "blocked" else []),
    }


def _metric_groups(records, baselines, labels):
    cohorts = defaultdict(dict)
    for extension_id, row in records:
        for observation in row.observations:
            claimed = _evidence(observation, metric=True)
            if claimed is None:
                continue
            source, at = observation.source_id, observation.observed_at
            old = baselines.get((source, observation.canonical_id))
            for field, metric in _COUNTERS.items():
                value = getattr(observation.metrics, field)
                if value is None:
                    continue
                groups = [(None, value, (claimed,))]
                if (
                    old is not None
                    and timedelta(days=6) <= at - old.observed_at <= timedelta(days=8)
                    and public_url(old.source_url) == claimed.source_url
                    and (old_value := getattr(old.metrics, field)) is not None
                    and (historical := _evidence(old, metric=True))
                ):
                    groups.append((old.observed_at, value - old_value, (claimed, historical)))
                for baseline, numeric, evidence in groups:
                    key = (source, metric, utc_time(at), utc_time(baseline) if baseline else "")
                    cohorts[key].setdefault(extension_id, (numeric, evidence))
    output = []
    for (source, metric, at, start), rows in sorted(cohorts.items()):
        scope = f"{labels[source]} · 累计{('安装' if metric == 'installs' else '星标')}计数"
        kind = "rising" if start else "established"
        group_id = stable_id("ranking", source, metric, kind)
        ranked = sorted(rows.items(), key=lambda row: (-row[1][0], row[0]))
        entries, evidence = [], []
        previous, rank = None, 0
        for position, (identifier, (value, proofs)) in enumerate(ranked, 1):
            if value != previous:
                previous, rank = value, position
            entries.append({"extension_id": identifier, "value": value, "rank": rank})
            evidence.extend(proofs)
        # Group provenance points at the source's measurement, with record evidence on each row.
        output.append(
            {
                "id": group_id,
                "kind": kind,
                "label": "七天增量" if start else "累计排行",
                "source_id": source,
                "metric": metric,
                "scope": scope,
                "observed_at": at,
                "window_start": start or None,
                "entries": entries,
                "evidence": merge_evidence(evidence[:2]),
            }
        )
    return output


def _popularity(observations: Sequence[ExtensionItem]) -> tuple[float, dict | None]:
    measurements = []
    for observation in observations:
        if not public_url(observation.source_url):
            continue
        for field, kind in _POPULARITY.items():
            value = getattr(observation.metrics, field)
            if value is not None:
                # Keep the source's actual unit with the value. The log-scaled score
                # orders recommendations across sources without adding unlike counts.
                score = 1 / value if kind == "rank" else math.log10(1 + value)
                measurements.append((score, kind, observation.source_id, value))
    if not measurements:
        return 0.0, None
    score, kind, source, value = max(measurements, key=lambda row: (row[0], row[1] != "rank", row))
    return score, {"kind": kind, "value": value, "source_id": source}


def build_extensions(
    config: FrontierConfig,
    results: Sequence[ExtensionSourceResult],
    baselines: dict[str, tuple[ExtensionItem, ...]],
) -> dict:
    labels = {source.id: source.name for source in config.sources.sources}
    allowed = {category.id for category in config.taxonomy.extension_categories}
    current = [row for result in results for row in result.items]
    analysis = analyze_extensions(current, baselines)
    old = {
        (source_id, row.canonical_id): row for source_id, rows in baselines.items() for row in rows
    }
    extensions, records = [], []
    for row in analysis.items:
        evidence = merge_evidence(
            [proof for obs in row.observations if (proof := _evidence(obs)) is not None]
        )
        if not evidence:
            continue
        identifier = stable_id("extension", config.domain, row.canonical_id)
        popularity_score, popularity_metric = _popularity(row.observations)
        extensions.append(
            {
                "id": identifier,
                "name": clean_text(row.name) or "未命名扩展",
                "type": row.extension_type,
                "category_ids": [row.category if row.category in allowed else UNCATEGORIZED],
                "publisher": clean_text(row.publisher) or None,
                "version": clean_text(row.version) or None,
                "summary": clean_text(row.description) or "目录未提供简介。",
                "upstream_url": public_url(row.repo_url),
                "evidence": evidence,
                "security": _review(row, evidence),
                "popularity_score": popularity_score,
                "has_verified_metric": popularity_metric is not None,
                "popularity_metric": popularity_metric,
                # M2 suggestions are not verified version-locked commands.
                "install": None,
            }
        )
        records.append((identifier, row))
    return {
        "extensions": sorted(extensions, key=lambda row: (
            not row["has_verified_metric"], -row["popularity_score"],
            row["name"].casefold(), row["id"],
        )),
        "ranking_groups": _metric_groups(records, old, labels),
    }
