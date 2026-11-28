"""Publish comparable cohorts using the methodology of each leaderboard."""

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from ..collectors.benchmarks import BenchmarkEntry, SourceFetchResult
from ..config import FrontierConfig
from ..public_data import clean_text, public_url, stable_id, upstream_time, utc_time
from ..publication.schema import Evidence
from .ecosystem import merge_evidence

_LAYERS = {"model": "model", "coding_agent": "model_harness", "harness": "harness"}
_COSTS = {
    "usd_per_task": "平均每个评测任务支出",
    "usd_per_trial": "评测试验总支出除以试验数",
    "usd_per_rollout": "每次评测 rollout 的支出",
    "usd_per_pass": "每次通过任务的支出",
}


@dataclass(frozen=True)
class _Board:
    name: str
    category: str
    metric: str
    description: str


_BOARDS = {
    "livebench": _Board(
        "LiveBench", "综合推理", "Overall 综合得分", "按发布日任务集计算各能力的加权总分。"
    ),
    "artificial_analysis_models": _Board(
        "Artificial Analysis Intelligence Index", "综合推理", "Intelligence Index",
        "按公开方法汇总模型的推理、知识、编码和长上下文等能力。",
    ),
    "artificial_analysis_coding_agents": _Board(
        "Artificial Analysis Coding Agents", "代码与 Agent", "Coding Agent Index",
        "按同版指数比较模型与编码 Agent 组合，覆盖终端、软件工程与代码库问答任务。",
    ),
    "terminal_bench": _Board(
        "Terminal-Bench", "终端实战", "终端任务通过率",
        "比较模型与 Agent 在真实终端任务中的通过率，成本按试验计。",
    ),
    "cognition_frontiercode": _Board(
        "Cognition FrontierCode", "代码与 Agent", "FrontierCode 得分",
        "比较模型与 Harness 完成软件工程任务的表现，保留官方得分与每次 rollout 成本。",
    ),
    "frontier_harness_eval": _Board(
        "FrontierHarness Eval", "代码与 Agent", "任务通过率",
        "比较完整任务集上的 Harness 汇总结果，成本和耗时按通过任务计。",
    ),
    "frontier_harness_arena": _Board(
        "FrontierHarness Arena", "代码与 Agent", "Lite 任务通过率",
        "比较 Lite 任务集上的 Harness 汇总结果，成本和耗时按通过任务计。",
    ),
    "benchmark_almanac": _Board(
        "Benchmark Almanac", "综合年鉴", "Epoch Capabilities Index",
        "年鉴转载的公开模型能力指数，保留原始分数和指标出处。",
    ),
}


def _entity(name, version, prefix) -> dict | None:
    name, version = clean_text(name), clean_text(version)
    if not name:
        return None
    version = version or "未公布"
    return {"id": stable_id(prefix, name.casefold(), version), "name": name, "version": version}


def _shared(rows: Sequence[BenchmarkEntry], field: str):
    values = {value for row in rows if (value := row.raw_metadata.get(field)) is not None}
    return next(iter(values)) if len(values) == 1 else None


