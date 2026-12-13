"""Adapters for the observed public GitHub, SSR HTML, and Flight endpoints."""

import json
import re
from itertools import chain
from urllib.parse import urljoin, urlsplit

from .http import Fetch, public_url
from .models import BenchmarkRow
from .parsing import (
    Board,
    Markup,
    ParseError,
    effort_and_variant,
    flight_records,
    fraction_as_percent,
    json_properties,
    list_property,
    markdown_results,
    next_flight,
    nonnegative,
    number,
    obj,
    percent,
    rank,
    split_effort,
    table_rows,
    text,
    version,
)

_DOTTED_VERSION = r"(\d+(?:\.\d+)+)"


def _duration(value: str) -> float | None:
    if not re.fullmatch(r"\d+\s*[hms](?:\s+\d+\s*[hms])*", value, re.I):
        return None
    parts = re.findall(r"(\d+)\s*([hms])", value.lower())
    return float(sum(int(amount) * {"h": 3600, "m": 60, "s": 1}[unit] for amount, unit in parts))


def _harness_results(fetch: Fetch, url: str, *, lite: bool) -> Board:
    path = urlsplit(url).path.strip("/")
    if urlsplit(url).hostname != "github.com" or len(path.split("/")) != 2:
        raise ParseError("expected the public GitHub repository URL")
    response = fetch.get(f"https://raw.githubusercontent.com/{path}/HEAD/README.md")
    document = response.text
    if lite:
        raw_version = version(r"Lite dataset\s+v" + _DOTTED_VERSION, document, "Arena Lite dataset")
        board_version = f"lite-{raw_version}"
    else:
        board_version = version(
            r"frontierharness\.org/leaderboard/v" + _DOTTED_VERSION,
            document,
            "FrontierHarness Eval",
        )
    model_set = re.search(r"^\s*-\s+\*\*Models:\*\*\s+(.+)$", document, re.M)
    rows = []
    required = {
        "harness",
        "cost-per-pass",
        "pass-rate",
        "cache-hit-rate",
        "time-per-pass",
        "version",
    }
    for record in table_rows(markdown_results(document), required):
        harness, score = text(record["harness"]), percent(record["pass-rate"])
        if harness is None or score is None:
            continue
        rows.append(
            BenchmarkRow(
                harness_name=harness,
                score=score,
                score_unit="percent",
                pass_rate=score,
                cost_usd=nonnegative(record["cost-per-pass"]),
                duration_seconds=_duration(record["time-per-pass"]),
                cache_hit_rate=percent(record["cache-hit-rate"]),
                raw_metadata={
                    "harness_version": text(record["version"]),
                    "evaluation_models": text(model_set[1]) if model_set else None,
                    "cost_basis": "usd_per_pass",
                    "duration_basis": "seconds_per_pass",
                },
            )
        )
    return Board(board_version, public_url(response.url), rows)


def frontier_harness_eval(fetch: Fetch, url: str) -> Board:
    return _harness_results(fetch, url, lite=False)


def frontier_harness_arena(fetch: Fetch, url: str) -> Board:
    return _harness_results(fetch, url, lite=True)


def _frontiercode_dataset(fetch: Fetch, url: str, board_version: str) -> Board:
    # This release asset is also the data source for the publisher's All reasoning levels view.
    response = fetch.get(urljoin(url, f"/data/frontier-code-{board_version}/data.json"))
    try:
        payload = obj(response.json())
    except ValueError as error:
        raise ParseError("FrontierCode dataset is not valid JSON") from error
    models = payload.get("models")
    if not isinstance(models, list) or not models:
        raise ParseError("FrontierCode dataset has no model list")
    harnesses, efforts, results = (obj(payload.get(key)) for key in ("harness", "efforts", "data"))
    rows = []
    for model in models:
        name = text(model)
        if not name:
            raise ParseError("FrontierCode dataset contains an invalid model name")
        harness, levels = text(harnesses.get(model)), efforts.get(model)
        model_data = obj(results.get(model))
        if not harness or not isinstance(levels, list) or not levels:
            raise ParseError("FrontierCode dataset lacks a Harness or reasoning level list")
        for level in levels:
            mode = text(level)
            if not mode:
                raise ParseError("FrontierCode dataset contains an invalid reasoning level")
            metrics = obj(obj(model_data.get(level)).get("main"))
            score = fraction_as_percent(metrics.get("new_score"))
            if score is None:
                raise ParseError("FrontierCode dataset lacks a valid main score for a declared run")

            # The old HTML collector included the rendered "na" suffix in these model IDs.
            model_name = f"{name} na" if mode == "na" else name
            effort, variant = effort_and_variant(mode) if mode != "na" else (None, None)
            rows.append(
                BenchmarkRow(
                    model_name=model_name,
                    harness_name=harness,
                    effort=effort,
                    score=round(score, 10),
                    score_unit="percent",
                    pass_rate=fraction_as_percent(metrics.get("correct")),
                    cost_usd=nonnegative(metrics.get("cost")),
                    output_tokens=nonnegative(metrics.get("tokens")),
                    raw_metadata={
                        "cost_basis": "usd_per_rollout",
                        "output_tokens_basis": "per_rollout",
                        "flag_rate_percent": fraction_as_percent(metrics.get("flagged_rate")),
                        "rank_basis": "score",
                        "variant": variant,
                    },
                )
            )
    return Board(board_version, public_url(response.url), rows)


