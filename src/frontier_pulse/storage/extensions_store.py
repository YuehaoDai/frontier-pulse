"""Transactional extension snapshots in the shared SQLite database."""

import hashlib
import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..collectors.extensions.models import ExtensionItem, ExtensionSourceResult
from ..config.models import Category
from . import sqlite_ro_uri

_SCHEMA = """
CREATE TABLE IF NOT EXISTS extension_runs (
    run_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    categories_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS extension_runs_by_domain_time
    ON extension_runs (domain, observed_at DESC);
CREATE TABLE IF NOT EXISTS extension_source_runs (
    run_id TEXT NOT NULL REFERENCES extension_runs(run_id) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    source_url TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'failed')),
    observed_at TEXT NOT NULL,
    http_status INTEGER,
    error TEXT,
    upstream_total INTEGER,
    pages_fetched INTEGER NOT NULL,
    has_more INTEGER NOT NULL,
    warnings_json TEXT NOT NULL,
    PRIMARY KEY (run_id, source_id)
);
CREATE INDEX IF NOT EXISTS extension_source_runs_by_source_time
    ON extension_source_runs (source_id, observed_at DESC) WHERE status = 'ok';
CREATE TABLE IF NOT EXISTS extension_items (
    run_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    canonical_id TEXT NOT NULL,
    item_json TEXT NOT NULL,
    PRIMARY KEY (run_id, source_id, canonical_id),
    FOREIGN KEY (run_id, source_id)
        REFERENCES extension_source_runs(run_id, source_id) ON DELETE CASCADE
);
"""


@dataclass(frozen=True)
class ExtensionRun:
    run_id: str
    domain: str
    observed_at: datetime
    categories: tuple[Category, ...]
    results: tuple[ExtensionSourceResult, ...]


def _utc_stamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


