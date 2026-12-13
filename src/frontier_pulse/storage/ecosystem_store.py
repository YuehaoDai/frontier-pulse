"""Durable ecosystem source history, sitemap baselines and delayed observations."""

import json
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from ..collectors.ecosystem.models import Observation, SourceResult
from ..public_data import stable_id
from . import sqlite_ro_uri

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ecosystem_runs (
    run_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    observed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ecosystem_runs_by_domain
    ON ecosystem_runs(domain, observed_at DESC);
CREATE TABLE IF NOT EXISTS ecosystem_sources (
    run_id TEXT NOT NULL REFERENCES ecosystem_runs(run_id),
    source_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'degraded', 'failed')),
    result_json TEXT NOT NULL,
    PRIMARY KEY (run_id, source_id)
);
CREATE INDEX IF NOT EXISTS ecosystem_sources_by_source
    ON ecosystem_sources(source_id, status, run_id);
CREATE TABLE IF NOT EXISTS ecosystem_observations (
    domain TEXT NOT NULL,
    source_id TEXT NOT NULL,
    identity TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    observation_json TEXT NOT NULL,
    PRIMARY KEY (domain, source_id, identity)
);
CREATE TABLE IF NOT EXISTS digest_evaluations (
    evaluation_id TEXT PRIMARY KEY,
    result_json TEXT NOT NULL
);
"""


class EcosystemStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=30)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.executescript(_SCHEMA)
            with connection:
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield connection

    @contextmanager
    def _read(self, table: str) -> Iterator[sqlite3.Connection | None]:
        if not self.path.is_file():
            yield None
            return
        uri = sqlite_ro_uri(self.path)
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
        at: datetime,
        results: Sequence[SourceResult],
        observations: Sequence[Observation] = (),
    ) -> None:
        if not results:
            return
        if any(row.observed_at != at for row in results):
            raise ValueError("ecosystem attempts must share the batch timestamp")
        timestamp = _stamp(at)
        identity = stable_id(
            "eco",
            domain,
            timestamp,
            sorted(row.source_id for row in results),
        )
        with self._connect(write=True) as db:
            inserted = db.execute(
                "INSERT INTO ecosystem_runs VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                (identity, domain, timestamp),
            )
            if inserted.rowcount == 0:
                return
            db.executemany(
                "INSERT INTO ecosystem_sources VALUES (?, ?, ?, ?)",
                ((identity, row.source_id, row.status, row.model_dump_json()) for row in results),
            )
            db.executemany(
                """
                INSERT INTO ecosystem_observations VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(domain, source_id, identity) DO UPDATE SET
                    updated_at = excluded.updated_at, observation_json = excluded.observation_json
                WHERE ecosystem_observations.updated_at <= excluded.updated_at
                """,
                (
                    (domain, row.source_id, row.identity, timestamp, row.model_dump_json())
                    for row in observations
                ),
            )

    def observations(self, domain: str) -> list[Observation]:
        with self._read("ecosystem_observations") as db:
            if db is None:
                return []
            return [
                Observation.model_validate_json(row[0])
                for row in db.execute(
                    """
                    SELECT observation_json FROM ecosystem_observations WHERE domain = ?
                    ORDER BY source_id, identity
                    """,
                    (domain,),
                )
            ]

    def latest_time(self, domain: str) -> datetime | None:
        with self._read("ecosystem_runs") as db:
            if db is None:
                return None
            value = db.execute(
                "SELECT MAX(observed_at) FROM ecosystem_runs WHERE domain = ?",
                (domain,),
            ).fetchone()[0]
        return datetime.fromisoformat(value) if value else None

    @staticmethod
    def _query_history(
        db: sqlite3.Connection,
        domain: str,
        source_id: str,
        stamp: str,
        *,
        successful: bool = False,
    ) -> SourceResult | None:
        row = db.execute(
            """
            SELECT s.result_json FROM ecosystem_sources s JOIN ecosystem_runs r USING(run_id)
            WHERE r.domain = ? AND s.source_id = ? AND r.observed_at <= ?
            AND (? = 0 OR s.status = 'ok')
            ORDER BY r.observed_at DESC, r.run_id DESC LIMIT 1
            """,
            (domain, source_id, stamp, successful),
        ).fetchone()
        return SourceResult.model_validate_json(row[0]) if row else None

    def source_history(
        self,
        domain: str,
        source_id: str,
        at: datetime,
        *,
        successful: bool = False,
    ) -> SourceResult | None:
        with self._read("ecosystem_sources") as db:
            if db is None:
                return None
            return self._query_history(db, domain, source_id, _stamp(at), successful=successful)

    def source_histories(
        self,
        domain: str,
        source_ids: Sequence[str],
        at: datetime,
        *,
        include_fallback_success: bool = False,
    ) -> tuple[dict[str, SourceResult], dict[str, SourceResult]]:
        if not source_ids:
            return {}, {}
        stamp = _stamp(at)
        attempts: dict[str, SourceResult] = {}
        successes: dict[str, SourceResult] = {}
        with self._read("ecosystem_sources") as db:
            if db is None:
                return attempts, successes
            for source_id in source_ids:
                attempt = self._query_history(db, domain, source_id, stamp, successful=False)
                if attempt is not None:
                    attempts[source_id] = attempt
                    if include_fallback_success:
                        if attempt.status == "ok":
                            successes[source_id] = attempt
                        elif (
                            ok := self._query_history(db, domain, source_id, stamp, successful=True)
                        ) is not None:
                            successes[source_id] = ok
        return attempts, successes

    def recent_signals(
        self,
        domain: str,
        source_ids: Sequence[str],
        start: datetime,
        end: datetime,
        *,
        include_sitemaps: bool = False,
    ) -> list[SourceResult]:
        """Read recent signals and optionally the successful sitemap baseline history."""
        if not source_ids:
            return []
        placeholders = ", ".join("?" for _ in source_ids)
        start_stamp = _stamp(start)
        with self._read("ecosystem_sources") as db:
            if db is None:
                return []
            recent = [
                SourceResult.model_validate_json(row[0])
                for row in db.execute(
                    f"""
                    SELECT CASE WHEN ? THEN s.result_json
                                ELSE json_remove(s.result_json, '$.sitemap') END
                    FROM ecosystem_sources s JOIN ecosystem_runs r USING(run_id)
                    WHERE r.domain = ? AND r.observed_at BETWEEN ? AND ?
                    AND s.source_id IN ({placeholders}) AND s.status != 'failed'
                    AND (json_array_length(s.result_json, '$.signals') > 0 OR (
                        ? AND s.status = 'ok' AND json_type(s.result_json, '$.sitemap') = 'object'
                    ))
                    ORDER BY r.observed_at DESC, r.run_id DESC, s.source_id
                    """,
                    (
                        include_sitemaps,
                        domain,
                        start_stamp,
                        _stamp(end),
                        *source_ids,
                        include_sitemaps,
                    ),
                )
            ]
            if include_sitemaps:
                for source_id in source_ids:
                    anchor = db.execute(
                        """
                        SELECT json_remove(s.result_json, '$.signals')
                        FROM ecosystem_sources s JOIN ecosystem_runs r USING(run_id)
                        WHERE r.domain = ? AND s.source_id = ? AND r.observed_at < ?
                        AND s.status = 'ok' AND json_type(s.result_json, '$.sitemap') = 'object'
                        ORDER BY r.observed_at DESC, r.run_id DESC LIMIT 1
                        """,
                        (domain, source_id, start_stamp),
                    ).fetchone()
                    if anchor is not None:
                        recent.append(SourceResult.model_validate_json(anchor[0]))
            return recent

    def read_evaluations(self, keys: Sequence[str]) -> dict[str, dict]:
        unique = tuple(dict.fromkeys(keys))
        if not unique:
            return {}
        with self._read("digest_evaluations") as db:
            if db is None:
                return {}
            found: dict[str, dict] = {}
            for index in range(0, len(unique), 400):
                chunk = unique[index : index + 400]
                placeholders = ", ".join("?" for _ in chunk)
                for eval_id, raw in db.execute(
                    f"SELECT evaluation_id, result_json FROM digest_evaluations "
                    f"WHERE evaluation_id IN ({placeholders})",
                    chunk,
                ):
                    found[eval_id] = json.loads(raw)
            return found

    def read_evaluation(self, key: str) -> dict | None:
        return self.read_evaluations((key,)).get(key)

    def save_evaluations(self, entries: Mapping[str, dict]) -> dict[str, dict]:
        if not entries:
            return {}
        ordered_keys = tuple(entries)
        saved: dict[str, dict] = {}
        with self._connect(write=True) as db:
            db.executemany(
                "INSERT INTO digest_evaluations VALUES (?, ?) ON CONFLICT DO NOTHING",
                (
                    (key, json.dumps(result, ensure_ascii=False, allow_nan=False))
                    for key, result in entries.items()
                ),
            )
            for index in range(0, len(ordered_keys), 400):
                chunk = ordered_keys[index : index + 400]
                placeholders = ", ".join("?" for _ in chunk)
                for eval_id, raw in db.execute(
                    f"SELECT evaluation_id, result_json FROM digest_evaluations "
                    f"WHERE evaluation_id IN ({placeholders})",
                    chunk,
                ):
                    saved[eval_id] = json.loads(raw)
        return saved

    def save_evaluation(self, key: str, result: dict) -> dict:
        return self.save_evaluations({key: result})[key]


def _stamp(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="microseconds")
