"""SQLite time series for complete benchmark batches and source-level failures."""

import hashlib
import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from ..collectors.benchmarks import BenchmarkEntry, SourceFetchResult
from . import sqlite_ro_uri

_SCHEMA_VERSION = 1
_SCHEMA = (
    """
    CREATE TABLE runs (
        id TEXT PRIMARY KEY NOT NULL,
        domain TEXT NOT NULL,
        observed_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX runs_domain_time ON runs(domain, observed_at DESC, id DESC)",
    """
    CREATE TABLE source_runs (
        run_id TEXT NOT NULL REFERENCES runs(id),
        source_id TEXT NOT NULL,
        source_url TEXT NOT NULL,
        layer TEXT NOT NULL CHECK(layer IN ('model', 'coding_agent', 'harness')),
        observed_at TEXT NOT NULL,
        board_version TEXT,
        status TEXT NOT NULL CHECK(status IN ('ok', 'failed')),
        http_status INTEGER,
        error TEXT,
        PRIMARY KEY (run_id, source_id),
        CHECK ((status = 'ok' AND board_version IS NOT NULL AND error IS NULL)
               OR (status = 'failed' AND error IS NOT NULL))
    )
    """,
    """
    CREATE INDEX source_runs_history
    ON source_runs(source_id, status, board_version, run_id)
    """,
    """
    CREATE TABLE benchmark_entries (
        run_id TEXT NOT NULL,
        source_id TEXT NOT NULL,
        entity_key TEXT NOT NULL,
        model_name TEXT,
        harness_name TEXT,
        effort TEXT NOT NULL,
        variant TEXT NOT NULL,
        rank INTEGER NOT NULL CHECK(rank > 0),
        score REAL NOT NULL,
        score_unit TEXT NOT NULL,
        pass_rate REAL,
        cost_usd REAL,
        duration_seconds REAL,
        cache_hit_rate REAL,
        output_tokens REAL,
        raw_metadata TEXT NOT NULL,
        PRIMARY KEY (run_id, source_id, entity_key, effort, variant),
        FOREIGN KEY (run_id, source_id) REFERENCES source_runs(run_id, source_id)
    )
    """,
)
_INSERT_ENTRY = """
    INSERT INTO benchmark_entries (
        run_id, source_id, entity_key, model_name, harness_name, effort, variant, rank,
        score, score_unit, pass_rate, cost_usd, duration_seconds, cache_hit_rate,
        output_tokens, raw_metadata
    ) VALUES (
        :run_id, :source_id, :entity_key, :model_name, :harness_name, :effort, :variant,
        :rank, :score, :score_unit, :pass_rate, :cost_usd, :duration_seconds,
        :cache_hit_rate, :output_tokens, :raw_metadata
    )
"""
_SOURCE_FIELDS = (
    "source_id",
    "source_url",
    "layer",
    "observed_at",
    "board_version",
    "status",
    "http_status",
    "error",
)


@dataclass(frozen=True)
class SourceHistory:
    attempt: SourceFetchResult
    latest_successful: SourceFetchResult | None
    previous_successful: SourceFetchResult | None


@dataclass(frozen=True)
class BenchmarkRun:
    run_id: str
    domain: str
    observed_at: datetime
    sources: list[SourceHistory]


def _timestamp(value: datetime) -> str:
    if value.utcoffset() != timedelta(0):
        raise ValueError("run timestamp must be in UTC")
    return value.isoformat(timespec="microseconds")


def _run_id(domain: str, timestamp: str, attempts: Sequence[SourceFetchResult]) -> str:
    data = []
    for attempt in attempts:
        item = attempt.model_dump(mode="json", exclude={"entries"})
        item["entries"] = [
            entry.model_dump(mode="json")
            for entry in sorted(attempt.entries, key=lambda row: (row.identity, row.sub_benchmark))
        ]
        data.append(item)
    payload = json.dumps([domain, timestamp, data], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _entry_fields(run_id: str, entry: BenchmarkEntry) -> dict:
    fields = entry.model_dump(
        exclude={"observed_at", "source_url", "domain", "board_version", "layer", "raw_metadata"}
    )
    _, effort, variant = entry.identity
    if entry.raw_metadata.get("sub_benchmark") and entry.sub_benchmark:
        # The variant column participates in the existing storage key. Actual run
        # variants and sub-benchmarks are decoded from raw_metadata on read.
        variant = json.dumps([entry.sub_benchmark, variant], ensure_ascii=False)
    return {
        **fields,
        "run_id": run_id,
        "effort": effort,
        "variant": variant,
        "raw_metadata": json.dumps(entry.raw_metadata, ensure_ascii=False, sort_keys=True),
    }


def _result(connection: sqlite3.Connection, attempt: sqlite3.Row) -> SourceFetchResult:
    metadata = {field: attempt[field] for field in _SOURCE_FIELDS}
    entries = []
    for row in connection.execute(
        """
        SELECT entity_key, model_name, harness_name, effort, rank, score, score_unit,
               pass_rate, cost_usd, duration_seconds, cache_hit_rate, output_tokens, raw_metadata
          FROM benchmark_entries
         WHERE run_id = ? AND source_id = ?
         ORDER BY rank, score DESC, entity_key, effort, variant
        """,
        (attempt["run_id"], attempt["source_id"]),
    ):
        entries.append(
            {
                **dict(row),
                "effort": row["effort"] or None,
                "raw_metadata": json.loads(row["raw_metadata"]),
                "domain": attempt["domain"],
                **{
                    key: metadata[key]
                    for key in _SOURCE_FIELDS
                    if key not in {"status", "http_status", "error"}
                },
            }
        )
    return SourceFetchResult.model_validate_json(json.dumps({**metadata, "entries": entries}))


def _attempt_rows(
    connection: sqlite3.Connection,
    domain: str,
    source_id: str,
    *,
    board_version: str | None = None,
    successful: bool = False,
    through: sqlite3.Row | None = None,
    at: datetime | None = None,
    before: bool = False,
    limit: int = 1,
) -> list[sqlite3.Row]:
    conditions = ["r.domain = ?", "s.source_id = ?"]
    params = [domain, source_id]
    if successful:
        conditions.append("s.status = 'ok'")
    if board_version is not None:
        conditions.append("s.board_version = ?")
        params.append(board_version)
    if through is not None:
        conditions.append("(r.observed_at, r.id) <= (?, ?)")
        params.extend((through["observed_at"], through["id"]))
    if at is not None:
        conditions.append("r.observed_at < ?" if before else "r.observed_at <= ?")
        params.append(_timestamp(at))
    return connection.execute(
        f"""
        SELECT s.*, r.domain
          FROM source_runs s JOIN runs r ON s.run_id = r.id
         WHERE {" AND ".join(conditions)}
         ORDER BY r.observed_at DESC, r.id DESC
         LIMIT ?
        """,
        (*params, limit),
    ).fetchall()


class SQLiteStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    @staticmethod
    def _verify_version(connection: sqlite3.Connection, *, initialize: bool) -> bool:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            if not initialize:
                return bool(
                    connection.execute(
                        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='runs'"
                    ).fetchone()
                )
            for statement in _SCHEMA:
                connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
            return True
        if version != _SCHEMA_VERSION:
            raise ValueError(f"unsupported benchmark database schema version {version}")
        return True

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection | None]:
        if not write:
            if not self.path.is_file():
                yield None
                return
            with closing(
                sqlite3.connect(sqlite_ro_uri(self.path), uri=True, timeout=30)
            ) as connection:
                connection.row_factory = sqlite3.Row
                has_tables = self._verify_version(connection, initialize=False)
                yield connection if has_tables else None
            return

        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=30)) as connection, connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            self._verify_version(connection, initialize=True)
            yield connection

    def record_run(
        self,
        domain: str,
        observed_at: datetime,
        results: Sequence[SourceFetchResult],
    ) -> str:
        if not results:
            raise ValueError("a benchmark run requires at least one source attempt")
        if len({result.source_id for result in results}) != len(results):
            raise ValueError("a benchmark run contains duplicate sources")
        if any(entry.domain != domain for result in results for entry in result.entries):
            raise ValueError("benchmark entries must match the run domain")

        attempts = sorted(results, key=lambda result: result.source_id)
        timestamp = _timestamp(observed_at)
        run_id = _run_id(domain, timestamp, attempts)
        with self._connection(write=True) as connection:
            assert connection is not None
            inserted = connection.execute(
                "INSERT INTO runs VALUES (?, ?, ?) ON CONFLICT(id) DO NOTHING",
                (run_id, domain, timestamp),
            )
            if inserted.rowcount == 0:
                return run_id
            for attempt in attempts:
                connection.execute(
                    """
                    INSERT INTO source_runs (
                        run_id, source_id, source_url, layer, observed_at, board_version,
                        status, http_status, error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        attempt.source_id,
                        str(attempt.source_url),
                        attempt.layer,
                        _timestamp(attempt.observed_at),
                        attempt.board_version,
                        attempt.status,
                        attempt.http_status,
                        attempt.error,
                    ),
                )
                connection.executemany(
                    _INSERT_ENTRY, (_entry_fields(run_id, entry) for entry in attempt.entries)
                )
        return run_id

    def latest_attempt(
        self,
        domain: str,
        source_id: str,
        board_version: str | None = None,
    ) -> SourceFetchResult | None:
        with self._connection() as connection:
            if connection is None:
                return None
            rows = _attempt_rows(connection, domain, source_id, board_version=board_version)
            return _result(connection, rows[0]) if rows else None

    def latest_time(self, domain: str) -> datetime | None:
        with self._connection() as connection:
            if connection is None:
                return None
            value = connection.execute(
                "SELECT MAX(observed_at) FROM runs WHERE domain = ?",
                (domain,),
            ).fetchone()[0]
        return datetime.fromisoformat(value) if value else None

    def source_history(
        self,
        domain: str,
        source_id: str,
        at: datetime,
        *,
        successful: bool = False,
        before: bool = False,
        board_version: str | None = None,
    ) -> SourceFetchResult | None:
        with self._connection() as connection:
            if connection is None:
                return None
            rows = _attempt_rows(
                connection,
                domain,
                source_id,
                at=at,
                before=before,
                successful=successful,
                board_version=board_version,
            )
            return _result(connection, rows[0]) if rows else None

    def source_histories(
        self,
        domain: str,
        source_ids: Sequence[str],
        at: datetime,
        *,
        include_fallback_success: bool = False,
    ) -> tuple[dict[str, SourceFetchResult], dict[str, SourceFetchResult]]:
        if not source_ids:
            return {}, {}
        attempts: dict[str, SourceFetchResult] = {}
        successes: dict[str, SourceFetchResult] = {}
        with self._connection() as connection:
            if connection is None:
                return attempts, successes
            for source_id in source_ids:
                rows = _attempt_rows(connection, domain, source_id, at=at)
                if not rows:
                    continue
                attempt = _result(connection, rows[0])
                attempts[source_id] = attempt
                if include_fallback_success:
                    if attempt.status == "ok":
                        successes[source_id] = attempt
                    else:
                        ok_rows = _attempt_rows(
                            connection, domain, source_id, at=at, successful=True
                        )
                        if ok_rows:
                            successes[source_id] = _result(connection, ok_rows[0])
        return attempts, successes

    def previous_histories(
        self,
        domain: str,
        targets: Sequence[tuple[str, datetime]],
    ) -> dict[str, SourceFetchResult]:
        if not targets:
            return {}
        found: dict[str, SourceFetchResult] = {}
        with self._connection() as connection:
            if connection is None:
                return found
            for source_id, at in targets:
                rows = _attempt_rows(
                    connection, domain, source_id, at=at, before=True, successful=True
                )
                if rows:
                    found[source_id] = _result(connection, rows[0])
        return found

    def successful_snapshots(
        self,
        domain: str,
        source_id: str,
        board_version: str,
    ) -> tuple[SourceFetchResult | None, SourceFetchResult | None]:
        with self._connection() as connection:
            if connection is None:
                return None, None
            rows = _attempt_rows(
                connection,
                domain,
                source_id,
                board_version=board_version,
                successful=True,
                limit=2,
            )
            snapshots = [_result(connection, row) for row in rows]
            return (
                snapshots[0] if snapshots else None,
                snapshots[1] if len(snapshots) == 2 else None,
            )

    def read_run(self, run_id: str | None = None) -> BenchmarkRun | None:
        """Read a coherent batch and its valid history in one SQLite read transaction."""
        with self._connection() as connection:
            return self._read_run(connection, run_id) if connection is not None else None

    @contextmanager
    def publication(self, run_id: str | None = None) -> Iterator[BenchmarkRun | None]:
        """Serialize report publication for processes sharing this database."""
        with self._connection(write=True) as connection:
            assert connection is not None
            yield self._read_run(connection, run_id)

    @staticmethod
    def _read_run(connection: sqlite3.Connection, run_id: str | None) -> BenchmarkRun | None:
        if run_id is None:
            run = connection.execute(
                "SELECT * FROM runs ORDER BY observed_at DESC, id DESC LIMIT 1"
            ).fetchone()
        else:
            run = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if run is None:
            return None
        sources = []
        for row in connection.execute(
            """
            SELECT s.*, r.domain FROM source_runs s JOIN runs r ON s.run_id = r.id
            WHERE r.id = ? ORDER BY s.source_id
            """,
            (run["id"],),
        ):
            attempt = _result(connection, row)
            latest = attempt if attempt.status == "ok" else None
            if latest is None:
                rows = _attempt_rows(
                    connection,
                    run["domain"],
                    attempt.source_id,
                    successful=True,
                    through=run,
                )
                latest = _result(connection, rows[0]) if rows else None
            previous = None
            if latest is not None:
                rows = _attempt_rows(
                    connection,
                    run["domain"],
                    latest.source_id,
                    successful=True,
                    limit=2,
                    board_version=latest.board_version,
                    through=run,
                )
                previous = _result(connection, rows[1]) if len(rows) == 2 else None
            sources.append(SourceHistory(attempt, latest, previous))
        return BenchmarkRun(
            run["id"], run["domain"], datetime.fromisoformat(run["observed_at"]), sources
        )
