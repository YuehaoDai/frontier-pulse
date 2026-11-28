"""Persist only the fingerprint, typed answers and usage of successful decisions."""

import math
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from ..decision.models import DecisionResult, NoulAnswer, Questions, identifier, parse_answers
from ..public_data import json_bytes
from ..publication.validate import PublishError, check_public, read_json, require

_COLUMNS = ("decision_hash", "result_json", "model", "rubric_version", "input_tokens", "cost_usd")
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

    def read(self, key: str, questions: Questions) -> DecisionResult | None:
        if not self.database.is_file():
            return None
        with closing(
            sqlite3.connect(self.database.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='decision_cache'"
            ).fetchone():
                return None
            return self._read(db, key, questions)

    @staticmethod
    def _read(db: sqlite3.Connection, key: str, questions: Questions) -> DecisionResult | None:
        row = db.execute(
            "SELECT result_json, input_tokens FROM decision_cache WHERE decision_hash = ?", (key,)
        ).fetchone()
        if row is None:
            return None
        try:
            raw = read_json(row[0].encode())
            parse_answers(raw)
            if type(row[1]) is not int or row[1] < 0:
                raise ValueError
            return DecisionResult(parse_answers(raw, questions), row[1])
        except (AttributeError, ValueError, PublishError):
            raise ValueError("invalid decision cache result") from None

    def save(
        self,
        key: str,
        model: str,
        rubric: str,
        questions: Questions,
        result: DecisionResult,
        cost: float,
    ) -> DecisionResult:
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute(_SCHEMA)
            inserted = db.execute(
                "INSERT INTO decision_cache VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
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
                return result
            previous = self._read(db, key, questions)
            assert previous is not None
            return previous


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
