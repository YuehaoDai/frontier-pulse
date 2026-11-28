"""Compute rankings, Pareto metrics, and percentiles from published cohorts."""

import math
from itertools import groupby

from .snapshots import invalid_snapshot, records

LAYERS = ("model", "model_harness", "harness")


def _text(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise invalid_snapshot()
    return value


def _number(value: object) -> int | float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise invalid_snapshot()
    return value


def _entities(run: dict) -> list[dict]:
    entities = [run.get(key) for key in ("model", "harness") if run.get(key) is not None]
    if not entities or any(not isinstance(entity, dict) for entity in entities):
        raise invalid_snapshot()
    return entities


def _matches(run: dict, query: str | None, entities: list[str] | None) -> bool:
    if query is None and not entities:
        return True
    parts = [_text(run.get("subject_id"))]
    for entity in _entities(run):
        parts.extend(_text(entity.get(key)) for key in ("id", "name", "version"))
    text = " ".join(parts).casefold()
    return (query is None or query.casefold() in text) and (
        not entities or any(term.casefold() in text for term in entities)
    )


def _percentiles(ordered: list[dict]) -> tuple[dict[str, int], dict[str, float]]:
    ranks, percentiles = {}, {}
    position = 1
    for _, group in groupby(ordered, key=lambda row: row["score"]):
        tied = list(group)
        midrank = position + (len(tied) - 1) / 2
        for row in tied:
            ranks[row["subject_id"]] = position
            if len(ordered) > 1:
                percentiles[row["subject_id"]] = 100 * (len(ordered) - midrank) / (len(ordered) - 1)
        position += len(tied)
    return ranks, percentiles


def _pareto(runs: list[dict], direction: int, cost_basis: dict | None) -> dict:
    # Sort tied costs with the best score first. A point that improves the running
    # best is non-dominated, and identical coordinates share frontier membership.
    points = (
        sorted(
            (row for row in runs if row["score"] is not None and row["cost"] is not None),
            key=lambda row: (row["cost"], direction * row["score"], row["subject_id"]),
        )
        if cost_basis is not None
        else []
    )
    frontier, distinct = [], []
    for row in points:
        if not distinct or direction * row["score"] < direction * distinct[-1]["score"]:
            distinct.append(row)
        last = distinct[-1]
        if (row["cost"], row["score"]) == (last["cost"], last["score"]):
            frontier.append(row["subject_id"])

    knee, distance = None, 1e-12
    if len(distinct) >= 3:
        first, last = distinct[0], distinct[-1]
        for row in distinct[1:-1]:
            x = (row["cost"] - first["cost"]) / (last["cost"] - first["cost"])
            y = (row["score"] - first["score"]) / (last["score"] - first["score"])
            candidate = abs(x - y) / math.sqrt(2)
            if candidate > distance + 1e-12:
                knee, distance = row["subject_id"], candidate

    lowest = [row["subject_id"] for row in points if row["cost"] == points[0]["cost"]]
    highlighted = set(frontier).union(lowest)
    return {
        "frontier": frontier,
        "knee": knee,
        "lowest_cost": lowest,
        "points": [
            {key: row[key] for key in ("subject_id", "score", "cost")}
            for row in points
            if row["subject_id"] in highlighted
        ],
        "missing_cost": sum(row["cost"] is None for row in runs),
        "missing_score": sum(row["cost"] is not None and row["score"] is None for row in runs),
    }


def _view(cohort: dict, query: str | None, entities: list[str] | None, limit: int) -> dict:
    metric = cohort["metric"]
    if metric["better"] not in {"higher", "lower"}:
        raise invalid_snapshot()
    direction = -1 if metric["better"] == "higher" else 1
    runs = records(cohort, "runs")
    identifiers = set()
    for row in runs:
        subject = _text(row.get("subject_id"))
        if subject in identifiers:
            raise invalid_snapshot()
        identifiers.add(subject)
        if row["score"] is not None:
            _number(row["score"])
        if row["cost"] is not None and (_number(row["cost"]) < 0 or cohort["cost_basis"] is None):
            raise invalid_snapshot()
        if row["rank"] is not None and (type(row["rank"]) is not int or row["rank"] < 1):
            raise invalid_snapshot()

    ordered = sorted(
        (row for row in runs if row["score"] is not None),
        key=lambda row: (direction * row["score"], row["subject_id"]),
    )
    ranks, percentiles = _percentiles(ordered)
    pareto = _pareto(runs, direction, cohort["cost_basis"])
    matching = []
    for row in runs:
        if _matches(row, query, entities):
            subject = row["subject_id"]
            rank = row["rank"]
            source = "published" if rank is not None else None
            if rank is None and subject in ranks:
                rank, source = ranks[subject], "calculated"
            matching.append(
                {
                    **row,
                    "rank": rank,
                    "rank_source": source,
                    "percentile": percentiles.get(subject),
                }
            )
    matching.sort(
        key=lambda row: (
            {"published": 0, "calculated": 1, None: 2}[row["rank_source"]],
            row["rank"] or 0,
            row["subject_id"],
        )
    )
    return {
        **{
            key: cohort[key]
            for key in (
                "layer",
                "benchmark",
                "task_set",
                "protocol",
                "fixed_model",
                "fixed_harness",
                "metric",
                "cost_basis",
            )
        },
        "cohort_id": cohort["id"],
        "sample_count": len(ordered),
        "total_runs": len(runs),
        "matched_runs": len(matching),
        "runs": matching[:limit],
        "pareto": pareto,
    }


def _composite(
    definition: dict,
    cohorts: dict[str, dict],
    query: str | None,
    entities: list[str] | None,
    limit: int,
) -> dict:
    components, members, measurements = [], {}, {}
    layer = definition["layer"]
    weights = records(definition, "components")
    if (
        definition["method"] != "weighted_midrank_v1"
        or len(weights) < 2
        or len({row["cohort_id"] for row in weights}) != len(weights)
        or not math.isclose(math.fsum(_number(row["weight_pct"]) for row in weights), 100)
    ):
        raise invalid_snapshot()
    settings = None
    for row in weights:
        identifier, weight = row["cohort_id"], row["weight_pct"]
        board = cohorts[identifier]
        if board["layer"] != layer or not 0 < weight <= 100:
            raise invalid_snapshot()
        if layer == "harness":
            current = (board["fixed_model"], board["protocol"]["settings_id"])
            if settings is not None and settings != current:
                raise invalid_snapshot()
            settings = current
        runs = records(board, "runs")
        higher = board["metric"]["better"] == "higher"
        ordered = sorted(
            (run for run in runs if run["score"] is not None),
            key=lambda run: _number(run["score"]),
            reverse=higher,
        )
        _, measurements[identifier] = _percentiles(ordered)
        components.append(
            {
                "cohort_id": identifier,
                "weight_pct": weight,
                "benchmark": board["benchmark"],
                "sample_count": len(ordered),
            }
        )
        for run in runs:
            if _matches(run, query, entities):
                members.setdefault(run["subject_id"], run)

    results = []
    for subject, run in members.items():
        percentiles = {
            row["cohort_id"]: measurements[row["cohort_id"]].get(subject) for row in components
        }
        coverage = sum(value is not None for value in percentiles.values())
        combined = (
            math.fsum(percentiles[row["cohort_id"]] * row["weight_pct"] / 100 for row in components)
            if coverage == len(components)
            else None
        )
        results.append(
            {
                "subject_id": subject,
                "model": run["model"],
                "harness": run["harness"],
                "percentiles": percentiles,
                "coverage": coverage,
                "weighted_percentile": combined,
            }
        )
    results.sort(
        key=lambda row: (
            -(row["weighted_percentile"] if row["weighted_percentile"] is not None else -1),
            row["subject_id"],
        )
    )
    return {
        **{key: definition[key] for key in ("id", "label", "layer", "method")},
        "components": components,
        "rows": results[:limit],
    }


def compare(
    snapshot: dict,
    *,
    layer: str | None = None,
    benchmark: str | None = None,
    cohort_id: str | None = None,
    query: str | None = None,
    entities: list[str] | None = None,
    limit: int,
) -> dict:
    cohorts = {}
    for row in snapshot["cohorts"]:
        identifier = _text(row.get("id"))
        if identifier in cohorts or row["layer"] not in LAYERS:
            raise invalid_snapshot()
        cohorts[identifier] = row

    results = []
    for identifier, row in cohorts.items():
        if layer is not None and row["layer"] != layer:
            continue
        if cohort_id is not None and identifier != cohort_id:
            continue
        if benchmark is not None and not any(
            benchmark.casefold() in _text(value).casefold()
            for value in (identifier, row["benchmark"]["id"], row["benchmark"]["name"])
        ):
            continue
        view = _view(row, query, entities, limit)
        if view["matched_runs"] or (query is None and not entities):
            results.append(view)

    selected_ids = {row["cohort_id"] for row in results}
    composites = []
    for definition in snapshot["composites"]:
        if not any(row["cohort_id"] in selected_ids for row in records(definition, "components")):
            continue
        view = _composite(definition, cohorts, query, entities, limit)
        if view["rows"]:
            composites.append(view)
    return {"cohorts": results, "composites": composites}