def cognition_frontiercode(fetch: Fetch, url: str) -> Board:
    response = fetch.get(url)
    page = Markup(response.text)
    index_names = " ".join(
        text(item.get("name")) or ""
        for item in page.structured_data
        if item.get("@type") == "ItemList"
    )
    board_version = version(
        r"FrontierCode\s+v?" + _DOTTED_VERSION + r"\s+Leaderboard", index_names, "FrontierCode"
    )
    if int(board_version.split(".", 1)[0]) >= 2:
        return _frontiercode_dataset(fetch, str(response.url), board_version)

    required = {"rank", "model", "harness", "score", "pass-rate", "cost-rollout", "output-tokens"}
    rows = []
    for record in table_rows(page.tables, required):
        model, effort, variant = split_effort(record["model"])
        if re.match(r"^(Fable|Haiku|Opus|Sonnet)\s+\d", model):
            model = f"Claude {model}"
        rank_value = rank(record["rank"])
        score = percent(record["score"])
        if not model or not record["harness"] or rank_value is None or score is None:
            continue
        rows.append(
            BenchmarkRow(
                model_name=model,
                harness_name=record["harness"],
                effort=effort,
                rank=rank_value,
                score=score,
                score_unit="percent",
                pass_rate=percent(record["pass-rate"]),
                cost_usd=nonnegative(record["cost-rollout"]),
                output_tokens=nonnegative(record["output-tokens"]),
                raw_metadata={
                    "cost_basis": "usd_per_rollout",
                    "output_tokens_basis": "per_rollout",
                    "flag_rate_percent": percent(record.get("flag-rate")),
                    "variant": variant,
                },
            )
        )
    return Board(board_version, public_url(response.url), rows)


_MAX_FLIGHT_DEPTH = 12


def _resolve_flight_shallow(
    value: object,
    records: dict[str, object],
    *,
    seen: frozenset[str] = frozenset(),
) -> object:
    while isinstance(value, str) and value.startswith("$") and len(seen) < _MAX_FLIGHT_DEPTH:
        ref_id = value.removeprefix("$L").removeprefix("$")
        if ref_id not in records or ref_id in seen:
            break
        seen = seen | {ref_id}
        value = records[ref_id]
    return value


def _resolve_flight(
    value: object,
    records: dict[str, object],
    *,
    depth: int = 0,
    seen: frozenset[str] = frozenset(),
) -> object:
    if depth >= _MAX_FLIGHT_DEPTH:
        return value
    if isinstance(value, str) and value.startswith("$"):
        ref_id = value.removeprefix("$L").removeprefix("$")
        if ref_id in records and ref_id not in seen:
            return _resolve_flight(
                records[ref_id],
                records,
                depth=depth + 1,
                seen=seen | {ref_id},
            )
        return value
    if isinstance(value, list):
        return [
            _resolve_flight(item, records, depth=depth + 1, seen=seen) for item in value
        ]
    if isinstance(value, dict):
        return {
            key: _resolve_flight(child, records, depth=depth + 1, seen=seen)
            for key, child in value.items()
        }
    return value