def _setup(rows: Sequence[BenchmarkEntry], source_label: str) -> dict | None:
    """Describe the published board, keeping per-run settings out of its identity."""
    row = rows[0]
    source, version = row.source_id, row.board_version
    layer = _LAYERS[row.layer]
    board = _BOARDS.get(source)
    task = evaluator = version
    environment, settings, budget = "published", "published", "published"
    evaluation_models = (
        clean_text(_shared(rows, "evaluation_models")) or None if layer == "harness" else None
    )
    if board is None:
        fields = [clean_text(_shared(rows, field)) for field in (
            "task_set_version", "evaluator_version", "environment_id", "settings_id",
            "budget_id", "protocol_description",
        )]
        if not all(fields):
            return None
        task, evaluator, environment, settings, budget, description = fields
        board = _Board(source_label, "基准评测", "得分", description)
    elif source == "livebench":
        task = version.rsplit("/", 1)[-1]
    elif source == "artificial_analysis_coding_agents":
        task = clean_text(_shared(rows, "evaluation_set")) or version
    elif source == "benchmark_almanac":
        name = clean_text(_shared(rows, "sub_benchmark_label"))
        metric = name or (board.metric if row.sub_benchmark == "epoch-eci" else
                          clean_text(row.sub_benchmark) or "公开模型指数")
        board = _Board(board.name, board.category, metric, board.description)
        task = clean_text(_shared(rows, "sub_benchmark_version")) or version

    fixed_model = (
        _entity(_shared(rows, "fixed_model"), _shared(rows, "fixed_model_version"), "model")
        if layer == "harness" else None
    )
    fixed_harness = (
        _entity(_shared(rows, "fixed_harness"), _shared(rows, "fixed_harness_version"), "harness")
        if layer == "model" else None
    )
    if layer == "harness" and fixed_model is None and source not in {
        "frontier_harness_eval", "frontier_harness_arena",
    }:
        return None

    basis = _shared(rows, "cost_basis")
    cost = {
        "unit": basis, "scope": _COSTS[basis], "metering_id": basis,
        "pricing_at": None, "input_token_share": None,
    } if basis in _COSTS else None
    units = {entry.score_unit for entry in rows}
    if len(units) != 1:
        return None
    percent = units == {"percent"}
    metric_id = f"{source}_score"
    if row.sub_benchmark:
        metric_id = stable_id("metric", source, row.sub_benchmark)
    shown_version = "版本待公布" if version.endswith(":unversioned") else version
    title_parts = [board.name, board.metric] if row.sub_benchmark else [board.name]
    task_count = _shared(rows, "task_count")
    cohort = {
        "layer": layer,
        "label": " · ".join([*title_parts, shown_version]),
        "description": board.description,
        "category": board.category,
        "metric_label": board.metric,
        "benchmark": {"id": source, "name": board.name, "version": version},
        "task_set": {
            "id": stable_id("tasks", source, row.sub_benchmark, task),
            "version": task,
            "task_count": task_count if type(task_count) is int and task_count > 0 else None,
        },
        "protocol": {
            "evaluator_version": evaluator,
            "environment_id": stable_id("env", source, environment, evaluation_models),
            "settings_id": stable_id("settings", source, version, settings),
            "budget_id": stable_id("budget", source, budget),
            "description": board.description,
        },
        "fixed_model": fixed_model,
        "fixed_harness": fixed_harness,
        "evaluation_models": evaluation_models,
        "metric": {
            "id": metric_id, "label": board.metric, "better": "higher",
            "unit": "percentage_points" if percent else "points",
            "scale_min": 0 if percent else None, "scale_max": 100 if percent else None,
        },
        "cost_basis": cost,
    }
    cohort["id"] = stable_id(
        "cohort", source, version, row.sub_benchmark, layer, task, evaluator, environment,
        settings, budget, evaluation_models, fixed_model, fixed_harness, basis, sorted(units),
    )
    return cohort


