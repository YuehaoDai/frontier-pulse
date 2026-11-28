"""Adapt M1 observations to comparable, versioned dashboard cohorts."""

import re
from collections.abc import Sequence

from ..collectors.benchmarks import BenchmarkEntry, SourceFetchResult
from ..config import FrontierConfig
from ..public_data import clean_text, public_url, stable_id, upstream_time, utc_time
from ..publication.schema import Evidence
from .ecosystem import merge_evidence

_LAYERS = {"model": "model", "coding_agent": "model_harness", "harness": "harness"}
_COSTS = {
    "usd_per_task": "平均每个已开始的评测任务支出",
    "usd_per_trial": "评测试验总支出除以试验数",
    "usd_per_rollout": "每次评测 rollout 的支出",
}


def _entity(name, version, prefix) -> dict | None:
    name, version = clean_text(name), clean_text(version)
    if not name or not version:
        return None
    return {"id": stable_id(prefix, name.casefold(), version), "name": name, "version": version}


def _setup(row: BenchmarkEntry) -> tuple[str, str, str, str, str, str] | None:
    version, source, meta = row.board_version, row.source_id, row.raw_metadata
    if source == "livebench" and re.fullmatch(r"\d+(?:\.\d+)+/\d{4}-\d\d-\d\d", version):
        return (
            version.split("/", 1)[1],
            version,
            "published_livebench_suite",
            "suite_protocol",
            "suite_budget",
            "LiveBench 发布日的任务与 Overall 加权方法",
        )
    if source == "artificial_analysis_models" and re.fullmatch(r"\d+(?:\.\d+)+", version):
        return (
            version,
            version,
            "published_aa_intelligence_suite",
            "index_protocol",
            "index_budget",
            "Artificial Analysis Intelligence Index 公开方法和组件",
        )
    if (
        source == "artificial_analysis_coding_agents"
        and re.fullmatch(r"\d+(?:\.\d+)+", version)
        and (components := clean_text(meta.get("evaluation_set")))
    ):
        return (
            components,
            version,
            "published_aa_coding_suite",
            "index_protocol",
            "index_budget",
            "Artificial Analysis Coding Agent Index 已声明的组件与版本",
        )
    values = tuple(
        clean_text(meta.get(key))
        for key in (
            "task_set_version",
            "evaluator_version",
            "environment_id",
            "settings_id",
            "budget_id",
            "protocol_description",
        )
    )
    return values if all(values) else None


def _row(
    cfg: FrontierConfig,
    entry: BenchmarkEntry,
    source_label: str,
) -> tuple[dict, dict] | None:
    setup = _setup(entry)
    if setup is None:
        return None
    meta, layer, source = entry.raw_metadata, _LAYERS[entry.layer], entry.source_id
    task_version, evaluator, environment, settings, budget, description = setup
    if meta.get("is_router") is True or meta.get("is_unavailable") is True:
        return None
    version = meta.get("model_version")
    if not version and source in {"livebench", "artificial_analysis_models"}:
        # These two feeds use the release label as their model identity.
        version = entry.model_name
    model = _entity(entry.model_name, version, "model")
    harness = _entity(entry.harness_name, meta.get("harness_version"), "harness")
    fixed_model = _entity(meta.get("fixed_model"), meta.get("fixed_model_version"), "model")
    fixed_harness = _entity(meta.get("fixed_harness"), meta.get("fixed_harness_version"), "harness")
    if layer != "harness" and model is None or layer != "model" and harness is None:
        return None
    if layer == "harness" and fixed_model is None:
        return None
    if layer != "model":
        fixed_harness = None
    if layer != "harness":
        fixed_model = None

    src = next(s for s in cfg.sources.sources if s.id == source)
    source_url = public_url(meta.get("score_source_url")) or public_url(meta.get("data_url"))
    source_url = source_url or public_url(str(entry.source_url))
    if not source_url:
        return None

    basis = meta.get("cost_basis")
    cost = (
        {
            "unit": "usd_per_task",
            "scope": _COSTS[basis],
            "metering_id": basis,
            "pricing_at": None,
            "input_token_share": None,
        }
        if basis in _COSTS
        else None
    )
    percent = entry.score_unit == "percent"
    metric = {
        "id": f"{source}_score",
        "label": "得分",
        "better": "higher",
        "unit": "percentage_points" if percent else "points",
        "scale_min": 0 if percent else None,
        "scale_max": 100 if percent else None,
    }
    subject_id = stable_id(
        "subject",
        layer,
        model["id"] if model else None,
        harness["id"] if harness else None,
        entry.effort,
        meta.get("variant"),
    )
    started_tasks = meta.get("n_trials")
    task_count = meta.get("task_count")
    cohort = {
        "layer": layer,
        "benchmark": {"id": source, "name": source_label, "version": entry.board_version},
        "task_set": {
            "id": stable_id("tasks", source, task_version),
            "version": task_version,
            "task_count": task_count if type(task_count) is int and task_count > 0 else None,
        },
        "protocol": {
            "evaluator_version": evaluator,
            "environment_id": stable_id("env", source, environment, meta.get("duration_basis")),
            "settings_id": stable_id("settings", settings, entry.effort, meta.get("variant")),
            "budget_id": stable_id("budget", budget),
            "description": description,
        },
        "fixed_model": fixed_model,
        "fixed_harness": fixed_harness,
        "metric": metric,
        "cost_basis": cost,
    }
    cohort["id"] = stable_id("cohort", cohort)
    run = {
        "subject_id": subject_id,
        "model": model,
        "harness": harness,
        "rank": entry.rank if source in {"terminal_bench", "cognition_frontiercode"} else None,
        "score": entry.score,
        "cost": entry.cost_usd if cost else None,
        "started_tasks": started_tasks
        if type(started_tasks) is int and started_tasks >= 0
        else None,
        "runtime_seconds": entry.duration_seconds if meta.get("duration_basis") else None,
        "evidence": [
            Evidence(
                source_id=source,
                source_url=source_url,
                observed_at=utc_time(entry.observed_at),
                published_at=upstream_time(meta.get("release_date")),
                external_id=clean_text(meta.get("external_id")) or None,
                kind="primary" if src.tier == "T1" else "discovery",
            ).model_dump()
        ],
    }
    return cohort, run


def build_benchmarks(
    config: FrontierConfig, boards: Sequence[SourceFetchResult]
) -> tuple[dict, bool]:
    labels = {source.id: source.name for source in config.sources.sources}
    cohorts = {}
    incomplete = False
    for board in boards:
        entries = sorted(board.entries, key=lambda row: (row.identity, row.rank))
        for row in entries:
            mapped = _row(config, row, labels[board.source_id])
            if mapped is None:
                incomplete = True
                continue
            cohort, run = mapped
            _, runs = cohorts.setdefault(cohort["id"], (cohort, {}))
            identifier = run["subject_id"]
            if identifier not in runs:
                runs[identifier] = run
            else:
                previous = runs[identifier]
                if (previous["score"], previous["cost"]) != (run["score"], run["cost"]):
                    incomplete = True
                    continue
                evidence = previous["evidence"] + run["evidence"]
                previous["evidence"] = merge_evidence(
                    [Evidence.model_validate(e) for e in evidence],
                )
    return {
        "cohorts": [
            {
                **cohort,
                "runs": sorted(
                    runs.values(),
                    key=lambda run: (
                        -run["score"],
                        run["subject_id"],
                    ),
                ),
            }
            for _, (cohort, runs) in sorted(cohorts.items())
        ],
        "composites": [],
    }, incomplete