class ExtensionStore:
    def __init__(self, database: Path) -> None:
        self.database = database

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.database, timeout=30)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.executescript(_SCHEMA)
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                yield connection

    @contextmanager
    def _read(self, table: str) -> Iterator[sqlite3.Connection | None]:
        if not self.database.is_file():
            yield None
            return
        uri = sqlite_ro_uri(self.database)
        with closing(sqlite3.connect(uri, uri=True, timeout=30)) as connection:
            connection.row_factory = sqlite3.Row
            exists = connection.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            yield connection if exists else None

    def save(
        self,
        domain: str,
        categories: Sequence[Category],
        results: Sequence[ExtensionSourceResult],
    ) -> str:
        if not results:
            raise ValueError("An extension run requires at least one source result")
        observed_at = _utc_stamp(results[0].observed_at)
        ids = sorted(result.source_id for result in results)
        if len(ids) != len(set(ids)) or any(
            _utc_stamp(result.observed_at) != observed_at for result in results
        ):
            raise ValueError("An extension run requires unique sources and one observation time")
        identity = json.dumps([domain, observed_at, ids], separators=(",", ":"))
        run_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
        with self._connect() as db:
            db.execute(
                """
                INSERT INTO extension_runs (run_id, domain, observed_at, categories_json)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET categories_json = excluded.categories_json
                """,
                (
                    run_id,
                    domain,
                    observed_at,
                    json.dumps(
                        [category.model_dump(mode="json") for category in categories],
                        ensure_ascii=False,
                    ),
                ),
            )
            db.execute("DELETE FROM extension_source_runs WHERE run_id = ?", (run_id,))
            for position, result in enumerate(results):
                db.execute(
                    """
                    INSERT INTO extension_source_runs (
                        run_id, source_id, position, source_url, status, observed_at, http_status,
                        error, upstream_total, pages_fetched, has_more, warnings_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        result.source_id,
                        position,
                        result.source_url,
                        result.status,
                        observed_at,
                        result.http_status,
                        result.error,
                        result.upstream_total,
                        result.pages_fetched,
                        result.has_more,
                        json.dumps(result.warnings),
                    ),
                )
                db.executemany(
                    """
                    INSERT INTO extension_items (run_id, source_id, canonical_id, item_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        (run_id, result.source_id, item.canonical_id, item.model_dump_json())
                        for item in result.items
                    ),
                )
        return run_id

    @staticmethod
    def _items(
        db: sqlite3.Connection,
        run_id: str,
        source_id: str,
    ) -> tuple[ExtensionItem, ...]:
        rows = db.execute(
            """
            SELECT item_json FROM extension_items WHERE run_id = ? AND source_id = ?
            ORDER BY canonical_id
            """,
            (run_id, source_id),
        )
        return tuple(ExtensionItem.model_validate_json(row["item_json"]) for row in rows)

    def latest(self) -> ExtensionRun | None:
        with self._read("extension_runs") as db:
            if db is None:
                return None
            row = db.execute(
                "SELECT * FROM extension_runs ORDER BY observed_at DESC, run_id DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            sources = db.execute(
                "SELECT * FROM extension_source_runs WHERE run_id = ? ORDER BY position",
                (row["run_id"],),
            )
            results = tuple(self._result(db, source) for source in sources)
            return ExtensionRun(
                run_id=row["run_id"],
                domain=row["domain"],
                observed_at=datetime.fromisoformat(row["observed_at"]),
                categories=tuple(
                    Category.model_validate(category)
                    for category in json.loads(row["categories_json"])
                ),
                results=results,
            )

    def _result(self, db: sqlite3.Connection, source: sqlite3.Row) -> ExtensionSourceResult:
        return ExtensionSourceResult(
            source_id=source["source_id"],
            source_url=source["source_url"],
            status=source["status"],
            observed_at=source["observed_at"],
            error=source["error"],
            http_status=source["http_status"],
            upstream_total=source["upstream_total"],
            pages_fetched=source["pages_fetched"],
            has_more=bool(source["has_more"]),
            warnings=json.loads(source["warnings_json"]),
            items=self._items(db, source["run_id"], source["source_id"]),
        )

    def latest_time(self, domain: str) -> datetime | None:
        with self._read("extension_runs") as db:
            if db is None:
                return None
            value = db.execute(
                "SELECT MAX(observed_at) FROM extension_runs WHERE domain = ?", (domain,),
            ).fetchone()[0]
        return datetime.fromisoformat(value) if value else None

    def _query_history(
        self,
        db: sqlite3.Connection,
        domain: str,
        source_id: str,
        stamp: str,
        *,
        successful: bool = False,
    ) -> ExtensionSourceResult | None:
        source = db.execute(
            """
            SELECT s.* FROM extension_source_runs s JOIN extension_runs r USING(run_id)
            WHERE r.domain = ? AND s.source_id = ? AND r.observed_at <= ?
            AND (? = 0 OR (s.status = 'ok' AND s.warnings_json = '[]'))
            ORDER BY r.observed_at DESC, r.run_id DESC LIMIT 1
            """,
            (domain, source_id, stamp, successful),
        ).fetchone()
        return self._result(db, source) if source else None

    def source_history(
        self, domain: str, source_id: str, at: datetime, *, successful: bool = False,
    ) -> ExtensionSourceResult | None:
        with self._read("extension_source_runs") as db:
            if db is None:
                return None
            return self._query_history(db, domain, source_id, _utc_stamp(at), successful=successful)

    def source_histories(
        self,
        domain: str,
        source_ids: Sequence[str],
        at: datetime,
        *,
        include_fallback_success: bool = False,
    ) -> tuple[dict[str, ExtensionSourceResult], dict[str, ExtensionSourceResult]]:
        if not source_ids:
            return {}, {}
        stamp = _utc_stamp(at)
        attempts: dict[str, ExtensionSourceResult] = {}
        successes: dict[str, ExtensionSourceResult] = {}
        with self._read("extension_source_runs") as db:
            if db is None:
                return attempts, successes
            for source_id in source_ids:
                attempt = self._query_history(db, domain, source_id, stamp, successful=False)
                if attempt is not None:
                    attempts[source_id] = attempt
                    if include_fallback_success:
                        if attempt.status == "ok" and not attempt.warnings:
                            successes[source_id] = attempt
                        elif (
                            ok := self._query_history(db, domain, source_id, stamp, successful=True)
                        ) is not None:
                            successes[source_id] = ok
        return attempts, successes

    def week_baseline(
        self, domain: str, source_id: str, at: datetime,
    ) -> ExtensionSourceResult | None:
        """Find the matching observation exactly seven UTC days earlier."""
        return self.week_baselines(domain, ((source_id, at),)).get(source_id)

    def week_baselines(
        self,
        domain: str,
        targets: Sequence[tuple[str, datetime]],
    ) -> dict[str, ExtensionSourceResult]:
        if not targets:
            return {}
        found: dict[str, ExtensionSourceResult] = {}
        with self._read("extension_source_runs") as db:
            if db is None:
                return found
            for source_id, at in targets:
                baseline = _utc_stamp(at - timedelta(days=7))
                row = db.execute(
                    """
                    SELECT s.* FROM extension_source_runs s JOIN extension_runs r USING (run_id)
                    WHERE r.domain = ? AND s.source_id = ? AND s.status = 'ok'
                      AND s.observed_at = ?
                    ORDER BY s.observed_at DESC, r.run_id DESC LIMIT 1
                    """,
                    (domain, source_id, baseline),
                ).fetchone()
                if row is not None:
                    found[source_id] = self._result(db, row)
        return found

    def baselines(
        self,
        domain: str,
        observed_at: datetime,
        source_ids: Sequence[str],
    ) -> dict[str, tuple[ExtensionItem, ...]]:
        """Read the most recent successful observation 7–8 days before this run."""
        cutoff = _utc_stamp(observed_at - timedelta(days=7))
        earliest = _utc_stamp(observed_at - timedelta(days=8))
        baselines = {}
        with self._read("extension_source_runs") as db:
            if db is None:
                return baselines
            for source_id in source_ids:
                row = db.execute(
                    """
                    SELECT source.run_id FROM extension_source_runs AS source
                    JOIN extension_runs AS run USING (run_id)
                    WHERE source.source_id = ? AND run.domain = ? AND source.status = 'ok'
                        AND source.observed_at BETWEEN ? AND ?
                    ORDER BY source.observed_at DESC, source.run_id DESC LIMIT 1
                    """,
                    (source_id, domain, earliest, cutoff),
                ).fetchone()
                if row is not None:
                    baselines[source_id] = self._items(db, row["run_id"], source_id)
        return baselines
