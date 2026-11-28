"""Exchange only the status records stored by dashboard/src/arsenal.ts."""

import os
from pathlib import Path

from ..public_data import json_bytes
from ..publication.validate import read_json
from .cards import (
    ArsenalError,
    Card,
    Library,
    StateTime,
    Status,
    ToolIdentity,
    atomic_write,
    checked,
)

KEY_PREFIX = "frontier-pulse.arsenal.v1."
_LEGACY_TIME = "1970-01-01T00:00:00.000Z"


class DashboardState(ToolIdentity):
    status: Status
    updated_at: StateTime

    @property
    def key(self) -> str:
        return f"{KEY_PREFIX}{self.domain}.{self.tool_id}"


def export_dashboard(library: Library, path: Path) -> int:
    if path.resolve().is_relative_to(library.root) and path.suffix.lower() != ".json":
        raise ArsenalError("dashboard export in the arsenal directory requires a .json file")
    states = {}
    for card, _ in library.cards():
        state = DashboardState(
            domain=card.domain,
            tool_id=card.tool_id,
            status=card.status,
            updated_at=card.updated_at or _LEGACY_TIME,
        )
        states[state.key] = state.model_dump_json()
    atomic_write(path, json_bytes(states).decode("utf-8"))
    return len(states)


def import_dashboard(library: Library, path: Path) -> int:
    states = []
    seen = set()
    for key, raw in read_json(path.read_bytes()).items():
        if not key.startswith(KEY_PREFIX):
            continue
        if not isinstance(raw, str):
            raise ArsenalError("dashboard localStorage values must be JSON strings")
        state = checked(DashboardState, read_json(raw.encode("utf-8")))
        if state.key != key or os.path.normcase(key) in seen:
            raise ArsenalError("dashboard key does not match a unique card identity")
        seen.add(os.path.normcase(key))
        states.append(state)

    if not states:
        return 0
    with library.edit():
        pending = []
        for state in states:
            record = library.read(state.domain, state.tool_id)
            if record is None:
                pending.append((Card(name=state.tool_id, **state.model_dump()), ""))
            else:
                card, body = record
                if card.updated_at is None or state.updated_at > card.updated_at:
                    # The dashboard allows correcting any state directly. Only its state wins.
                    updated = card.model_copy(
                        update={
                            "status": state.status,
                            "updated_at": state.updated_at,
                        }
                    )
                    pending.append((updated, body))
        for card, body in pending:
            library.write(card, body)
    return len(pending)
