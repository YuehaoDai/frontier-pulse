"""The MCP catalog, input schemas, and read-only query handlers."""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..public_data import public_url
from .arsenal import STATUSES, read_arsenal
from .benchmarks import LAYERS, compare
from .snapshots import (
    DOMAIN_PATTERN,
    ID_PATTERN,
    SECURITY_STATUSES,
    SOURCE_STATUSES,
    Snapshots,
    records,
    utc_time,
)

_BROWSER_COMPARISON = (
    {
        "name": "Ego Lite",
        "entry": "独立 Chromium 浏览器",
        "observation": "TaskSpace、操作轨迹与人机接管",
        "use": "需要观察并接管的页面操作",
        "source_url": "https://lite.ego.app/",
    },
    {
        "name": "Playwright MCP",
        "entry": "已连接的 MCP 客户端",
        "observation": "可访问树、快照和浏览器操作",
        "use": "用现有 MCP 客户端验证网页流程",
        "source_url": "https://github.com/microsoft/playwright-mcp",
    },
    {
        "name": "Paseo 内置浏览器",
        "entry": "Paseo 工作区",
        "observation": "共享标签、快照和日志",
        "use": "本地服务及工作区代码的界面验收",
        "source_url": "https://paseo.sh/docs/browser-tools",
    },
)


def _snapshot_metadata(data: dict, ref: dict, manifest: dict) -> dict:
    stale_after = ref["stale_after"]
    expired = stale_after is not None and datetime.now(UTC) >= utc_time(stale_after)
    published_status = ref["status"]
    status = "stale" if expired and published_status in {"fresh", "partial"} else published_status
    return {
        **{
            key: data[key]
            for key in (
                "schema_version",
                "domain",
                "snapshot_id",
                "snapshot_date",
                "generated_at",
            )
        },
        "manifest_generated_at": manifest["generated_at"],
        "publication": manifest.get("publication"),
        "status": status,
        "published_status": published_status,
        "expired": expired,
        "stale_after": stale_after,
        "issue": ref.get("issue"),
    }


def _matches(query: str | None, *values: str | None) -> bool:
    return query is None or query.casefold() in " ".join(value or "" for value in values).casefold()


def _overview(data: dict, entry: dict, limit: int) -> dict:
    source_counts = Counter(row["status"] for row in entry["source_health"])
    return {
        "digest_id": data["digest_id"],
        "source_health": {status: source_counts[status] for status in SOURCE_STATUSES},
        "items": sorted(data["items"], key=lambda item: item["rank"])[:limit],
        "alerts": data["alerts"],
    }


def _install_reason(status: str, install: dict | None) -> str:
    if status == "blocked":
        return "Blocked by security review. See the security summary and evidence."
    if status == "unreviewed":
        return "Not audited. No install command is available."
    if install is None:
        return "No verified, version-matched installation record is available."
    if status == "needs_review":
        return "The distribution is verified. The extension still needs a security review."
    return "A verified, version-matched installation record is available."


def _extension_view(row: dict) -> dict:
    review, install = row["security"], row["install"]
    primary = dict.fromkeys(
        url
        for source in (row, review)
        for item in records(source, "evidence")
        if item["kind"] == "primary" and (url := public_url(item["source_url"]))
    )
    return {
        **{
            key: row[key]
            for key in (
                "id",
                "name",
                "type",
                "category_ids",
                "publisher",
                "version",
                "summary",
                "upstream_url",
                "security",
                "evidence",
            )
        },
        "primary_evidence_urls": list(primary),
        "install_command": install["command"] if install else None,
        "install_reason": _install_reason(review["status"], install),
    }


