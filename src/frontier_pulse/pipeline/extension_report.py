"""Versioned JSON and Markdown views of an extension snapshot."""

import json
import re
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote

from ..config.models import UNCATEGORIZED
from ..storage.extensions_store import ExtensionRun, ExtensionStore
from .extension_analytics import ExtensionAnalysis, RankedExtension, analyze_extensions

SCHEMA_VERSION = 1
_UNCATEGORIZED_SAMPLE_LIMIT = 5
_METRIC_LABELS = {
    "total_installs": "累计安装",
    "weekly_installs": "周安装",
    "recent_installs": "24 小时安装",
    "activations": "上游使用量",
    "stars": "GitHub Stars",
    "composite_score": "综合分",
    "rank": "源排名",
}
_SECURITY_LABELS = {
    "green": "🟢 green",
    "yellow": "🟡 yellow",
    "red": "🔴 red",
    "unreviewed": "⚪ unreviewed",
}
_RISING_LABELS = {
    "snapshot_delta": "7–8 天快照增量",
    "upstream_weekly": "上游周安装",
    "upstream_recent": "上游 24 小时热度",
    "new": "新晋观测",
    "cumulative": "累计",
}


def _md(text: str) -> str:
    return re.sub(r"([\\|`*_\[\]~])", r"\\\1", escape(" ".join(text.split()), quote=False))


def _link(label: str, url: str) -> str:
    escaped_url = quote(url, safe=":/%?=&+#@-._~")
    return f"[{_md(label)}](<{escaped_url}>)"


def _section(title: str, columns: str, rows: list[str]) -> list[str]:
    lines = [f"## {title}", ""]
    if not rows:
        return [*lines, "暂无条目。", ""]
    return [
        *lines,
        f"| {columns} |",
        "| " + " | ".join("---" for _ in columns.split(" | ")) + " |",
        *rows,
        "",
    ]


