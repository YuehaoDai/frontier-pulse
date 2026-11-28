"""Rebuild LiveBench Overall from its public release CSV and suite weights."""

import csv
import io
import json
import re
from datetime import date
from statistics import mean
from urllib.parse import urljoin, urlsplit

from .http import Fetch, public_url
from .models import BenchmarkRow
from .parsing import (
    Board,
    Markup,
    ParseError,
    nonnegative,
    obj,
    percent,
    rank,
    split_effort,
    version,
)

_RELEASE_LIST = re.compile(r'=\s*(\[\s*"\d{8}"(?:\s*,\s*"\d{8}")*\s*\])')
_JS_STRING = r'"(?:[^"\\]|\\.)*"'
_MODEL_META = re.compile(
    r"(?P<id>" + _JS_STRING + r"|[\w$]+)\s*:\s*\{\s*displayName\s*:\s*"
    r"(?P<name>" + _JS_STRING + r")(?P<fields>[^{}]*)"
)


def _release(script: str) -> date:
    lists = {tuple(json.loads(match[1])) for match in _RELEASE_LIST.finditer(script)}
    if len(lists) != 1 or "/table.csv" not in script or "./data/" not in script:
        raise ParseError("LiveBench application has no unique dated release list")
    try:
        return max(date.fromisoformat(item) for item in lists.pop())
    except ValueError:
        raise ParseError("LiveBench application contains an invalid release date") from None


def _labels(script: str) -> dict[str, tuple[str, str | None, str | None]]:
    labels = {}
    for match in _MODEL_META.finditer(script):
        try:
            slug = match["id"]
            if slug.startswith('"'):
                slug = json.loads(slug)
            name, effort, variant = split_effort(json.loads(match["name"]))
        except json.JSONDecodeError:
            continue
        setting = re.search(r'\beffort\s*:\s*"([a-z-]+)"', match["fields"], re.I)
        labels[slug] = name, setting[1].lower() if setting else effort, variant
    return labels


def _csv(document: str) -> tuple[set[str], list[dict[str, str]]]:
    rows = csv.DictReader(io.StringIO(document.lstrip("\ufeff")))
    columns = set(rows.fieldnames or [])
    if "model" not in columns:
        return columns, []
    return columns, [row for row in rows if row.get("model")]


def _suites(value: object, columns: set[str]) -> dict[str, tuple[list[str], float]]:
    categories = obj(value)
    weights = obj(categories.get("_overall_weights"))
    suites = {}
    for name, fields in categories.items():
        if name == "_overall_weights":
            continue
        if (
            not isinstance(fields, list)
            or not fields
            or not all(isinstance(field, str) and field in columns for field in fields)
        ):
            raise ParseError("LiveBench categories do not match the score CSV columns")
        weight = nonnegative(weights.get(name, 1))
        if not weight:
            raise ParseError("LiveBench categories have an invalid Overall weight")
        suites[name] = (fields, weight)
    if not suites:
        raise ParseError("LiveBench categories are missing")
    return suites


def _overall(row: dict, suites: dict[str, tuple[list[str], float]]) -> float | None:
    total = total_weight = 0.0
    for fields, weight in suites.values():
        scores = [score for field in fields if (score := percent(row.get(field))) is not None]
        if scores:
            total += mean(scores) * weight
            total_weight += weight
    return round(total / total_weight, 2) if total_weight else None


def _cost_per_task(row: dict, columns: set[str]) -> float | None:
    total_cost, task_count = 0.0, 0
    for column in sorted(columns):
        amount, tasks = nonnegative(row.get(column)), rank(row.get(f"nq_{column}"))
        if amount is not None and tasks:
            total_cost += amount
            task_count += tasks
    return total_cost / task_count if task_count else None


def livebench(fetch: Fetch, url: str) -> Board:
    landing = fetch.get(url)
    release_series = version(r"LiveBench\s+v?(\d+(?:\.\d+)+)", landing.text, "LiveBench")
    scripts = [
        urljoin(str(landing.url), src)
        for src in Markup(landing.text).script_sources
        if re.search(r"/static/js/main\.[\w-]+\.js$", urlsplit(src).path)
    ]
    if len(scripts) != 1 or urlsplit(scripts[0]).netloc != urlsplit(str(landing.url)).netloc:
        raise ParseError("LiveBench public application bundle is missing")
    script = fetch.get(scripts[0]).text
    release = _release(script)
    data_base = urljoin(str(landing.url), f"/data/{release:%Y%m%d}/")
    table = fetch.get(urljoin(data_base, "table.csv"))
    columns, records = _csv(table.text)
    if not records:
        raise ParseError("LiveBench score CSV has no model rows")
    categories = fetch.get(urljoin(data_base, "categories.json")).json()
    suites = _suites(categories, columns)
    cost = fetch.optional(urljoin(data_base, "cost.csv"))
    costs = {row["model"]: row for row in _csv(cost.text)[1]} if cost is not None else {}
    scored_columns = {field for fields, _ in suites.values() for field in fields}
    labels = _labels(script)
    rows = []
    for record in records:
        slug = record["model"]
        score = _overall(record, suites)
        if score is None:
            continue
        model, effort, variant = labels.get(slug, (slug, None, None))
        model_costs = costs.get(slug, {})
        rows.append(
            BenchmarkRow(
                model_name=model,
                effort=effort,
                score=score,
                score_unit="percent",
                cost_usd=_cost_per_task(model_costs, scored_columns),
                output_tokens=nonnegative(model_costs.get("avg_output_tokens")),
                raw_metadata={
                    "external_id": slug,
                    "variant": variant,
                    "release_date": release.isoformat(),
                    "cost_basis": "usd_per_task",
                    "output_tokens_basis": "published_mean",
                },
            )
        )
    return Board(f"{release_series}/{release.isoformat()}", public_url(table.url), rows)
