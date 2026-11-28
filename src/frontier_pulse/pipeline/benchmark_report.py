"""Publish a versioned JSON snapshot and its Markdown brief."""

import json
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import asdict
from datetime import date, datetime
from html import escape
from pathlib import Path

from ..collectors.benchmarks import SourceFetchResult
from ..storage.sqlite_store import BenchmarkRun
from .benchmark_analytics import ParetoFrontier, composite_index, detect_events, pareto_frontiers

SCHEMA_VERSION = 1
DISPLAY_LIMIT = 10
_LAYER_TITLES = {
    "model": "Layer 1 纯模型榜",
    "coding_agent": "Layer 2 Coding Agent（Model × Harness）",
    "harness": "Layer 3 纯 Harness 隔离榜",
}


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _attempt_summary(result: SourceFetchResult) -> dict:
    return {
        **result.model_dump(mode="json", exclude={"entries"}),
        "entry_count": len(result.entries),
    }


def _frontier_json(frontier: ParetoFrontier) -> dict:
    return {
        "domain": frontier.domain,
        "layer": frontier.layer,
        "source_id": frontier.source_id,
        "board_version": frontier.board_version,
        "score_unit": frontier.score_unit,
        "cost_basis": frontier.cost_basis,
        "points": [
            {
                "entry": point.entry.model_dump(mode="json"),
                "flagship": point.flagship,
                "sweet_spot": point.sweet_spot,
                "lowest_cost": point.lowest_cost,
            }
            for point in frontier.points
        ],
    }


def build_snapshot(run: BenchmarkRun) -> dict:
    current = [source.attempt for source in run.sources if source.attempt.status == "ok"]
    events = [
        {
            **asdict(event),
            "observed_at": _iso(event.observed_at),
            "previous_observed_at": _iso(event.previous_observed_at),
        }
        for source in run.sources
        for event in detect_events(source.attempt, source.previous_successful)
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": run.run_id,
        "domain": run.domain,
        "observed_at": _iso(run.observed_at),
        "summary": {
            "sources": len(run.sources),
            "ok": len(current),
            "failed": len(run.sources) - len(current),
            "entries": sum(len(board.entries) for board in current),
        },
        "sources": [
            {
                "attempt": _attempt_summary(source.attempt),
                "latest_successful": (
                    source.latest_successful.model_dump(mode="json")
                    if source.latest_successful
                    else None
                ),
                "previous_successful": (
                    _attempt_summary(source.previous_successful)
                    if source.previous_successful
                    else None
                ),
                "is_stale": source.attempt.status == "failed"
                and source.latest_successful is not None,
            }
            for source in run.sources
        ],
        "analytics": {
            "composite": [asdict(score) for score in composite_index(current)],
            "pareto_frontiers": [
                _frontier_json(frontier) for frontier in pareto_frontiers(current)
            ],
            "events": events,
        },
    }


def _cell(value: object) -> str:
    if value is None or value == "":
        return "—"
    escaped = escape(" ".join(str(value).split()), quote=False).replace("\\", "\\\\")
    for special in ("|", "[", "]", "*", "_", chr(96)):
        escaped = escaped.replace(special, "\\" + special)
    return escaped


def _link(label: str, url: str) -> str:
    return f"[{_cell(label)}](<{url.replace('<', '%3C').replace('>', '%3E')}>)"


def _table(headers: Sequence[str], rows: Iterable[Sequence[str]]) -> list[str]:
    return [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
        *("| " + " | ".join(row) + " |" for row in rows),
        "",
    ]


def _number(value: float | int | None, suffix: str = "") -> str:
    if value is None:
        return "—"
    if 0 < abs(value) < 0.001:
        return f"{value:.3g}{suffix}"
    return f"{value:,.3f}".rstrip("0").rstrip(".") + suffix


def _score(value: float | None, unit: str) -> str:
    return _number(value, "%" if unit == "percent" else "")