def _terminal_payload(payload: str) -> tuple[str, dict, list]:
    records = flight_records(payload)
    for value in chain(json_properties(payload, "data"), records.values()):
        data = obj(_resolve_flight_shallow(value, records))
        board = obj(_resolve_flight(data.get("leaderboard"), records))
        title = text(board.get("title")) or ""
        if re.fullmatch(r"Terminal-Bench\s+" + _DOTTED_VERSION, title, re.I):
            name = (text(board.get("name")) or "").replace("-", ".")
            raw_rows = _resolve_flight_shallow(data.get("rows"), records)
            if re.fullmatch(_DOTTED_VERSION, name) and isinstance(raw_rows, list):
                rows = [_resolve_flight(row, records) for row in raw_rows]
                return name, board, rows
    raise ParseError("Terminal-Bench leaderboard and version are missing from Flight data")


def terminal_bench(fetch: Fetch, url: str) -> Board:
    response = fetch.get(url)
    board_version, board, records = _terminal_payload(next_flight(response.text))
    rows = []
    for value in records:
        record = obj(value)
        if record.get("status") != "display" or record.get("leaderboard_id") != board.get("id"):
            continue
        meta, metrics = obj(record.get("metadata")), obj(record.get("metrics"))
        model = text(obj(meta.get("model_display")).get("label"))
        harness = text(obj(meta.get("agent_display")).get("label"))
        score, rank_value = percent(metrics.get("accuracy")), rank(record.get("rank"))
        if not model or not harness or score is None or rank_value is None:
            continue
        n_trials = rank(metrics.get("n_trials")) or rank(record.get("n_trials"))
        total_cost = nonnegative(metrics.get("total_cost_usd"))
        total_tokens = nonnegative(metrics.get("total_tokens"))
        output_tokens = nonnegative(metrics.get("output_tokens"))
        cached = nonnegative(metrics.get("cached_input_tokens"))
        cache_hit_rate = None
        if total_tokens is not None and output_tokens is not None and cached is not None:
            input_tokens = total_tokens - output_tokens
            if input_tokens > 0 and cached <= input_tokens:
                cache_hit_rate = 100 * cached / input_tokens
        rows.append(
            BenchmarkRow(
                model_name=model,
                harness_name=harness,
                effort=text(meta.get("reasoning_effort")),
                rank=rank_value,
                score=score,
                score_unit="percent",
                pass_rate=score,
                cost_usd=(total_cost / n_trials if total_cost is not None and n_trials else None),
                duration_seconds=nonnegative(metrics.get("avg_trial_duration_sec")),
                cache_hit_rate=cache_hit_rate,
                output_tokens=output_tokens,
                raw_metadata={
                    "external_id": text(record.get("id")),
                    "release_date": text(meta.get("date")),
                    "n_trials": n_trials,
                    "total_cost_usd": total_cost,
                    "cost_basis": "usd_per_trial",
                    "duration_basis": "seconds_per_trial",
                    "output_tokens_basis": "total_trials",
                    "accuracy_ci95_half_width": nonnegative(
                        metrics.get("accuracy_ci95_half_width")
                    ),
                },
            )
        )
    return Board(board_version, public_url(response.url), rows)


def artificial_analysis_models(fetch: Fetch, url: str) -> Board:
    response = fetch.get(url)
    payload = next_flight(response.text)
    evaluations = list_property(payload, "generalEvaluations")
    index_names = " ".join(
        text(obj(item).get("name")) or ""
        for item in evaluations
        if obj(item).get("href") == "/evaluations/artificial-analysis-intelligence-index"
    )
    board_version = version(
        r"Artificial Analysis Intelligence Index\s+v" + _DOTTED_VERSION,
        index_names,
        "Intelligence Index",
    )
    rows = []
    for value in list_property(payload, "initialModels"):
        record = obj(value)
        if record.get("deprecated") is True:
            continue
        model = text(obj(record.get("release")).get("name"))
        score = number(record.get("intelligenceIndex"))
        if not model or score is None:
            continue
        effort, variant = effort_and_variant(text(record.get("suffix")))
        rows.append(
            BenchmarkRow(
                model_name=model,
                effort=effort,
                score=score,
                score_unit="index",
                cost_usd=nonnegative(record.get("intelligenceIndexCostPerTask")),
                duration_seconds=nonnegative(record.get("intelligenceIndexTimePerTask")),
                raw_metadata={
                    "external_id": text(record.get("id")),
                    "display_name": text(record.get("name")),
                    "variant": variant,
                    "cost_basis": "usd_per_task",
                    "duration_basis": "seconds_per_task",
                },
            )
        )
    return Board(board_version, public_url(response.url), rows)


def _component_props(record: object) -> dict:
    if isinstance(record, list) and len(record) == 4 and record[0] == "$":
        return obj(record[3])
    return {}


