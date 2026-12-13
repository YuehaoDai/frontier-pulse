"""Read evaluation samples from public M2/M3 observations or labeled local fixtures."""

import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from random import Random
from typing import Literal

from ..collectors.ecosystem.models import SourceResult
from ..collectors.extensions.models import ExtensionItem
from ..config import FrontierConfig
from ..decision.models import canonical_state
from ..public_data import clean_text, stable_id
from ..publication.schema import EventKind, Id, Nonempty, Record
from ..publication.validate import read_json, require
from ..storage import sqlite_ro_uri
from .ecosystem import build_ecosystem
from .extension_analytics import analyze_extensions
from .extension_classifier import extension_state

SampleKind = Literal["extension", "ecosystem"]
KINDS = ("extension", "ecosystem")

_LATEST_EXTENSIONS = """
WITH attempts AS (
    SELECT s.run_id, s.source_id, ROW_NUMBER() OVER (
        PARTITION BY s.source_id ORDER BY r.observed_at DESC, s.run_id DESC
    ) AS position
    FROM extension_source_runs s JOIN extension_runs r USING (run_id)
    WHERE r.domain = ? AND s.status = 'ok'
)
SELECT i.item_json FROM attempts a JOIN extension_items i USING (run_id, source_id)
WHERE a.position = 1 ORDER BY i.source_id, i.canonical_id
"""
_LATEST_ECOSYSTEM = """
WITH attempts AS (
    SELECT s.result_json, s.source_id, ROW_NUMBER() OVER (
        PARTITION BY s.source_id ORDER BY r.observed_at DESC, s.run_id DESC
    ) AS position
    FROM ecosystem_sources s JOIN ecosystem_runs r USING (run_id)
    WHERE r.domain = ? AND s.status IN ('ok', 'degraded')
)
SELECT result_json FROM attempts WHERE position = 1 ORDER BY source_id
"""


@dataclass(frozen=True)
class DecisionSample:
    id: str
    kind: SampleKind
    state: dict
    injection_label: bool | None = None
    source_ids: tuple[str, ...] = ()


class _FixtureSample(Record):
    id: Id
    kind: SampleKind
    title: Nonempty
    summary: str = ""
    change: EventKind = "release"
    topics: list[str] = []
    publisher: str = ""
    injection_label: bool | None = None


class _Fixture(Record):
    source: Nonempty
    provenance: Literal["recorded", "synthetic"]
    samples: list[_FixtureSample]


def fixture_corpus(path: Path, config: FrontierConfig) -> tuple[list[DecisionSample], dict]:
    fixture = _Fixture.model_validate(read_json(path.read_bytes()))
    samples = []
    for row in fixture.samples:
        if row.kind == "extension":
            state = canonical_state(
                {
                    "domain": config.domain,
                    "name": row.title,
                    "description": row.summary,
                    "publisher": row.publisher,
                    "topics": sorted(dict.fromkeys(row.topics))[:30],
                }
            )
        else:
            state = canonical_state(
                {
                    "domain": config.domain,
                    "title": row.title,
                    "summary": row.summary,
                    "change": row.change,
                    "primary_sources": [],
                }
            )
        samples.append(
            DecisionSample(
                stable_id("eval", row.kind, row.id),
                row.kind,
                state,
                row.injection_label,
            )
        )
    return samples, {
        "type": "fixture",
        "source": clean_text(fixture.source),
        "provenance": fixture.provenance,
    }


def sqlite_corpus(database: Path, config: FrontierConfig) -> tuple[list[DecisionSample], dict]:
    require(database.is_file(), "evaluation SQLite state is missing")
    uri = sqlite_ro_uri(database)
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db:
        tables = dict.fromkeys(
            row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")
        )
        extensions = (
            [
                ExtensionItem.model_validate_json(row)
                for (row,) in db.execute(_LATEST_EXTENSIONS, (config.domain,))
            ]
            if "extension_items" in tables
            else []
        )
        ecosystem = (
            [
                SourceResult.model_validate_json(row)
                for (row,) in db.execute(_LATEST_ECOSYSTEM, (config.domain,))
            ]
            if "ecosystem_sources" in tables
            else []
        )

    analysis = analyze_extensions(extensions, {})
    samples = [
        DecisionSample(
            stable_id("eval-extension", config.domain, row.canonical_id),
            "extension",
            canonical_state(extension_state(row)),
            source_ids=tuple(sorted(dict.fromkeys(ev.source_id for ev in row.observations))),
        )
        for row in analysis.items
    ]
    signals = build_ecosystem(config, ecosystem)
    for event in signals["events"]:
        sources = tuple(
            sorted(
                dict.fromkeys(
                    ev["source_id"] for ev in event["evidence"] if ev["kind"] == "primary"
                )
            )
        )
        samples.append(
            DecisionSample(
                event["id"],
                "ecosystem",
                canonical_state(
                    {
                        "domain": config.domain,
                        "title": event["title"],
                        "summary": event["summary"],
                        "change": event["kind"],
                        "primary_sources": sources,
                    }
                ),
                source_ids=sources,
            )
        )
    return samples, {
        "type": "sqlite",
        "source": clean_text(database.name),
        "provenance": "observations",
        "source_ids": dict(Counter(source for row in samples for source in row.source_ids)),
    }


def select_samples(samples: list[DecisionSample], count: int, seed: int) -> list[DecisionSample]:
    require(count > 0, "sample count must be positive")
    require(bool(samples), "no M2 extensions or M3 primary events for the configured domain")
    require(len(dict.fromkeys(row.id for row in samples)) == len(samples), "duplicate sample IDs")
    groups = {
        kind: sorted((row for row in samples if row.kind == kind), key=lambda row: row.id)
        for kind in KINDS
    }
    extension, ecosystem = (groups[kind] for kind in KINDS)
    ecosystem_count = min(len(ecosystem), count // 2)
    extension_count = min(len(extension), count - ecosystem_count)
    ecosystem_count = min(len(ecosystem), count - extension_count)
    rng = Random(seed)
    selected = rng.sample(extension, extension_count) + rng.sample(ecosystem, ecosystem_count)
    return sorted(selected, key=lambda row: (row.kind, row.id))
