"""Prepare a compact, verified SQLite state file for a data-branch commit."""

import json
import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from ..public_data import contains_email, redact_description_fields
from ..publication.validate import PublishError, check_public, require
from .decision_cache import audit_decision_cache

_SQLITE_METADATA_TABLES = {"sqlite_sequence", "sqlite_stat1", "sqlite_stat4"}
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
    "decision_cache",
}
_HISTORY = (
    ("runs", "source_runs", "id", ("benchmark_entries", "source_runs")),
    ("extension_runs", "extension_source_runs", "run_id", ("extension_source_runs",)),
    ("ecosystem_runs", "ecosystem_sources", "run_id", ("ecosystem_sources",)),
)
_KEEP_DAYS = 10
_EXTENSION_KEEP_DAYS = 9
_ECOSYSTEM_KEEP_DAYS = 14
_LEGACY_DESCRIPTIONS = {
    "benchmark_entries": ("raw_metadata",),
    "source_runs": ("error",),
    "extension_runs": ("categories_json",),
    "extension_source_runs": ("error", "warnings_json"),
    "extension_items": ("item_json",),
    "ecosystem_sources": ("result_json",),
    "ecosystem_observations": ("observation_json",),
    "digest_evaluations": ("result_json",),
}


def _audit(connection: sqlite3.Connection, *, clean_legacy: bool = False) -> set[str]:
    require(
        connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
        "invalid SQLite archive",
    )
    require(
        not connection.execute("PRAGMA foreign_key_check").fetchone(),
        "invalid SQLite state reference",
    )
    # VACUUM copies SQLite metadata tables such as sqlite_stat1 into the archive.
    schema = connection.execute(
        "SELECT name, tbl_name, type, sql FROM sqlite_schema "
        "WHERE name NOT LIKE 'sqlite!_%' ESCAPE '!' OR type = 'table'",
    ).fetchall()
    require(
        all(kind in {"table", "index"} for _, _, kind, _ in schema),
        "unexpected SQLite schema object",
    )
    require(
        not any(
            contains_email(value)
            for name, tbl_name, _, sql in schema
            for value in (name, tbl_name, sql)
            if value is not None
        ),
        "email address is forbidden in SQLite schema",
    )
    stored_tables = {name for name, _, kind, _ in schema if kind == "table"}
    tables = stored_tables - _SQLITE_METADATA_TABLES
    require(tables <= _STATE_TABLES, "unexpected SQLite state table")
    if clean_legacy:
        _clean_legacy_descriptions(connection, tables)
    for table in sorted(stored_tables):
        with closing(connection.execute(f"SELECT * FROM {table}")) as cursor:
            columns = [column[0] for column in cursor.description]
            check_public(dict.fromkeys(columns))
            for row in cursor:
                require(
                    not any(isinstance(value, str) and contains_email(value) for value in row),
                    "email address is forbidden in SQLite state",
                )
                if table == "decision_cache":
                    require(
                        not any(isinstance(value, bytes) for value in row),
                        "unexpected binary state value",
                    )
                else:
                    check_public(
                        {
                            column: _state_value(column, value)
                            for column, value in zip(columns, row, strict=True)
                        }
                    )
        if table == "decision_cache":
            audit_decision_cache(connection)
    return tables


