"""Prepare a compact, verified SQLite state file for a data-branch commit."""

import json
import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from ..publication.validate import PublishError, check_public, require

_STATE_TABLES = {
    "runs",
    "source_runs",
    "benchmark_entries",
    "extension_runs",
    "extension_source_runs",
    "extension_items",
    "ecosystem_runs",
    "ecosystem_sources",
    "ecosystem_observations",
    "digest_evaluations",
}
_HISTORY = (
    ("runs", "source_runs", "id", ("benchmark_entries", "source_runs")),
    ("extension_runs", "extension_source_runs", "run_id", ("extension_runs",)),
    ("ecosystem_runs", "ecosystem_sources", "run_id", ("ecosystem_sources", "ecosystem_runs")),
)
_KEEP_DAYS = 10


def _audit(connection: sqlite3.Connection) -> set[str]:
    require(
        connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
        "invalid SQLite archive",
    )
    require(
        not connection.execute("PRAGMA foreign_key_check").fetchone(),
        "invalid SQLite state reference",
    )
    schema = connection.execute(
        "SELECT name, type FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'",
    ).fetchall()
    require(
        all(kind in {"table", "index"} for _, kind in schema), "unexpected SQLite schema object"
    )
    tables = {name for name, kind in schema if kind == "table"}
    require(tables <= _STATE_TABLES, "unexpected SQLite state table")
    for table in sorted(tables):
        with closing(connection.execute(f"SELECT * FROM {table}")) as cursor:
            columns = [column[0] for column in cursor.description]
            check_public(dict.fromkeys(columns))
            for row in cursor:
                check_public(
                    {
                        column: _state_value(column, value)
                        for column, value in zip(columns, row, strict=True)
                    }
                )
    return tables


def _state_value(column: str, value: object) -> object:
    require(not isinstance(value, bytes), "unexpected binary state value")
    if isinstance(value, str) and (column.endswith("_json") or column == "raw_metadata"):
        try:
            return json.loads(value)
        except (ValueError, RecursionError):
            raise PublishError("invalid JSON in SQLite state") from None
    return value


def _prune(connection: sqlite3.Connection, tables: set[str]) -> None:
    for batch, source, identifier, children in _HISTORY:
        if batch not in tables:
            continue
        require(
            source in tables and all(child in tables for child in children),
            "incomplete SQLite store",
        )
        latest = connection.execute(f"SELECT MAX(observed_at) FROM {batch}").fetchone()[0]
        if latest is None:
            continue
        cutoff = (datetime.fromisoformat(latest) - timedelta(days=_KEEP_DAYS)).isoformat(
            timespec="microseconds",
        )
        connection.execute("CREATE TEMP TABLE discarded (run_id TEXT PRIMARY KEY)")
        connection.execute(
            f"""
            INSERT INTO discarded
            WITH history AS (
                SELECT r.{identifier} AS run_id, s.status,
                ROW_NUMBER() OVER (
                    PARTITION BY r.domain,s.source_id
                    ORDER BY r.observed_at DESC,r.{identifier} DESC
                ) AS recent,
                ROW_NUMBER() OVER (
                    PARTITION BY r.domain,s.source_id,s.status
                    ORDER BY r.observed_at DESC,r.{identifier} DESC
                ) AS recent_status
                FROM {batch} r JOIN {source} s ON s.run_id=r.{identifier}
            ),
            required AS (
                SELECT run_id FROM history
                WHERE recent = 1 OR (status = 'ok' AND recent_status <= 2)
            )
            SELECT {identifier} FROM {batch}
            WHERE observed_at < ? AND {identifier} NOT IN (SELECT run_id FROM required)
            """,
            (cutoff,),
        )
        if batch == "extension_runs":
            # Bounded pagination can leave newer attempts degraded. Keep the last complete scan.
            connection.execute("""
                DELETE FROM discarded WHERE run_id IN (
                    SELECT run_id FROM (
                        SELECT s.run_id, ROW_NUMBER() OVER (
                            PARTITION BY r.domain, s.source_id
                            ORDER BY r.observed_at DESC,r.run_id DESC
                        ) AS recent
                        FROM extension_source_runs s JOIN extension_runs r USING(run_id)
                        WHERE s.status='ok' AND s.has_more=0 AND s.warnings_json='[]'
                    ) WHERE recent=1
                )
            """)
        for child in children:
            connection.execute(
                f"DELETE FROM {child} WHERE run_id IN (SELECT run_id FROM discarded)"
            )
        if batch == "runs":
            connection.execute("DELETE FROM runs WHERE id IN (SELECT run_id FROM discarded)")
        connection.execute("DROP TABLE discarded")


def archive_state(database: Path, destination: Path) -> None:
    require(database.is_file(), "SQLite state is missing")
    require(database.resolve() != destination.resolve(), "state archive must use a separate file")
    require(not destination.is_symlink(), "state archive must use a regular file")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination.parent,
            prefix=".state-",
            suffix=".sqlite3",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
        with (
            closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(temporary)) as prepared,
        ):
            source.backup(prepared)
            prepared.execute("PRAGMA journal_mode = DELETE")
            prepared.execute("PRAGMA foreign_keys = ON")
            tables = _audit(prepared)
            with prepared:
                _prune(prepared, tables)
            prepared.execute("VACUUM")
        os.replace(temporary, destination)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
