"""Read public page formats without executing scripts or interpreting markup as code."""

import json
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from unicodedata import normalize

from .models import BenchmarkLayer, BenchmarkRow


class ParseError(ValueError):
    """A required, documented part of a publisher's board could not be read."""


@dataclass
class Board:
    version: str
    data_url: str
    rows: list[BenchmarkRow]


def key(text: str) -> str:
    return re.sub(r"[\W_]+", "-", normalize("NFKC", text).casefold()).strip("-")


_CLAUDE_SHORTHAND = re.compile(r"^(?:fable|opus|sonnet|haiku)-[0-9]")
_MODEL_ALIASES = {
    "muse-wonder-1": "muse-wonder",
    "muse-wonder-1-0": "muse-wonder",
}


def align_entity_key(layer: BenchmarkLayer, value: str) -> str:
    """Align known publisher aliases, including keys saved before normalization."""
    if layer == BenchmarkLayer.HARNESS:
        return value
    model, separator, harness = value.partition("@")
    if _CLAUDE_SHORTHAND.match(model):
        model = f"claude-{model}"
    model = _MODEL_ALIASES.get(model, model)
    return f"{model}{separator}{harness}"


def entity_key(layer: BenchmarkLayer, row: BenchmarkRow) -> str:
    model = key(row.model_name or "")
    harness = key(row.harness_name or "")
    harness = {
        "codex": "codex-cli",
        "copilot-cli": "github-copilot-cli",
        "github-copilot": "github-copilot-cli",
        "kimicode": "kimi-code-cli",
    }.get(harness, harness)
    if layer == BenchmarkLayer.HARNESS:
        return harness
    value = f"{model}@{harness}" if layer == BenchmarkLayer.CODING_AGENT else model
    return align_entity_key(layer, value)