def _markdown(run: ExtensionRun, analysis: ExtensionAnalysis) -> str:
    items = {item.canonical_id: item for item in analysis.items}
    lines = [
        "# 扩展追踪",
        "",
        f"领域 `{run.domain}` · 观测时间 `{run.observed_at.isoformat()}` · 去重条目 {len(items):,}",
        "",
    ]
    source_rows = []
    for source in run.results:
        details = ([source.error] if source.error else []) + list(source.warnings)
        if source.has_more:
            details.append("覆盖上游目录的部分条目")
        total = f" / {source.upstream_total:,}" if source.upstream_total is not None else ""
        http = str(source.http_status) if source.http_status is not None else "—"
        detail = _md(" · ".join(details)) or "—"
        source_rows.append(
            f"| {_link(source.source_id, source.source_url)} | {source.status} | "
            f"{len(source.items):,}{total} | {source.pages_fetched} | {http} | {detail} |"
        )
    lines.extend(
        _section(
            "信源健康",
            "信源 | 状态 | 条目/上游总量 | 页数 | HTTP | 详情",
            source_rows,
        )
    )

    def ranked_rows(ranks: tuple[RankedExtension, ...]) -> list[str]:
        rows = []
        for rank, record in enumerate(ranks, start=1):
            item = items[record.canonical_id]
            value = f"{record.value:,}" if record.value is not None else "—"
            metric = f"{_METRIC_LABELS[record.metric]} {value}" if record.metric else value
            growth = f"{record.growth_rate:+.1%}" if record.growth_rate is not None else "—"
            evidence = next(row for row in item.observations if row.source_id == record.source_id)
            rows.append(
                f"| {rank} | {_link(item.name, item.source_url)} | {item.extension_type} | "
                f"{_RISING_LABELS[record.basis]} | {metric} | {growth} | "
                f"{_link(record.source_id, evidence.source_url)} |"
            )
        return rows

    rank_columns = "名次 | 扩展 | 形态 | 依据 | 指标 | 增速 | 指标来源"
    lines.extend(
        _section(
            "存量霸榜（Top All-Time）",
            rank_columns,
            ranked_rows(analysis.top_all_time),
        )
    )
    lines.extend(
        _section(
            "本周黑马（Rising Stars）",
            rank_columns,
            ranked_rows(analysis.rising_stars),
        )
    )
    lines.extend(
        [
            "各信源按指标分别排序后交替展示。新晋观测是相对于七日基线的目录新增。",
            "",
            "绿灯对应带发布者认证的上游扫描结果。黄灯表示仍需核查，红灯表示上游报告严重风险"
            "或目录已撤回，灰灯表示现有信号不足。置信度 0 表示词表没有命中。",
            "",
        ]
    )
    directory = sorted(analysis.items, key=lambda row: (-row.category_confidence, row.name.lower()))
    for category in run.categories:
        rows = []
        for item in directory:
            if item.category != category.id or item.category_confidence == 0:
                continue
            metrics = (
                " · ".join(
                    f"{_METRIC_LABELS[key]} {value:,}"
                    for key, value in item.metrics.model_dump(exclude_none=True).items()
                )
                or "—"
            )
            sources = " · ".join(_link(row.source_id, row.source_url) for row in item.observations)
            references = " · ".join(
                _link(signal.provider, signal.url) for signal in item.security.audit_signals
            )
            links = [
                _link("源码", item.repo_url) if item.repo_url else "",
                references,
                sources,
            ]
            security = _SECURITY_LABELS[item.security.status]
            if item.security.risk_notes:
                security += " · " + _md(item.security.risk_notes[0])
            command = f"`{item.install_command}`" if item.install_command else "—"
            rows.append(
                f"| {_md(item.name)} | {_md(item.publisher)} | {item.extension_type} | "
                f"{item.category_confidence:.0%} | {security} | "
                f"{metrics} | {' · '.join(link for link in links if link)} | {command} |"
            )
        lines.extend(
            _section(
                _md(category.name_zh),
                "扩展 | 发布者 | 形态 | 分类置信度 | 安全 | 指标 | 来源与审计 | 安装",
                rows,
            )
        )
    uncategorized = [item for item in directory if item.category == UNCATEGORIZED]
    lines.extend([f"## 未归类（{UNCATEGORIZED}）", "", f"共 {len(uncategorized):,} 条。", ""])
    if uncategorized:
        lines.extend(
            f"- {_link(item.name, item.source_url)}"
            f"（{_md(item.publisher)} · {item.extension_type}）"
            for item in uncategorized[:_UNCATEGORIZED_SAMPLE_LIMIT]
        )
        lines.append("")
    return "\n".join(lines)


def _write(path: Path, contents: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(contents)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_extension_report(
    store: ExtensionStore,
    run: ExtensionRun,
    markdown_path: Path,
    json_path: Path,
) -> ExtensionAnalysis:
    baselines = store.baselines(
        run.domain,
        run.observed_at,
        tuple(result.source_id for result in run.results),
    )
    current = tuple(
        item for result in run.results if result.status == "ok" for item in result.items
    )
    analysis = analyze_extensions(current, baselines)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run.run_id,
        "domain": run.domain,
        "observed_at": run.observed_at.isoformat(),
        "source_runs": [
            {
                **source.model_dump(mode="json", exclude={"items"}),
                "item_count": len(source.items),
            }
            for source in run.results
        ],
        "categories": [category.model_dump(mode="json") for category in run.categories],
        "uncategorized": {
            "id": UNCATEGORIZED,
            "name_zh": "未归类",
            "name_en": "Uncategorized",
            "item_count": sum(item.category == UNCATEGORIZED for item in analysis.items),
        },
        "items": [item.model_dump(mode="json") for item in analysis.items],
        "top_all_time": [rank.model_dump(mode="json") for rank in analysis.top_all_time],
        "rising_stars": [rank.model_dump(mode="json") for rank in analysis.rising_stars],
    }
    _write(json_path, json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    _write(markdown_path, _markdown(run, analysis))
    return analysis