def _name(entry: dict) -> str:
    names = [name for name in (entry.get("model_name"), entry.get("harness_name")) if name]
    label = " × ".join(names) if names else entry["entity_key"]
    if effort := entry.get("effort"):
        label += f" ({effort})"
    if variant := entry.get("variant") or entry.get("raw_metadata", {}).get("variant"):
        label += f" [{variant}]"
    return _cell(label)


def _health(sources: Sequence[dict]) -> list[str]:
    rows = []
    for source in sources:
        attempt = source["attempt"]
        latest = source["latest_successful"]
        effective = f"{latest['board_version']} / {latest['observed_at']}" if latest else None
        status = attempt["status"]
        if code := attempt["http_status"]:
            status += f" (HTTP {code})"
        rows.append(
            (
                _link(attempt["source_id"], attempt["source_url"]),
                _cell(attempt["observed_at"]),
                _cell(attempt["board_version"]),
                str(attempt["entry_count"]),
                status,
                _cell(effective),
                _cell(attempt["error"]),
            )
        )
    return _table(
        ("信源", "本次采集 UTC", "基准版本", "条数", "状态", "最近有效版本 / UTC", "错误"), rows
    )


def _events(items: Sequence[dict]) -> list[str]:
    if not items:
        return ["本批次无同版本的可报告异动。", ""]
    return _table(
        ("事件", "信源", "版本", "实体", "排名", "得分", "成本 USD"),
        (
            (
                _cell(event["kind"]),
                _cell(event["source_id"]),
                _cell(event["board_version"]),
                _name(event),
                f"{_cell(event['previous_rank'])} → {event['rank']}",
                f"{_score(event['previous_score'], event['score_unit'])}"
                f" → {_score(event['score'], event['score_unit'])}",
                f"{_number(event['previous_cost_usd'])} → {_number(event['cost_usd'])}",
            )
            for event in items
        ),
    )


def _board(source: dict, layer: str) -> list[str]:
    effective = source["latest_successful"]
    if effective is None:
        return []
    entries = effective["entries"]
    title = f"### {_cell(effective['source_id'])} · {_cell(effective['board_version'])}"
    provenance = _link(
        "采集数据", entries[0]["raw_metadata"].get("data_url") or effective["source_url"]
    )
    score_source = entries[0]["raw_metadata"].get("score_source_url")
    if score_source:
        provenance += " · " + _link("原始指数", score_source)
    basis = ", ".join(
        sorted(
            {
                entry["raw_metadata"]["cost_basis"]
                for entry in entries
                if entry["cost_usd"] is not None and entry["raw_metadata"].get("cost_basis")
            }
        )
    )
    description = (
        f"展示 {min(DISPLAY_LIMIT, len(entries))}/{len(entries)} 条 · {effective['observed_at']}"
    )
    if source["is_stale"]:
        description += " · 本次抓取失败，沿用最近有效快照"
    if basis:
        description += f" · {_cell(basis)}"
    label = "Cost/pass (USD)" if layer == "harness" else "成本 (USD)"
    rows = (
        (
            str(entry["rank"]),
            _name(entry),
            _score(entry["score"], entry["score_unit"]),
            _number(entry["cost_usd"]),
            _number(entry["pass_rate"], "%"),
            _number(entry["cache_hit_rate"], "%"),
            _number(entry["duration_seconds"]),
        )
        for entry in entries[:DISPLAY_LIMIT]
    )
    return [
        title,
        "",
        f"{description} · {provenance}",
        "",
        *_table(("排名", "实体", "得分", label, "Pass rate", "Cache hit rate", "耗时 (s)"), rows),
    ]


def _composite(items: Sequence[dict]) -> list[str]:
    if not items:
        return ["暂无同时出现在至少两个本层榜单的实体。", ""]
    return _table(
        ("实体", "百分位中位数", "上榜数", "各榜百分位"),
        (
            (
                _name(row),
                _number(row["percentile_median"]),
                str(row["board_count"]),
                " · ".join(
                    f"{_cell(source_id)} {_number(percentile)}"
                    for source_id, percentile in row["percentiles"].items()
                ),
            )
            for row in items[:DISPLAY_LIMIT]
        ),
    )


