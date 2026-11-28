from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from frontier_pulse.collectors.extensions.models import (
    ExtensionItem,
    ExtensionMetrics,
    ExtensionSourceResult,
)
from frontier_pulse.config import load_config
from frontier_pulse.config.models import TaxonomyConfig

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"
NOW = datetime(2026, 11, 28, 12, tzinfo=UTC)


def item(name: str, **overrides) -> ExtensionItem:
    return ExtensionItem(
        **{
            "domain": "ai",
            "source_id": "skills_sh_leaderboard",
            "source_url": "https://www.skills.sh/sample-org/sample-skills/debugging",
            "observed_at": NOW,
            "extension_type": "skill",
            "canonical_id": f"skill:sample/{name.lower().replace(' ', '-')}",
            "name": name,
            "publisher": "sample-org",
            **overrides,
        }
    )


@pytest.mark.parametrize(
    ("name", "category"),
    [
        ("Code Review", "coding_engineering"),
        ("Figma CSS", "frontend_ui_ux"),
        ("Playwright Browser Automation", "browser_desktop_control"),
        ("Literature Review", "research_knowledge"),
        ("Video Editing", "content_multimedia"),
        ("GitHub Actions", "data_devops"),
        ("Multi-Agent Delegation", "agent_orchestration"),
        ("Security Audit", "meta_skills"),
    ],
)
def test_classification_uses_checked_in_taxonomy(name: str, category: str) -> None:
    from frontier_pulse.pipeline.extension_classifier import ExtensionClassifier

    classifier = ExtensionClassifier(load_config(CONFIG_DIR).taxonomy.extension_categories)
    classified = classifier.classify(item(name))
    assert classified.category == category
    assert classified.category_confidence > 0
    assert classified.category_reasons


def test_classifier_uses_custom_domain_and_weights_names_above_other_fields(config_dir) -> None:
    from frontier_pulse.pipeline.extension_classifier import ExtensionClassifier

    config = load_config(config_dir)
    classifier = ExtensionClassifier(config.taxonomy.extension_categories)
    classified = classifier.classify(
        item("Circuit Diagram", domain="quantum_computing", description="GPU simulation benchmarks")
    )
    assert classified.category == "visualization"
    assert any("diagram" in reason for reason in classified.category_reasons)
    unknown = classifier.classify(item("Obscure Name", domain="quantum_computing"))
    assert unknown.category == "uncategorized"
    assert unknown.category_confidence == 0


@pytest.mark.parametrize(
    ("name", "category"),
    [
        ("Pull Request Linter", "coding_engineering"),
        ("Tailwind shadcn component library", "frontend_ui_ux"),
        ("Chrome DevTools MCP", "browser_desktop_control"),
        ("arXiv paper lookup", "research_knowledge"),
        ("Podcast TTS producer", "content_multimedia"),
        ("Postgres Query Monitor", "data_devops"),
        ("Subagent Task Delegation", "agent_orchestration"),
        ("MCP Server Generator", "meta_skills"),
    ],
)
def test_classifies_common_extension_ecosystem_names(name: str, category: str) -> None:
    from frontier_pulse.pipeline.extension_classifier import ExtensionClassifier

    classifier = ExtensionClassifier(load_config(CONFIG_DIR).taxonomy.extension_categories)
    classified = classifier.classify(item(name))
    assert classified.category == category
    assert classified.category_confidence > 0


@pytest.mark.parametrize(
    ("name", "description"),
    [
        ("Local Weather", "MCP server for forecasts, written in Python. Provides a REST API."),
        ("Team Calendar", "Check the schedule and react to calendar events."),
        ("Real Estate Listings", "Search for homes and stores. Built on a partner SDK."),
        (
            "Accounting Ledger on Supabase or Postgres",
            "Manages invoices, VAT, and bank transactions.",
        ),
    ],
)
def test_generic_extension_metadata_keeps_unrelated_tools_uncategorized(
    name: str,
    description: str,
) -> None:
    from frontier_pulse.pipeline.extension_classifier import ExtensionClassifier

    classifier = ExtensionClassifier(load_config(CONFIG_DIR).taxonomy.extension_categories)
    classified = classifier.classify(item(name, description=description, publisher="postgres"))
    assert classified.category == "uncategorized"
    assert classified.category_confidence == 0.0
    assert classified.category_reasons


def test_reserved_uncategorized_id_cannot_be_a_configured_category() -> None:
    taxonomy = load_config(CONFIG_DIR).taxonomy.model_dump()
    taxonomy["extension_categories"][0]["id"] = "uncategorized"
    with pytest.raises(ValidationError, match="uncategorized"):
        TaxonomyConfig.model_validate(taxonomy)


