"""Validate and store local Markdown cards keyed by domain and tool ID."""

import os
import re
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

import yaml
from pydantic import AfterValidator, BeforeValidator, StringConstraints, ValidationError

from ..public_data import public_url
from ..publication.schema import Record

Status = Literal["to_try", "tried", "daily_driver", "dropped"]
STATUSES = ("to_try", "tried", "daily_driver", "dropped")
_TRANSITIONS = {
    "to_try": {"tried", "dropped"},
    "tried": {"to_try", "daily_driver", "dropped"},
    "daily_driver": {"tried", "dropped"},
    "dropped": {"to_try"},
}
_DOMAIN = re.compile(r"[a-z][a-z0-9_]{0,62}")
_TOOL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_RESERVED = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", re.IGNORECASE)
_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")


class ArsenalError(ValueError):
    """A local card safety or validation error."""


def domain_id(value: str) -> str:
    if not _DOMAIN.fullmatch(value) or _RESERVED.match(value):
        raise ArsenalError("invalid domain")
    return value


def tool_id(value: str) -> str:
    if (
        not _TOOL_ID.fullmatch(value)
        or _RESERVED.match(value)
        or ".." in value
        or value.endswith(".")
    ):
        raise ArsenalError("invalid tool_id")
    return value


def _state_time(value: str) -> str:
    if not _TIMESTAMP.fullmatch(value):
        raise ValueError("expected a UTC timestamp with milliseconds")
    datetime.fromisoformat(value)
    return value


def _tested_date(value: object) -> str | None:
    if type(value) is date:
        return value.isoformat()
    if value is None or (isinstance(value, str) and date.fromisoformat(value).isoformat() == value):
        return value
    raise ValueError("expected YYYY-MM-DD")


def _source_url(value: str) -> str:
    if public_url(value) is None:
        raise ValueError("expected a public HTTPS source URL")
    return value


StateTime = Annotated[str, AfterValidator(_state_time)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ToolIdentity(Record):
    domain: Annotated[str, AfterValidator(domain_id)]
    tool_id: Annotated[str, AfterValidator(tool_id)]


class Card(ToolIdentity):
    name: Label
    category: Label = "uncategorized"
    status: Status = "to_try"
    updated_at: StateTime | None = None
    verdict: str = ""
    pros: list[str] = []
    cons: list[str] = []
    tested_at: Annotated[str | None, BeforeValidator(_tested_date)] = None
    version: str | None = None
    source_url: Annotated[str, AfterValidator(_source_url)] | None = None
    tags: list[str] = []
    notes: str = ""


def checked[T: Record](cls: type[T], value: object) -> T:
    try:
        return cls.model_validate(value)
    except ValidationError as error:
        invalid = sorted(
            {
                loc[0]
                for row in error.errors(include_input=False, include_context=False)
                if (loc := row["loc"]) and loc[0] in cls.model_fields
            }
        )
    details = ", ".join(invalid)
    suffix = f" ({details})" if details else ""
    raise ArsenalError(f"invalid {cls.__name__}{suffix}")


def _next_timestamp(previous: str | None) -> str:
    now = datetime.now(UTC)
    if previous is not None:
        now = max(now, datetime.fromisoformat(previous) + timedelta(milliseconds=1))
    return now.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def card_markdown(card: Card, body: str) -> str:
    front = yaml.safe_dump(card.model_dump(), allow_unicode=True, sort_keys=False)
    return f"---\n{front}---\n{body}"


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent, prefix=".arsenal-") as directory:
        temporary = Path(directory) / "card"
        temporary.write_text(text, encoding="utf-8", newline="\n")
        temporary.replace(path)


def _is_link_or_reparse_point(path: Path) -> bool:
    if path.is_symlink() or os.path.isjunction(path):
        return True
    try:
        attributes = getattr(path.lstat(), "st_file_attributes", 0)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


class Library:
    def __init__(self, root: Path) -> None:
        root = root.expanduser().absolute()
        for component in (*reversed(root.parents), root):
            # Check each prefix before a later ".." can hide a linked component.
            if _is_link_or_reparse_point(Path(os.path.normpath(component))):
                raise ArsenalError("unsafe arsenal root: symlink or reparse point")
        self.root = root.resolve()

    def _safe_path(self, path: Path) -> Path:
        if path.is_symlink() or path.is_junction() or not path.resolve().is_relative_to(self.root):
            raise ArsenalError("unsafe path in arsenal directory")
        return path

    def _domain_path(self, domain: str) -> Path:
        return self._safe_path(self.root / domain_id(domain))

    def _card_path(self, domain: str, tool: str) -> Path:
        return self._safe_path(self._domain_path(domain) / (tool_id(tool) + ".md"))

    @contextmanager
    def edit(self) -> Iterator[None]:
        self.root.mkdir(parents=True, exist_ok=True)
        lock = self._safe_path(self.root / ".lock.sqlite3")
        # Serialize state and notes edits across invocations of the local CLI.
        with closing(sqlite3.connect(lock, timeout=30)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            yield

    def read(self, domain: str, tool: str) -> tuple[Card, str] | None:
        path = self._card_path(domain, tool)
        if not path.exists():
            return None
        text = path.read_text(encoding="utf-8")
        front, delimiter, body = text.removeprefix("---\n").partition("\n---\n")
        if not text.startswith("---\n") or not delimiter:
            raise ArsenalError("card requires YAML frontmatter")
        try:
            data = yaml.safe_load(front)
        except yaml.YAMLError:
            raise ArsenalError("invalid card frontmatter") from None
        card = checked(Card, data)
        if (card.domain, card.tool_id) != (domain, tool):
            raise ArsenalError("card identity does not match its path")
        return card, body

    def write(self, card: Card, body: str) -> None:
        atomic_write(self._card_path(card.domain, card.tool_id), card_markdown(card, body))

    def upsert(self, domain: str, tool: str, changes: dict, *, existing: bool = False) -> Card:
        domain_id(domain)
        tool_id(tool)
        with self.edit():
            current = self.read(domain, tool)
            if current is None and existing:
                raise ArsenalError("card not found")
            previous, body = current or (None, "")
            initial = (
                previous.model_dump()
                if previous is not None
                else {"domain": domain, "tool_id": tool, "name": tool}
            )
            card = checked(Card, initial | changes)
            if previous is None or card.status != previous.status:
                if previous is not None and card.status not in _TRANSITIONS[previous.status]:
                    raise ArsenalError(
                        f"invalid state transition {previous.status} → {card.status}"
                    )
                previous_time = previous.updated_at if previous is not None else None
                card = card.model_copy(update={"updated_at": _next_timestamp(previous_time)})
            if card != previous:
                self.write(card, body)
            return card

    def cards(self, domain: str | None = None) -> Iterator[tuple[Card, str]]:
        if domain is not None:
            directories = [self._domain_path(domain)]
        elif self.root.is_dir():
            directories = sorted(
                path
                for path in self.root.iterdir()
                if path.is_dir() and _DOMAIN.fullmatch(path.name)
            )
        else:
            return
        for directory in directories:
            for path in sorted(self._safe_path(directory).glob("*.md")):
                if record := self.read(directory.name, path.stem):
                    yield record
