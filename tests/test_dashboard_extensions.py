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


def test_rising_rankings_accept_six_to_eight_day_baseline_jitter(tmp_path):
    from datetime import timedelta

    from frontier_pulse.publication.schema import ExtensionsFile
    from frontier_pulse.publication.validate import _extensions, model
    from frontier_pulse.storage.extensions_store import ExtensionStore

    config = load_config()
    store = ExtensionStore(tmp_path / "ext.sqlite3")
    url = "https://www.skills.sh/"

    def save_at(stamp: datetime, installs: int):
        item = ExtensionItem(
            domain="ai",
            source_id="skills_sh_leaderboard",
            source_url=f"{url}org/skill",
            observed_at=stamp,
            extension_type="skill",
            canonical_id="skill:github.com/org/skill",
            name="Org Skill",
            publisher="org",
            metrics=ExtensionMetrics(total_installs=installs, rank=1),
        )
        store.save(
            "ai",
            config.taxonomy.extension_categories,
            [
                ExtensionSourceResult(
                    source_id="skills_sh_leaderboard",
                    source_url=url,
                    observed_at=stamp,
                    status="ok",
                    items=(item,),
                )
            ],
        )

    day_minus_7 = AT - timedelta(days=7, hours=3)
    day_minus_6 = AT - timedelta(days=6, hours=2)
    save_at(day_minus_7, 100)
    save_at(day_minus_6, 140)
    save_at(AT, 250)

    baseline = store.week_baseline("ai", "skills_sh_leaderboard", AT)
    assert baseline is not None
    assert baseline.observed_at == day_minus_7

    current = store.source_history("ai", "skills_sh_leaderboard", AT)
    assert current is not None
    built = build_extensions(config, [current], {"skills_sh_leaderboard": baseline.items})
    rising = [group for group in built["ranking_groups"] if group["kind"] == "rising"]
    assert len(rising) == 1
    assert rising[0]["entries"][0]["value"] == 150
    validated = model(
        ExtensionsFile,
        {
            "schema_version": 1,
            "domain": "ai",
            "snapshot_id": "pulse-test",
            "snapshot_date": "2026-11-28",
            "generated_at": "2026-11-28T00:00:00Z",
            **built,
        },
    )
    _extensions(validated, {"skills_sh_leaderboard"})
