"""Read the scalar YAML frontmatter and Markdown of local arsenal cards."""

import json
import re
from collections import Counter
from pathlib import Path

from .local_files import ReadError, checked_path, read_local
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
}
_MAX_CARD_BYTES = 256 * 1024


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


def read_arsenal(root: Path) -> dict:
    try:
        files = sorted(checked_path(root).iterdir(), key=lambda path: path.name.casefold())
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
    for path in files:
        if path.suffix.casefold() != ".md" or path.name.casefold() == "template.md":
            continue
        try:
            card = _card(read_local(root, (path.name,), _MAX_CARD_BYTES))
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
