"""Versioned data artifacts and local storage."""

from pathlib import Path


def sqlite_ro_uri(path: Path) -> str:
    """Build a read-only SQLite file URI safe for Windows extended-length paths."""
    raw = str(path.resolve())
    if raw[:8].upper() == "\\\\?\\UNC\\":
        raw = "\\\\" + raw[8:]
    elif raw.startswith(("\\\\?\\", "\\\\.\\")):
        raw = raw[4:]
    return Path(raw).as_uri() + "?mode=ro"

