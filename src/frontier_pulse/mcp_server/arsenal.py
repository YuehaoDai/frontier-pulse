"""Read the scalar YAML frontmatter and Markdown of local arsenal cards."""

import json
import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from .local_files import LocalEntry, ReadError, list_local, read_local
from .snapshots import DOMAIN_PATTERN, ID_PATTERN, public_payload

STATUSES = ("to_try", "tried", "daily_driver", "dropped")
_FIELDS = {
    "domain",
    "tool_id",
    "status",
    "updated_at",
    "title",
    "name",
    "category_id",
    "category",
    "version",
    "tested_at",
    "verdict",
    "source_url",
    "notes",
}
_MAX_CARD_BYTES = 256 * 1024
_TOP_LEVEL_DOCS = {"readme.md", "template.md"}
_YAML_ESCAPE = re.compile(r"\\(?:x[0-9a-fA-F]{2}|U[0-9a-fA-F]{8}|.)")
_EXTRA_YAML_ESCAPES = {
    "0": "\0",
    "a": "\a",
    "v": "\v",
    "e": "\x1b",
    " ": " ",
    "N": "\x85",
    "_": "\xa0",
    "L": "\u2028",
    "P": "\u2029",
}


def _scalar(value: str) -> str | None:
    value = value.strip()
    if value.startswith('"'):
        result, end = json.JSONDecoder().raw_decode(value)
        tail = value[end:].strip()
        if tail and not tail.startswith("#"):
            raise ValueError
        return result
    if value.startswith("'"):
        quoted = re.fullmatch(r"'((?:[^']|'')*)'(?:\s+#.*)?", value)
        if quoted is None:
            raise ValueError
        return quoted[1].replace("''", "'")
    value = re.split(r"\s+#", value, maxsplit=1)[0].rstrip()
    if value.startswith(("!", "&", "*", "{", "[", ">", "|", "#")):
        raise ValueError
    return None if value.casefold() in {"", "~", "null"} else value


def _json_escape(match: re.Match[str]) -> str:
    escape = match[0][1:]
    if len(escape) > 1:
        character = chr(int(escape[1:], 16))
    elif escape in _EXTRA_YAML_ESCAPES:
        character = _EXTRA_YAML_ESCAPES[escape]
    else:
        return match[0]
    return json.dumps(character)[1:-1]


def _fold_notes(value: str, lines: list[str]) -> str:
    # M5 writes notes as a YAML flow scalar. A wrap adds a space, a blank
    # line preserves a newline, and a double-quoted backslash can suppress a wrap.
    double_quoted = value.startswith('"')
    chunks = [value.rstrip(" \t")]
    blank_lines = 0
    for line in lines:
        content = line.strip(" \t\r\n")
        if not content:
            blank_lines += 1
            continue
        if not line.startswith(" "):
            break
        previous = chunks[-1]
        backslashes = len(previous) - len(previous.rstrip("\\"))
        if double_quoted and backslashes % 2:
            chunks[-1] = previous[:-1]
            separator = "\n" * blank_lines
        else:
            separator = "\n" * blank_lines or " "
        chunks.extend((separator, content))
        blank_lines = 0
    folded = "".join(chunks)
    return _YAML_ESCAPE.sub(_json_escape, folded) if double_quoted else folded


def _card(data: bytes) -> dict:
    lines = data.decode("utf-8-sig").splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise ValueError
    frontmatter, keys = {}, set()
    for index, line in enumerate(lines[1:], 1):
        if line.rstrip() in {"---", "..."}:
            body = "".join(lines[index + 1 :]).strip()
            break
        if not line.strip() or line.startswith((" ", "#", "- ")):
            continue
        match = re.fullmatch(r"([A-Za-z][A-Za-z0-9_-]*):[ \t]*(.*)", line.rstrip("\r\n"))
        if match is None or match[1] in keys:
            raise ValueError
        key, value = match.groups()
        keys.add(key)
        if key in _FIELDS:
            if key == "notes":
                value = _fold_notes(value, lines[index + 1 :])
            frontmatter[key] = _scalar(value)
    else:
        raise ValueError
    domain = frontmatter.get("domain") or ""
    tool_id = frontmatter.get("tool_id") or ""
    if (
        not re.fullmatch(DOMAIN_PATTERN, domain)
        or not re.fullmatch(ID_PATTERN, tool_id)
        or frontmatter.get("status") not in STATUSES
    ):
        raise ValueError
    name = frontmatter.pop("name", None)
    category = frontmatter.pop("category", None)
    frontmatter["title"] = frontmatter.get("title") or name or tool_id
    frontmatter["category_id"] = frontmatter.get("category_id") or category
    frontmatter.setdefault("updated_at", None)
    frontmatter["body"] = body
    public_payload(frontmatter)
    return frontmatter


def _entries(root: Path, parts: tuple[str, ...] = ()) -> list[LocalEntry]:
    return sorted(list_local(root, parts), key=lambda entry: entry.name.casefold())


def _is_markdown(name: str) -> bool:
    return Path(name).suffix.casefold() == ".md"


def _card_paths(
    root: Path, entries: list[LocalEntry], warnings: Counter[str]
) -> Iterator[tuple[str, ...]]:
    for entry in entries:
        name = entry.name
        if entry.is_link:
            warnings["unsafe_path"] += 1
            continue
        if name.casefold() in _TOP_LEVEL_DOCS:
            continue
        if not entry.is_directory:
            if _is_markdown(name):
                yield (name,)
            continue
        if entry.is_hidden:
            continue
        try:
            children = _entries(root, (name,))
        except ReadError as error:
            warnings[error.code] += 1
            continue
        except FileNotFoundError:
            warnings["file_missing"] += 1
            continue
        except OSError:
            warnings["arsenal_unreadable"] += 1
            continue
        for child in children:
            if _is_markdown(child.name):
                if child.is_link:
                    warnings["unsafe_path"] += 1
                elif not child.is_directory:
                    yield (name, child.name)


def read_arsenal(root: Path) -> dict:
    try:
        entries = _entries(root)
    except FileNotFoundError:
        return {
            "available": False,
            "cards": [],
            "warnings": [],
            "warning": {
                "code": "arsenal_missing",
                "message": "No local arsenal directory is configured or present.",
            },
        }
    except OSError:
        raise ReadError(
            "arsenal_unreadable", "The local arsenal directory cannot be read."
        ) from None
    cards, warnings = [], Counter()
    for parts in _card_paths(root, entries, warnings):
        try:
            card = _card(read_local(root, parts, _MAX_CARD_BYTES))
        except ReadError as error:
            warnings[error.code] += 1
        except (ValueError, RecursionError):
            warnings["invalid_card"] += 1
        else:
            cards.append(card)
    return {
        "available": True,
        "cards": cards,
        "warnings": [{"code": code, "count": count} for code, count in sorted(warnings.items())],
    }