def test_terminal_tool_is_classified_by_purpose_over_product_name() -> None:
    from frontier_pulse.pipeline.extension_classifier import ExtensionClassifier

    classifier = ExtensionClassifier(load_config(CONFIG_DIR).taxonomy.extension_categories)
    named_tool = item("Desktop Commander")
    with_purpose = named_tool.model_copy(
        update={
            "description": "Server for terminal commands, file operations, and process management",
        }
    )
    assert classifier.classify(with_purpose).category == "coding_engineering"
    assert classifier.classify(named_tool).category == "uncategorized"


def test_merges_metrics_without_summing_and_compares_same_source_over_seven_days() -> None:
    from frontier_pulse.pipeline.extension_analytics import analyze_extensions

    cutoff = NOW - timedelta(days=7)
    older = item("Debugging", observed_at=cutoff, metrics=ExtensionMetrics(total_installs=80))
    current = item(
        "Debugging",
        metrics=ExtensionMetrics(total_installs=120, weekly_installs=19),
    )
    trend = item(
        "Debugging",
        source_id="skills_sh_trending",
        metrics=ExtensionMetrics(recent_installs=11),
    )
    other = item(
        "Debugging",
        source_id="smithery_skills",
        metrics=ExtensionMetrics(activations=5000),
    )
    new = item("Find Skills", metrics=ExtensionMetrics(total_installs=5))
    result = analyze_extensions(
        (current, trend, other, new),
        {"skills_sh_leaderboard": (older,)},
    )
    assert len(result.items) == 2
    merged = next(entry for entry in result.items if entry.name == "Debugging")
    assert merged.metrics.total_installs == 120
    assert merged.metrics.recent_installs == 11
    assert merged.metric_sources["activations"] == "smithery_skills"
    assert len(merged.observations) == 3
    (change,) = merged.changes
    assert (change.metric, change.previous, change.delta, change.growth_rate) == (
        "total_installs",
        80,
        40,
        0.5,
    )
    assert change.baseline_at == cutoff
    assert merged.is_new is False
    assert next(entry for entry in result.items if entry.name == "Find Skills").is_new is True
    assert result.rising_stars[0].basis == "snapshot_delta"
    assert result.rising_stars[0].value == 40
    assert result.top_all_time[0].value == 120


def test_no_historical_growth_from_new_sources_and_never_divides_by_zero() -> None:
    from frontier_pulse.pipeline.extension_analytics import analyze_extensions

    cutoff = NOW - timedelta(days=7)
    previous = item(
        "Debugging",
        observed_at=cutoff,
        metrics=ExtensionMetrics(total_installs=0),
    )
    after = item("Debugging", metrics=ExtensionMetrics(total_installs=4))
    activation = item(
        "New Server",
        source_id="smithery_servers",
        metrics=ExtensionMetrics(activations=100),
    )
    analysis = analyze_extensions((after, activation), {"skills_sh_leaderboard": (previous,)})
    debugging, server = analysis.items
    assert debugging.changes[0].delta == 4
    assert debugging.changes[0].growth_rate is None
    assert server.is_new is None
    assert server.changes == ()


def test_activation_growth_only_uses_the_same_provider_and_keeps_counter_corrections() -> None:
    from frontier_pulse.pipeline.extension_analytics import analyze_extensions

    cutoff = NOW - timedelta(days=7)
    current = item(
        "Catalog Tool",
        source_id="smithery_servers",
        metrics=ExtensionMetrics(activations=17),
    )
    prior = item(
        "Catalog Tool",
        source_id="smithery_servers",
        observed_at=cutoff,
        metrics=ExtensionMetrics(activations=20),
    )
    other = item(
        "Catalog Tool",
        source_id="smithery_skills",
        observed_at=cutoff,
        metrics=ExtensionMetrics(activations=1),
    )
    analysis = analyze_extensions(
        (current,),
        {"smithery_servers": (prior,), "smithery_skills": (other,)},
    )
    (change,) = analysis.items[0].changes
    assert change.metric == "activations"
    assert change.delta == -3
    assert change.growth_rate == -0.15
    assert not analysis.rising_stars