def _run(entry: BenchmarkEntry, cost_basis: dict | None, tier: str) -> dict | None:
    meta, layer, source = entry.raw_metadata, _LAYERS[entry.layer], entry.source_id
    model = _entity(
        entry.model_name, meta.get("model_version") or entry.model_name, "model",
    ) if layer != "harness" else None
    harness = _entity(entry.harness_name, meta.get("harness_version"), "harness")
    source_url = (
        public_url(meta.get("score_source_url")) or public_url(meta.get("data_url"))
        or public_url(str(entry.source_url))
    )
    if not source_url or (layer != "harness" and model is None) or (
        layer != "model" and harness is None
    ):
        return None
    effort = clean_text(entry.effort) or None
    variant = clean_text(meta.get("variant")) or None
    name = " × ".join(entity["name"] for entity in (model, harness) if entity)
    qualifiers = ", ".join(value for value in (effort, variant) if value)
    started = meta.get("n_trials")
    official_rank = source in {"terminal_bench", "cognition_frontiercode"}
    return {
        "subject_id": stable_id(
            "subject", layer, model["id"] if model else None, harness["id"] if harness else None,
            effort, variant,
        ),
        "display_name": f"{name} ({qualifiers})" if qualifiers else name,
        "model": model,
        "harness": harness,
        "effort": effort,
        "variant": variant,
        "evaluation_set": clean_text(meta.get("evaluation_set")) or None,
        "rank": entry.rank if official_rank and meta.get("rank_basis") != "score" else None,
        "score": entry.score,
        "cost": entry.cost_usd
        if cost_basis and meta.get("cost_basis") == cost_basis["unit"] else None,
        "started_tasks": started if type(started) is int and started >= 0 else None,
        "runtime_seconds": entry.duration_seconds if meta.get("duration_basis") else None,
        "evidence": [Evidence(
            source_id=source,
            source_url=source_url,
            observed_at=utc_time(entry.observed_at),
            published_at=upstream_time(meta.get("release_date")),
            external_id=clean_text(meta.get("external_id")) or None,
            kind="primary" if tier == "T1" else "discovery",
        ).model_dump()],
    }


def _named_runs(runs: list[dict]) -> list[dict]:
    names = Counter(run["display_name"] for run in runs)
    for run in runs:
        name = run["display_name"]
        if names[name] > 1:
            versions = " / ".join(entity["version"] for key in ("model", "harness")
                                  if (entity := run[key]))
            run["display_name"] = f"{name} · {versions}"
    return sorted(runs, key=lambda run: (-run["score"], run["subject_id"]))


def build_benchmarks(
    config: FrontierConfig, boards: Sequence[SourceFetchResult]
) -> tuple[dict, bool]:
    sources = {source.id: source for source in config.sources.sources}
    cohorts, mapped, incomplete = {}, set(), set()
    for board in boards:
        source = sources.get(board.source_id)
        groups = defaultdict(list)
        for row in board.entries:
            # Routers and unavailable configurations are marked by their publisher.
            if row.raw_metadata.get("is_router") is not True and row.raw_metadata.get(
                "is_unavailable"
            ) is not True:
                groups[row.sub_benchmark].append(row)
        if source is None or not groups:
            incomplete.add(board.source_id)
            continue
        for entries in groups.values():
            cohort = _setup(entries, source.name)
            if cohort is None:
                incomplete.add(board.source_id)
                continue
            _, runs = cohorts.setdefault(cohort["id"], (cohort, {}))
            for entry in sorted(entries, key=lambda row: (row.identity, row.rank)):
                run = _run(entry, cohort["cost_basis"], source.tier)
                if run is None:
                    incomplete.add(board.source_id)
                    continue
                identifier = run["subject_id"]
                previous = runs.get(identifier)
                if previous is None:
                    runs[identifier] = run
                elif (previous["score"], previous["cost"]) == (run["score"], run["cost"]):
                    previous["evidence"] = merge_evidence([
                        Evidence.model_validate(ev) for ev in previous["evidence"] + run["evidence"]
                    ])
                else:
                    incomplete.add(board.source_id)
            if runs:
                mapped.add(board.source_id)
    ordered = sorted(cohorts.values(), key=lambda item: (item[0]["label"], item[0]["id"]))
    return {
        "cohorts": [
            {**cohort, "runs": _named_runs(list(runs.values()))}
            for cohort, runs in ordered if runs
        ],
        "composites": [],
        "coverage": {
            "status": "complete" if mapped and not incomplete else "incomplete",
            "mapped_source_ids": sorted(mapped),
            "unmapped_source_ids": sorted(incomplete),
        },
    }, bool(incomplete)