def _extensions(
    data: dict,
    *,
    limit: int,
    ranking: str | None = None,
    type: str | None = None,
    category: str | None = None,
    security_status: str | None = None,
    query: str | None = None,
) -> dict:
    matches = {
        row["id"]: row
        for row in data["extensions"]
        if (type is None or row["type"] == type)
        and (category is None or category in row["category_ids"])
        and (security_status is None or row["security"]["status"] == security_status)
        and _matches(query, row["id"], row["name"], row["summary"], row["publisher"])
    }
    selected, groups = {}, []
    if ranking is None:
        selected = dict(list(matches.items())[:limit])
    else:
        expected = "established" if ranking == "top" else ranking
        for group in data["ranking_groups"]:
            if group["kind"] != expected:
                continue
            ranked = [row for row in records(group, "entries") if row["extension_id"] in matches]
            if not ranked:
                continue
            entries = sorted(ranked, key=lambda row: row["rank"])[:limit]
            groups.append({**group, "entries": entries, "matched_entries": len(ranked)})
            for row in entries:
                identifier = row["extension_id"]
                selected[identifier] = matches[identifier]
    return {
        "extensions": [_extension_view(row) for row in selected.values()],
        "ranking_groups": groups,
        "ranking": ranking,
    }


def _recent_primary(event: dict):
    times = [
        utc_time(item["published_at"] or item["observed_at"])
        for item in records(event, "evidence")
        if item["kind"] == "primary"
    ]
    return max(times, default=None)


def _ecosystem(
    data: dict,
    *,
    limit: int,
    category: str | None = None,
    query: str | None = None,
) -> dict:
    lookup = {row["id"]: row for row in data["tools"]}
    events = [
        (time, event) for event in data["events"] if (time := _recent_primary(event)) is not None
    ]
    event_hits = {
        event["tool_id"]
        for _, event in events
        if _matches(query, event["title"], event["summary"], event["version"])
    }
    selected = [
        row
        for row in data["tools"]
        if (category is None or row["category_id"] == category)
        and (row["id"] in event_hits or _matches(query, row["id"], row["name"], row["summary"]))
    ][:limit]
    ids = {row["id"] for row in selected}
    tools = [
        {
            **row,
            "relations": [
                {**relation, "target_name": lookup[relation["target_tool_id"]]["name"]}
                for relation in records(row, "relations")
            ],
        }
        for row in selected
    ]
    recent = [
        event
        for _, event in sorted(events, key=lambda item: item[0], reverse=True)
        if event["tool_id"] in ids
    ][:limit]
    return {
        "tools": tools,
        "events": recent,
        "browser_comparison": list(_BROWSER_COMPARISON)
        if data["domain"] == "ai" and category in {None, "agent_interaction_surfaces"}
        else [],
    }


def _arsenal(
    path: Path,
    *,
    domain: str | None,
    limit: int,
    status: str | None = None,
    query: str | None = None,
) -> dict:
    result = read_arsenal(path)
    matches = [
        row
        for row in result["cards"]
        if (domain is None or row["domain"] == domain)
        and (status is None or row["status"] == status)
        and _matches(
            query,
            row["tool_id"],
            row["title"],
            row.get("category_id"),
            row.get("verdict"),
            row.get("version"),
            row.get("notes"),
            row["body"],
        )
    ]
    return {**result, "cards": matches[:limit], "count": len(matches)}


def _text(description: str, **constraints) -> dict:
    return {
        "type": "string",
        "description": description,
        "minLength": 1,
        "maxLength": 200,
        **constraints,
    }


def _enum(description: str, values: tuple[str, ...]) -> dict:
    return _text(description, enum=list(values))


_DOMAIN = _text(
    "Domain ID. Defaults to the manifest's default domain.", pattern=f"^{DOMAIN_PATTERN}$"
)
_CATEGORY = _text("Taxonomy category ID.", pattern=f"^{ID_PATTERN}$")
_QUERY = _text("Case-insensitive keyword for the records in this tool.")
_LIMIT = {"type": "integer", "minimum": 1, "maximum": 50, "default": 10}