_EFFORT_MODES = {"none", "off", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"}


def effort_and_variant(suffix: str | None) -> tuple[str | None, str | None]:
    """Separate the reasoning level from other settings displayed by a publisher."""
    first, _, rest = (suffix or "").partition(",")
    effort = key(first)
    if effort in _EFFORT_MODES:
        return effort, key(rest) or None
    return None, key(suffix or "") or None


def split_effort(label: str) -> tuple[str, str | None, str | None]:
    decorated = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", label)
    if decorated:
        effort, variant = effort_and_variant(decorated[2])
        if effort:
            return decorated[1], effort, variant
    name, _, last_word = label.rpartition(" ")
    effort, _ = effort_and_variant(last_word)
    if name and effort:
        return name, effort, None
    return label, None, None


def text(value: object) -> str | None:
    if isinstance(value, str):
        return " ".join(value.split())[:600] or None
    return None


_AMOUNT = re.compile(r"\$?\s*(-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*([kmb%]?)", re.I)


def number(value: object) -> float | None:
    if isinstance(value, str):
        matched = _AMOUNT.fullmatch(value.strip())
        if not matched:
            return None
        amount, suffix = matched.groups()
        multiplier = {"k": 1e3, "m": 1e6, "b": 1e9}.get(suffix.lower(), 1)
        value = float(amount.replace(",", "")) * multiplier
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if isinstance(value, int) and value.bit_length() > 1023:
        return None
    return float(value) if math.isfinite(value) else None


def nonnegative(value: object) -> float | None:
    amount = number(value)
    return amount if amount is not None and amount >= 0 else None


def percent(value: object) -> float | None:
    amount = number(value)
    return amount if amount is not None and 0 <= amount <= 100 else None


def fraction_as_percent(value: object) -> float | None:
    amount = number(value)
    return amount * 100 if amount is not None and 0 <= amount <= 1 else None


def rank(value: object) -> int | None:
    amount = number(value)
    return int(amount) if amount and amount >= 1 and amount.is_integer() else None


def version(pattern: str, page: str, label: str) -> str:
    matches = {match[1] for match in re.finditer(pattern, page, re.I)}
    if len(matches) != 1:
        raise ParseError(f"could not identify a unique {label} version")
    return matches.pop()


def obj(value: object) -> dict:
    return value if isinstance(value, dict) else {}


class Markup(HTMLParser):
    def __init__(self, document: str) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self.script_sources: list[str] = []
        self.structured_data: list[dict] = []
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._json_ld: list[str] | None = None
        self.feed(document)
        self.close()

    def handle_starttag(self, tag, attrs) -> None:
        if tag == "table":
            self._table = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in {"td", "th"} and self._row is not None:
            self._cell = []
        elif tag == "script":
            attributes = dict(attrs)
            if src := attributes.get("src"):
                self.script_sources.append(src)
            elif attributes.get("type") == "application/ld+json":
                self._json_ld = []

    def handle_data(self, data: str) -> None:
        if self._json_ld is not None:
            self._json_ld.append(data)
        elif self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._json_ld is not None:
            try:
                value = json.loads("".join(self._json_ld))
                if isinstance(value, dict):
                    self.structured_data.append(value)
            except json.JSONDecodeError:
                pass
            self._json_ld = None
        elif tag in {"td", "th"} and self._cell is not None and self._row is not None:
            self._row.append(" ".join(" ".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None and self._table is not None:
            self._table.append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            self.tables.append(self._table)
            self._table = None


def table_rows(tables: list[list[list[str]]], required: set[str]) -> Iterator[dict[str, str]]:
    for table in tables:
        for index, header in enumerate(table):
            columns = ["rank" if cell == "#" else key(cell) for cell in header]
            if required <= set(columns):
                for cells in table[index + 1 :]:
                    if len(cells) == len(columns):
                        yield dict(zip(columns, cells, strict=True))
                return
    raise ParseError("expected leaderboard columns were not found")


def markdown_results(document: str) -> list[list[list[str]]]:
    section = re.search(
        r"^#{2,6}\s+Full results[ \t]*\r?$\n(.*?)(?=^#{1,6} |\Z)", document, re.I | re.M | re.S
    )
    if section is None:
        raise ParseError("README has no Full results section")
    return [
        [
            [cell.strip().strip("*").strip(chr(96)) for cell in line.strip().strip("|").split("|")]
            for line in section[1].splitlines()
            if line.lstrip().startswith("|")
        ]
    ]


def next_flight(document: str) -> str:
    decoder = json.JSONDecoder()
    chunks = []
    for match in re.finditer(r"\bself\.__next_f\.push\(\s*(?=\[)", document):
        try:
            chunk, _ = decoder.raw_decode(document, match.end())
        except json.JSONDecodeError:
            continue
        if len(chunk) == 2 and chunk[0] == 1 and isinstance(chunk[1], str):
            chunks.append(chunk[1])
    if not chunks:
        raise ParseError("page has no server-rendered Next.js Flight data")
    return "".join(chunks)


def flight_records(payload: str) -> dict[str, object]:
    decoder = json.JSONDecoder()
    records: dict[str, object] = {}
    for match in re.finditer(r"^([0-9a-f]+):(?=[\[\{])", payload, re.I | re.M):
        try:
            value, _ = decoder.raw_decode(payload, match.end())
        except json.JSONDecodeError:
            continue
        records[match[1]] = value
    return records


def json_properties(payload: str, property_name: str) -> Iterator[object]:
    decoder = json.JSONDecoder()
    for match in re.finditer(rf'"{re.escape(property_name)}"\s*:\s*(?=[\[\{{])', payload):
        try:
            value, _ = decoder.raw_decode(payload, match.end())
        except json.JSONDecodeError:
            continue
        yield value


def list_property(payload: str, property_name: str) -> list:
    for value in json_properties(payload, property_name):
        if isinstance(value, list) and value:
            return value
    raise ParseError(f"publisher's {property_name} array is missing or empty")