def _frontiers(items: Sequence[dict]) -> list[str]:
    if not items:
        return ["暂无同时具备得分及正成本的条目。", ""]
    return _table(
        ("信源", "版本", "实体", "得分", "成本 USD / 口径", "标记"),
        (
            (
                _cell(frontier["source_id"]),
                _cell(frontier["board_version"]),
                _name(point["entry"]),
                _score(point["entry"]["score"], frontier["score_unit"]),
                f"{_number(point['entry']['cost_usd'])} / {_cell(frontier['cost_basis'])}",
                " · ".join(
                    label
                    for label, present in (
                        ("最强旗舰", point["flagship"]),
                        ("性价比甜点", point["sweet_spot"]),
                        ("最低成本", point.get("lowest_cost")),
                    )
                    if present
                )
                or "—",
            )
            for frontier in items
            for point in frontier["points"]
        ),
    )


def render_markdown(snapshot: dict) -> str:
    summary, sources, analytics = snapshot["summary"], snapshot["sources"], snapshot["analytics"]
    lines = [
        "# Frontier Pulse 榜单简报",
        "",
        f"领域 {_cell(snapshot['domain'])} · 运行时间 {snapshot['observed_at']} · "
        f"批次 {snapshot['run_id'][:12]}",
        "",
        f"本批 {summary['sources']} 源，成功 {summary['ok']} 源，失败 {summary['failed']} 源，"
        f"采集 {summary['entries']} 条。JSON 快照包含完整榜单。",
        "",
        "## 信源健康",
        "",
        *_health(sources),
        "## 排名、得分与成本异动",
        "",
        *_events(analytics["events"]),
    ]
    for layer, title in _LAYER_TITLES.items():
        lines.extend((f"## {title}", ""))
        boards = [
            _board(source, layer) for source in sources if source["attempt"]["layer"] == layer
        ]
        for block in boards:
            lines.extend(block)
        if not any(boards):
            lines.extend(("暂无有效榜单。", ""))
        lines.extend(
            (
                "### 跨榜百分位合成",
                "",
                *_composite([row for row in analytics["composite"] if row["layer"] == layer]),
            )
        )
        lines.extend(
            (
                "### 能力与成本帕累托前沿",
                "",
                *_frontiers(
                    [row for row in analytics["pareto_frontiers"] if row["layer"] == layer]
                ),
            )
        )
    return "\n".join(lines)


def _replace_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(value)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def collection_paths(out_dir: Path, utc_date: date) -> tuple[Path, Path, Path]:
    root = out_dir / "benchmarks"
    return root / "latest.md", root / "latest.json", root / f"{utc_date.isoformat()}.json"


def _allows_publication(path: Path, run: BenchmarkRun) -> bool:
    try:
        current = json.loads(path.read_text(encoding="utf-8"))
        published = datetime.fromisoformat(current["observed_at"]), current["run_id"]
        return published <= (run.observed_at, run.run_id)
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        return True


def export_collection(run: BenchmarkRun, out_dir: Path) -> bool:
    """Publish this UTC date and advance the latest pair if the batch is current."""
    md, latest, dated = collection_paths(out_dir, run.observed_at.date())
    snapshot = build_snapshot(run)
    serialized = json.dumps(snapshot, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    if _allows_publication(dated, run):
        _replace_text(dated, serialized)
    if _allows_publication(latest, run):
        _replace_text(md, render_markdown(snapshot))
        _replace_text(latest, serialized)
        return True
    return False


def export_report(run: BenchmarkRun, md_path: Path, json_path: Path) -> None:
    snapshot = build_snapshot(run)
    _replace_text(md_path, render_markdown(snapshot))
    _replace_text(
        json_path, json.dumps(snapshot, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    )