def test_exact_mcp_id_and_confirmed_repo_alias_merge_but_monorepo_servers_stay_distinct() -> None:
    from frontier_pulse.pipeline.extension_analytics import analyze_extensions

    repo = "https://github.com/sample-org/monorepo"
    local = {"extension_type": "mcp", "repo_url": repo}
    older = item(
        "Indexing service",
        source_id="smithery_servers",
        canonical_id="mcp:smithery.ai/sample-org/search-mcp",
        **local,
    )
    official = item(
        "Search Service",
        source_id="official_mcp_registry",
        canonical_id="mcp:io.github.sample-org/search",
        **local,
    )
    community = item(
        "Search MCP",
        source_id="mcp_toplist",
        canonical_id="mcp:io.github.sample-org/search",
        **local,
    )
    mirrored = item(
        "Search MCP",
        source_id="mcp_toplist",
        canonical_id="mcp:glama/sample-org/search-mcp",
        **local,
    )
    data = item(
        "Data Service",
        source_id="official_mcp_registry",
        canonical_id="mcp:io.github.sample-org/data",
        **local,
    )
    analysis = analyze_extensions((older, official, data, community, mirrored), {})
    assert {
        entry.canonical_id: {obs.source_id for obs in entry.observations}
        for entry in analysis.items
    } == {
        "mcp:io.github.sample-org/search": {
            "smithery_servers",
            "official_mcp_registry",
            "mcp_toplist",
        },
        "mcp:io.github.sample-org/data": {"official_mcp_registry"},
    }
    search = next(entry for entry in analysis.items if entry.canonical_id.endswith("/search"))
    assert {obs.canonical_id for obs in search.observations} == {
        "mcp:io.github.sample-org/search",
        "mcp:smithery.ai/sample-org/search-mcp",
        "mcp:glama/sample-org/search-mcp",
    }


def test_browser_24h_metric_remains_recent_when_history_is_unavailable() -> None:
    from frontier_pulse.pipeline.extension_analytics import analyze_extensions

    observation = item("Chromium", metrics=ExtensionMetrics(recent_installs=7))
    analysis = analyze_extensions((observation,), {})
    assert not analysis.top_all_time
    (rank,) = analysis.rising_stars
    assert rank.metric == "recent_installs" and rank.basis == "upstream_recent" and rank.value == 7


def test_storage_replaces_exact_run_and_finds_latest_successful_weekly_baseline(tmp_path) -> None:
    from frontier_pulse.storage.extensions_store import ExtensionStore

    def source(at: datetime, total: int | None) -> ExtensionSourceResult:
        return ExtensionSourceResult(
            source_id="skills_sh_leaderboard",
            source_url="https://www.skills.sh/",
            observed_at=at,
            status="failed" if total is None else "ok",
            error="HTTP 503" if total is None else None,
            items=()
            if total is None
            else (
                item("Debugging", observed_at=at, metrics=ExtensionMetrics(total_installs=total)),
            ),
        )

    store = ExtensionStore(tmp_path / "combined.sqlite3")
    categories = load_config(CONFIG_DIR).taxonomy.extension_categories
    baseline_day = NOW - timedelta(days=7, hours=12)
    store.save("ai", categories, (source(NOW - timedelta(days=9), 400),))
    assert not store.baselines("ai", NOW, ("skills_sh_leaderboard",))
    old = store.save("ai", categories, (source(baseline_day, 1),))
    assert old == store.save("ai", categories, (source(baseline_day, 3),))
    store.save("ai", categories, (source(NOW - timedelta(days=7), None),))
    store.save("ai", categories, (source(NOW, 6),))
    latest = store.latest()
    assert latest is not None
    assert latest.observed_at == NOW
    assert latest.results[0].items[0].metrics.total_installs == 6
    (baseline,) = store.baselines("ai", NOW, ("skills_sh_leaderboard",))["skills_sh_leaderboard"]
    assert baseline.observed_at == baseline_day
    assert baseline.metrics.total_installs == 3


def test_legacy_zero_confidence_assignment_is_uncategorized_when_loaded(tmp_path: Path) -> None:
    from frontier_pulse.storage.extensions_store import ExtensionStore

    store = ExtensionStore(tmp_path / "legacy.sqlite3")
    categories = load_config(CONFIG_DIR).taxonomy.extension_categories
    # model_copy bypasses validation to reconstruct the pre-fix serialized assignment.
    legacy = item("Local Weather").model_copy(
        update={
            "category": "coding_engineering",
            "category_confidence": 0.0,
            "category_reasons": ("Use the first configured category",),
        }
    )
    store.save(
        "ai",
        categories,
        (
            ExtensionSourceResult(
                source_id=legacy.source_id,
                source_url=legacy.source_url,
                status="ok",
                observed_at=NOW,
                items=(legacy,),
            ),
        ),
    )

    snapshot = store.latest()
    assert snapshot is not None
    (restored,) = snapshot.results[0].items
    assert restored.category == "uncategorized"
    assert restored.category_confidence == 0.0
    assert restored.category_reasons != legacy.category_reasons
