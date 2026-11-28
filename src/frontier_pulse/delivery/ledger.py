"""Checkpoint confirmed parts of a delivery without recording destinations or messages."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from ..public_data import json_bytes
from .transport import DeliveryError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS delivery_progress (
    channel TEXT NOT NULL,
    domain TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    confirmed_parts INTEGER NOT NULL,
    total_parts INTEGER NOT NULL,
    layout_hash TEXT NOT NULL,
    PRIMARY KEY (channel, domain, snapshot_id),
    CHECK (confirmed_parts BETWEEN 1 AND total_parts)
)
"""


def send_pending(
    path: Path,
    key: tuple[str, str, str],
    payloads: list[dict],
    send: Callable[[dict], None],
    *,
    force: bool,
) -> bool:
    """Return whether this invocation sent anything. Serialize each send and its checkpoint."""
    path.parent.mkdir(parents=True, exist_ok=True)
    layout = sha256(json_bytes(payloads)).hexdigest()
    sent = False
    with closing(sqlite3.connect(path, timeout=30)) as conn:
        conn.execute(_SCHEMA)
        while True:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    """SELECT confirmed_parts, total_parts, layout_hash FROM delivery_progress
                       WHERE channel = ? AND domain = ? AND snapshot_id = ?""",
                    key,
                ).fetchone()
                part = 0
                if row and not force:
                    part, count, previous_layout = row
                    if part == count:
                        return sent
                    if layout != previous_layout:
                        raise DeliveryError("partially delivered layout changed; use --force")
                send(payloads[part])
                conn.execute(
                    """INSERT INTO delivery_progress VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT (channel, domain, snapshot_id) DO UPDATE SET
                       confirmed_parts = excluded.confirmed_parts,
                       total_parts = excluded.total_parts, layout_hash = excluded.layout_hash""",
                    (*key, part + 1, len(payloads), layout),
                )
            sent, force = True, False
