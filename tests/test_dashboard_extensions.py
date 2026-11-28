from datetime import UTC, datetime

from frontier_pulse.collectors.extensions.models import (
    ExtensionItem,
    ExtensionMetrics,
    ExtensionSourceResult,
)
from frontier_pulse.config import load_config
from frontier_pulse.pipeline.dashboard_extensions import build_extensions

AT = datetime(2026, 11, 28, tzinfo=UTC)


def test_extensions_sort_measured_popularity_ahead_of_plain_catalog_entries():
    entries = {
        "official_mcp_registry": ["0si.ai", "12306 Ticket Search Server"],
        "skills_sh_leaderboard": [
            ("Daily driver", {"total_installs": 900_000, "rank": 1}),
            ("Small skill", {"total_installs": 40, "rank": 600}),
        ],
        "skills_sh_trending": [("Breakout skill", {"recent_installs": 15_000, "rank": 2})],
        "mcp_toplist": [
            ("Popular MCP", {"stars": 1000}),
            ("Rank only", {"rank": 5}),
            ("Published zero", {"stars": 0}),
        ],
    }
    sources = []
    for source_id, rows in entries.items():
        url = f"https://example.org/{source_id}"
        observations = []
        for i, row in enumerate(rows):
            name, metrics = (row, {}) if isinstance(row, str) else row
            observations.append(ExtensionItem(
                domain="ai", source_id=source_id, source_url=f"{url}/{i}", observed_at=AT,
                extension_type="skill" if source_id.startswith("skills_sh") else "mcp",
                canonical_id=f"{source_id}:{i}", name=name, publisher="example",
                metrics=ExtensionMetrics(**metrics),
            ))
        sources.append(ExtensionSourceResult(
            source_id=source_id, source_url=url, observed_at=AT, status="ok", items=observations,
        ))

    payload = build_extensions(load_config(), sources, {})
    rows = payload["extensions"]
    assert [row["name"] for row in rows[:6]] == [
        "Daily driver", "Breakout skill", "Popular MCP", "Small skill", "Rank only",
        "Published zero",
    ]
    assert all(row["has_verified_metric"] for row in rows[:6])
    assert all(not row["has_verified_metric"] for row in rows[6:])
    assert [row["popularity_score"] for row in rows[:6]] == sorted(
        (row["popularity_score"] for row in rows[:6]), reverse=True,
    )
    assert rows[1]["popularity_metric"] == {
        "kind": "trending", "value": 15_000, "source_id": "skills_sh_trending",
    }
    assert rows[4]["popularity_metric"]["kind"] == "rank"