def _featured_rows(payload: str, record_id: str) -> list:
    match = re.search(rf"^{record_id}:(?=\[)", payload, re.M)
    if match:
        record, _ = json.JSONDecoder().raw_decode(payload, match.end())
        props = _component_props(record)
        rows = _component_props(props.get("children")).get("rows")
        if isinstance(rows, list):
            return rows
    raise ParseError("the referenced Artificial Analysis featured rows are missing")


def _coding_rows(payload: str) -> list:
    featured = {}
    resolved = []
    for value in list_property(payload, "benchmarkRows"):
        if isinstance(value, str):
            ref = re.fullmatch(r"\$([\da-f]+):props:children:props:rows:(\d+)", value)
            if ref is not None and ref[1] not in featured:
                featured[ref[1]] = _featured_rows(payload, ref[1])
            if ref is None or int(ref[2]) >= len(featured[ref[1]]):
                raise ParseError(
                    "an Artificial Analysis benchmarkRows reference could not be resolved"
                )
            value = featured[ref[1]][int(ref[2])]
        resolved.append(value)
    return resolved


def _coding_protocol(record: dict) -> tuple[str | None, str | None]:
    versions = obj(record.get("versions"))
    if not versions or len(versions) != rank(record.get("indexComponentCount")):
        return None, None
    known = {}
    for component, interval in versions.items():
        minimum = text(obj(obj(interval).get("min")).get("version"))
        maximum = text(obj(obj(interval).get("max")).get("version"))
        if not re.fullmatch(r"[\w.-]+", component) or minimum is None or minimum != maximum:
            return None, None
        known[minimum] = None
    return "+".join(sorted(versions)), next(iter(known)) if len(known) == 1 else None


def artificial_analysis_coding_agents(fetch: Fetch, url: str) -> Board:
    response = fetch.get(url)
    page = response.text
    board_version = version(r"Coding Agent Index\s+v" + _DOTTED_VERSION, page, "Coding Agent Index")
    rows = []
    for value in _coding_rows(next_flight(page)):
        record = obj(value)
        model_data, display = obj(record.get("model")), obj(record.get("display"))
        model_version = text(obj(model_data.get("release")).get("shortName"))
        model = model_version
        effort, variant = effort_and_variant(text(model_data.get("suffix")))
        if model is None:
            model, effort, variant = split_effort(text(display.get("model")) or "")
        harness = text(record.get("agentName"))
        score = fraction_as_percent(record.get("indexScore"))
        if not model or not harness or score is None:
            continue
        mean = obj(record.get("mean"))
        evaluation_set, harness_version = _coding_protocol(record)
        effort = effort or text(obj(model_data.get("effort")).get("slug"))
        rows.append(
            BenchmarkRow(
                model_name=model,
                harness_name=harness,
                effort=effort,
                score=score,
                score_unit="index",
                cost_usd=nonnegative(mean.get("costUsd")),
                duration_seconds=nonnegative(mean.get("agentWallTimeSec")),
                cache_hit_rate=fraction_as_percent(mean.get("cacheHitRate")),
                output_tokens=nonnegative(mean.get("outputTokens")),
                raw_metadata={
                    "external_id": text(record.get("id")),
                    "variant": variant,
                    "is_router": record.get("isRouter") is True,
                    "is_unavailable": record.get("isUnavailable") is True,
                    "components": rank(record.get("indexComponentCount")),
                    "evaluation_set": evaluation_set,
                    "harness_version": harness_version,
                    "model_version": model_version,
                    "cost_basis": "usd_per_task",
                    "duration_basis": "wall_seconds_per_task",
                    "output_tokens_basis": "mean_per_task",
                },
            )
        )
    return Board(board_version, public_url(response.url), rows)


def benchmark_almanac(fetch: Fetch, url: str) -> Board:
    response = fetch.get(urljoin(url, "/models/"))
    rows = []
    for record in table_rows(Markup(response.text).tables, {"model", "eci", "aa-index", "lab"}):
        score, model = number(record["eci"]), text(record["model"])
        if score is None or model is None:
            continue
        rows.append(
            BenchmarkRow(
                model_name=model,
                score=score,
                score_unit="index",
                raw_metadata={
                    "lab": text(record["lab"]),
                    "release_date": text(record.get("released")),
                    "score_source_url": "https://epoch.ai/eci",
                },
            )
        )
    # The catalog attributes the index to Epoch, without publishing a methodology version.
    return Board("epoch-eci:unversioned", public_url(response.url), rows)