@dataclass(frozen=True)
class Tool:
    description: str
    properties: dict
    module: str | None
    query: Callable[..., dict]

    def definition(self, name: str) -> dict:
        return {
            "name": name,
            "description": self.description,
            "inputSchema": {
                "type": "object",
                "properties": self.properties,
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        }


TOOLS = {
    "get_pulse_overview": Tool(
        "Read the local digest, key changes, source health, and snapshot times.",
        {"domain": _DOMAIN, "limit": {**_LIMIT, "description": "Maximum curated digest entries."}},
        "digest",
        _overview,
    ),
    "compare_benchmarks": Tool(
        "Compare ranks, cost and capability within each cohort and read published composites.",
        {
            "domain": _DOMAIN,
            "layer": _enum("Benchmark comparison layer.", LAYERS),
            "benchmark": _text("Benchmark or cohort ID or a case-insensitive name fragment."),
            "cohort_id": _text("An exact, comparable cohort ID.", pattern=f"^{ID_PATTERN}$"),
            "query": _text("Keyword in an entity name, ID, or version."),
            "entities": {
                "type": "array",
                "description": "Match any of these entity names, IDs, or keywords.",
                "items": _text("Entity keyword."),
                "minItems": 1,
                "maxItems": 20,
                "uniqueItems": True,
            },
            "limit": {**_LIMIT, "description": "Maximum rows per cohort or composite."},
        },
        "benchmarks",
        compare,
    ),
    "search_extensions": Tool(
        "Find extensions with evidence, security status, permissions and scoped rankings.",
        {
            "domain": _DOMAIN,
            "ranking": _enum("Seven-day rising or cumulative top ranking.", ("rising", "top")),
            "type": _enum("Extension distribution type.", ("skill", "mcp", "plugin", "cli")),
            "category": _text(
                "Extension category ID, including uncategorized.", pattern=f"^{ID_PATTERN}$"
            ),
            "security_status": _enum("Extension security review status.", SECURITY_STATUSES),
            "query": _QUERY,
            "limit": {**_LIMIT, "description": "Maximum extensions per ranking group or search."},
        },
        "extensions",
        _extensions,
    ),
    "query_ecosystem": Tool(
        "Read ecosystem tools, documented relationships, browser comparison, and recent events.",
        {
            "domain": _DOMAIN,
            "category": _CATEGORY,
            "query": _QUERY,
            "limit": {**_LIMIT, "description": "Maximum tools and maximum events."},
        },
        "ecosystem",
        _ecosystem,
    ),
    "query_arsenal": Tool(
        "Search locally configured personal arsenal cards, including YAML and Markdown notes.",
        {
            "domain": _text(
                "Optional card domain ID. Defaults to all.", pattern=f"^{DOMAIN_PATTERN}$"
            ),
            "status": _enum("Personal trial status.", STATUSES),
            "query": _QUERY,
            "limit": {**_LIMIT, "description": "Maximum cards returned."},
        },
        None,
        _arsenal,
    ),
}


def arguments_for(tool: Tool, arguments: object) -> dict:
    if not isinstance(arguments, dict) or arguments.keys() - tool.properties.keys():
        raise ValueError("Unknown or invalid tool arguments.")
    return {key: _validate(value, tool.properties[key]) for key, value in arguments.items()} | {
        key: schema["default"]
        for key, schema in tool.properties.items()
        if key not in arguments and "default" in schema
    }


def _validate(value: object, schema: dict):
    match schema["type"]:
        case "integer":
            if type(value) is int and schema["minimum"] <= value <= schema["maximum"]:
                return value
        case "string":
            if isinstance(value, str) and 1 <= len(value) <= schema["maxLength"]:
                value = value.strip()
                if (
                    value
                    and ("enum" not in schema or value in schema["enum"])
                    and ("pattern" not in schema or re.fullmatch(schema["pattern"], value))
                ):
                    return value
        case "array":
            if isinstance(value, list) and schema["minItems"] <= len(value) <= schema["maxItems"]:
                items = [_validate(item, schema["items"]) for item in value]
                if len(set(items)) == len(items):
                    return items
    raise ValueError("A tool argument does not satisfy its input schema.")


def run_tool(tool: Tool, snapshots: Snapshots, arsenal: Path, arguments: dict) -> dict:
    domain = arguments.pop("domain", None)
    if tool.module is None:
        return tool.query(arsenal, domain=domain, **arguments)
    manifest = snapshots.manifest()
    entry = snapshots.domain(manifest, domain)
    data = snapshots.module(entry, tool.module)
    ref = snapshots.reference(entry, tool.module)
    if tool.module == "digest":
        arguments["entry"] = entry
    return _snapshot_metadata(data, ref, manifest) | tool.query(data, **arguments)
