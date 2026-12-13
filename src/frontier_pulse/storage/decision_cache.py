"""Persist only the fingerprint, typed answers and usage of successful decisions."""

import math
import re
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from ..decision.models import DecisionResult, NoulAnswer, Questions, identifier, parse_answers
from ..public_data import json_bytes
from ..publication.validate import PublishError, check_public, read_json, require
from . import sqlite_ro_uri

_COLUMNS = ("decision_hash", "result_json", "model", "rubric_version", "input_tokens", "cost_usd")
_CHUNK_SIZE = 400
_SCHEMA = """
CREATE TABLE IF NOT EXISTS decision_cache (
    decision_hash TEXT PRIMARY KEY,
    result_json TEXT NOT NULL,
    model TEXT NOT NULL,
    rubric_version TEXT NOT NULL,
    input_tokens INTEGER NOT NULL CHECK (input_tokens >= 0),
    cost_usd REAL NOT NULL CHECK (cost_usd >= 0)
) WITHOUT ROWID
"""


class DecisionCache:
    def __init__(self, database: Path) -> None:
        self.database = database

    @staticmethod
    def decode_row(raw_json: object, input_tokens: object, questions: Questions) -> DecisionResult:
        try:
            if not isinstance(raw_json, str):
                raise ValueError
            raw = read_json(raw_json.encode())
            parse_answers(raw)
            if type(input_tokens) is not int or input_tokens < 0:
                raise ValueError
            return DecisionResult(parse_answers(raw, questions), input_tokens)
        except (AttributeError, ValueError, PublishError):
            raise ValueError("invalid decision cache result") from None

    def read_raw_many(self, keys: Sequence[str]) -> dict[str, tuple[object, object]]:
        unique = tuple(dict.fromkeys(keys))
        if not unique or not self.database.is_file():
            return {}
        with closing(
            sqlite3.connect(sqlite_ro_uri(self.database), uri=True, timeout=30)
        ) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='decision_cache'"
            ).fetchone():
                return {}
            found: dict[str, tuple[object, object]] = {}
            for index in range(0, len(unique), _CHUNK_SIZE):
                chunk = unique[index : index + _CHUNK_SIZE]
                placeholders = ", ".join("?" for _ in chunk)
                for key, raw_json, tokens in db.execute(
                    f"SELECT decision_hash, result_json, input_tokens FROM decision_cache "
                    f"WHERE decision_hash IN ({placeholders})",
                    chunk,
                ):
                    found[key] = (raw_json, tokens)
            return found

    def read(self, key: str, questions: Questions) -> DecisionResult | None:
        rows = self.read_raw_many((key,))
        if key not in rows:
            return None
        raw_json, tokens = rows[key]
        return self.decode_row(raw_json, tokens, questions)

    @staticmethod
    def _read(db: sqlite3.Connection, key: str, questions: Questions) -> DecisionResult | None:
        row = db.execute(
            "SELECT result_json, input_tokens FROM decision_cache WHERE decision_hash = ?", (key,)
        ).fetchone()
        if row is None:
            return None
        return DecisionCache.decode_row(row[0], row[1], questions)

    def save_many(
        self,
        entries: Sequence[tuple[str, str, str, Questions, DecisionResult, float]],
    ) -> dict[str, DecisionResult]:
        if not entries:
            return {}
        self.database.parent.mkdir(parents=True, exist_ok=True)
        saved: dict[str, DecisionResult] = {}
        with closing(sqlite3.connect(self.database, timeout=30)) as db:
            db.execute(_SCHEMA)
            with db:
                db.execute("BEGIN IMMEDIATE")
                for key, model, rubric, questions, result, cost in entries:
                    inserted = db.execute(
                        "INSERT INTO decision_cache VALUES (?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT DO NOTHING",
                        (
                            key,
                            json_bytes(result.answer_data()).decode(),
                            model,
                            rubric,
                            result.input_tokens,
                            cost,
                        ),
                    )
                    if inserted.rowcount:
                        saved[key] = result
                    else:
                        previous = self._read(db, key, questions)
                        assert previous is not None
                        saved[key] = previous
        return saved

    def save(
        self,
        key: str,
        model: str,
        rubric: str,
        questions: Questions,
        result: DecisionResult,
        cost: float,
    ) -> DecisionResult:
        return self.save_many(((key, model, rubric, questions, result, cost),))[key]


def audit_decision_cache(db: sqlite3.Connection) -> None:
    columns = tuple(row[1] for row in db.execute("PRAGMA table_info(decision_cache)"))
    require(columns == _COLUMNS, "unexpected SQLite decision cache schema")
    for key, raw, model, rubric, tokens, cost in db.execute("SELECT * FROM decision_cache"):
        require(
            isinstance(key, str)
            and bool(re.fullmatch(r"[0-9a-f]{64}", key))
            and identifier(model)
            and identifier(rubric)
            and type(tokens) is int
            and tokens >= 0
            and type(cost) in (float, int)
            and cost >= 0
            and math.isfinite(cost),
            "invalid decision cache metadata",
        )
        try:
            data = read_json(raw.encode())
            answers = parse_answers(data)
        except (AttributeError, ValueError, PublishError):
            raise PublishError("invalid structured decision cache result") from None
        # This field is a validated probability, while the general gate rejects prompt fields.
        if isinstance(answers.get("prompt_injection_risk"), NoulAnswer):
            del data["prompt_injection_risk"]
        check_public(data)