def _clean_legacy_descriptions(connection: sqlite3.Connection, tables: set[str]) -> None:
    for table, columns in _LEGACY_DESCRIPTIONS.items():
        if table not in tables:
            continue
        for column in columns:
            with closing(connection.execute(f"SELECT rowid, {column} FROM {table}")) as cursor:
                for rowid, raw in cursor:
                    value = _state_value(column, raw)
                    cleaned = redact_description_fields(value, column.removesuffix("_json"))
                    if cleaned != value:
                        serialized = (
                            cleaned
                            if column == "error"
                            else json.dumps(
                                cleaned,
                                ensure_ascii=False,
                                allow_nan=False,
                                separators=(",", ":"),
                            )
                        )
                        connection.execute(
                            f"UPDATE {table} SET {column} = ? WHERE rowid = ?",
                            (serialized, rowid),
                        )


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
        keep_days = (
            _ECOSYSTEM_KEEP_DAYS
            if batch == "ecosystem_runs"
            else _EXTENSION_KEEP_DAYS
            if batch == "extension_runs"
            else _KEEP_DAYS
        )
        cutoff = (datetime.fromisoformat(latest) - timedelta(days=keep_days)).isoformat(
            timespec="microseconds",
        )
        connection.execute(
            "CREATE TEMP TABLE discarded "
            "(run_id TEXT NOT NULL, source_id TEXT NOT NULL, PRIMARY KEY (run_id, source_id))"
        )
        if batch == "extension_runs":
            # Keep the latest clean scan (has_more=True is bounded pagination, not an error)
            # and collapse same-day duplicate extension scans per source.
            connection.execute(
                """
                INSERT INTO discarded
                WITH history AS (
                    SELECT r.run_id, s.source_id, r.observed_at, s.status,
                    ROW_NUMBER() OVER (
                        PARTITION BY r.domain, s.source_id
                        ORDER BY r.observed_at DESC, r.run_id DESC
                    ) AS recent,
                    ROW_NUMBER() OVER (
                        PARTITION BY r.domain, s.source_id, s.status
                        ORDER BY r.observed_at DESC, r.run_id DESC
                    ) AS recent_status,
                    ROW_NUMBER() OVER (
                        PARTITION BY r.domain, s.source_id, substr(r.observed_at, 1, 10)
                        ORDER BY r.observed_at DESC, r.run_id DESC
                    ) AS day_rank
                    FROM extension_source_runs s JOIN extension_runs r USING (run_id)
                ),
                clean_ok AS (
                    SELECT r.run_id, s.source_id,
                    ROW_NUMBER() OVER (
                        PARTITION BY r.domain, s.source_id
                        ORDER BY r.observed_at DESC, r.run_id DESC
                    ) AS clean_rank
                    FROM extension_source_runs s JOIN extension_runs r USING (run_id)
                    WHERE s.status = 'ok' AND s.warnings_json = '[]'
                )
                SELECT run_id, source_id FROM history
                WHERE NOT (
                    recent = 1
                    OR (status = 'ok' AND recent_status <= 2)
                    OR (observed_at >= ? AND day_rank = 1)
                    OR EXISTS (
                        SELECT 1 FROM clean_ok c
                        WHERE c.run_id = history.run_id
                          AND c.source_id = history.source_id
                          AND c.clean_rank = 1
                    )
                )
                """,
                (cutoff,),
            )
        else:
            # Collapse duplicate runs on historical UTC days only; keep all runs on the latest
            # UTC day per domain so same-day digest/ecosystem preservation stays identical.
            connection.execute(
                f"""
                INSERT INTO discarded
                WITH history AS (
                    SELECT r.{identifier} AS run_id, s.source_id, r.observed_at, s.status,
                    ROW_NUMBER() OVER (
                        PARTITION BY r.domain, s.source_id
                        ORDER BY r.observed_at DESC, r.{identifier} DESC
                    ) AS recent,
                    ROW_NUMBER() OVER (
                        PARTITION BY r.domain, s.source_id, s.status
                        ORDER BY r.observed_at DESC, r.{identifier} DESC
                    ) AS recent_status,
                    ROW_NUMBER() OVER (
                        PARTITION BY r.domain, s.source_id, substr(r.observed_at, 1, 10)
                        ORDER BY r.observed_at DESC, r.{identifier} DESC
                    ) AS day_rank,
                    MAX(substr(r.observed_at, 1, 10)) OVER (PARTITION BY r.domain) AS latest_day
                    FROM {batch} r JOIN {source} s ON s.run_id = r.{identifier}
                )
                SELECT run_id, source_id FROM history
                WHERE NOT (
                    recent = 1
                    OR (status = 'ok' AND recent_status <= 2)
                    OR substr(observed_at, 1, 10) = latest_day
                    OR (observed_at >= ? AND day_rank = 1)
                )
                """,
                (cutoff,),
            )
        for child in children:
            connection.execute(
                f"DELETE FROM {child} WHERE EXISTS ("
                f"SELECT 1 FROM discarded d WHERE d.run_id = {child}.run_id "
                f"AND d.source_id = {child}.source_id)"
            )
        connection.execute(
            f"DELETE FROM {batch} WHERE NOT EXISTS ("
            f"SELECT 1 FROM {source} s WHERE s.run_id = {batch}.{identifier})"
        )
        connection.execute("DROP TABLE discarded")


def archive_state(database: Path, destination: Path) -> None:
    require(database.is_file(), "SQLite state is missing")
    require(database.resolve() != destination.resolve(), "state archive must use a separate file")
    require(not destination.is_symlink(), "state archive must use a regular file")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".state-") as directory:
        staging = Path(directory)
        archive = staging / "archive.sqlite3"
        with (
            closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(staging / "prepared.sqlite3")) as prepared,
        ):
            source.backup(prepared)
            prepared.execute("PRAGMA journal_mode = DELETE")
            prepared.execute("PRAGMA foreign_keys = ON")
            prepared.execute("PRAGMA secure_delete = ON")
            with prepared:
                tables = _audit(prepared, clean_legacy=True)
                _prune(prepared, tables)
            # A fresh file keeps its header independent of writes made during preparation.
            prepared.execute("VACUUM INTO ?", (str(archive),))
        validate_state(archive)
        os.replace(archive, destination)


def validate_state(database: Path) -> None:
    """Validate a stage artifact in read-only mode, with no redaction or repair."""
    require(database.is_file(), "SQLite state is missing")
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        _audit(conn)
        require(
            conn.execute("PRAGMA freelist_count").fetchone() == (0,),
            "SQLite archive contains free pages",
        )
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        require(mode.lower() == "delete", "SQLite archive must use DELETE journal mode")
