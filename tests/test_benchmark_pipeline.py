"""Offline analytics, persistence, and snapshot acceptance tests."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

BASE = datetime(2026, 11, 28, 3, tzinfo=UTC)


def board(source, rows, *, day=0, version="1.0", layer="model", unit="percent", domain="ai"):
    from frontier_pulse.collectors.benchmarks import (
        BenchmarkEntry,
        BenchmarkLayer,
        SourceFetchResult,
    )

    url = f"https://example.org/{source}"
    observed = BASE + timedelta(days=day)
    layer = BenchmarkLayer(layer)
    return SourceFetchResult(
        source_id=source,
        source_url=url,
        layer=layer,
        status="ok",
        observed_at=observed,
        board_version=version,
        http_status=200,
        entries=[
            BenchmarkEntry(
                domain=domain,
                source_id=source,
                source_url=url,
                observed_at=observed,
                layer=layer,
                board_version=version,
                entity_key=item[0],
                model_name=item[0] if layer != "harness" else None,
                harness_name="Demo CLI" if layer != "model" else None,
                rank=item[1],
                score=item[2],
                score_unit=unit,
                cost_usd=item[3],
                effort=item[4] if len(item) > 4 else None,
                raw_metadata={"cost_basis": "usd_per_task"},
            )
            for item in rows
        ],
    )


def failed_board(source, *, day=0, version=None):
    from frontier_pulse.collectors.benchmarks import BenchmarkLayer, SourceFetchResult

    return SourceFetchResult(
        source_id=source,
        source_url=f"https://example.org/{source}",
        layer=BenchmarkLayer.MODEL,
        status="failed",
        observed_at=BASE + timedelta(days=day),
        board_version=version,
        http_status=503,
        error="HTTP 503 from publisher",
    )


def test_composite_uses_midrank_per_board_and_requires_two_distinct_sources():
    from frontier_pulse.pipeline.benchmark_analytics import composite_index

    ab = board(
        "ratings",
        [
            ("model-a", 1, 1610, 2, "high"),
            ("model-a", 2, 1590, 1, "low"),
            ("model-b", 3, 1500, None),
            ("model-c", 3, 1500, None),
            ("only-one", 5, 1300, None),
        ],
        unit="elo",
    )
    cd = board(
        "accuracy",
        [
            ("model-b", 1, 80, None),
            ("model-a", 2, 70, None),
            ("model-d", 3, 20, None),
        ],
    )
    coding = board("agents", [("model-c", 1, 80, None)], layer="coding_agent")
    different_domain = board("other", [("model-c", 1, 70, None)], domain="research")
    records = composite_index([ab, cd, coding, different_domain])
    assert [row.entity_key for row in records] == ["model-a", "model-b"]
    assert records[0].board_count == 2
    assert records[0].percentiles == {"accuracy": 50.0, "ratings": 100.0}
    assert records[0].percentile_median == 75
    assert records[1].percentiles == {"accuracy": 100.0, "ratings": 50.0}
    assert records[1].percentile_median == 75


def test_composite_does_not_count_older_versions_as_new_boards():
    from frontier_pulse.pipeline.benchmark_analytics import composite_index

    old = board("ratings", [("model-a", 1, 100, 1)])
    new = board("ratings", [("model-a", 1, 95, 1)], version="2.0", day=1)
    assert composite_index([old, new]) == []
    independent = board("accuracy", [("model-a", 1, 72, 1)])
    records = composite_index([old, new, independent])
    assert records[0].percentiles == {"accuracy": 50.0, "ratings": 50.0}


def test_composite_collapses_saved_publisher_aliases_before_ranking_the_board():
    from frontier_pulse.pipeline.benchmark_analytics import composite_index

    archived = board(
        "ratings",
        [
            ("claude-fable-5-2", 1, 90, 1),
            ("fable-5-2", 2, 80, 1),
            ("other-model", 3, 70, 1),
            ("last-model", 4, 20, 1),
        ],
    )
    current = board("accuracy", [("claude-fable-5-2", 1, 80, 1), ("other-model", 2, 60, 1)])
    result = {row.entity_key: row for row in composite_index([archived, current])}
    assert result["other-model"].percentiles == {"accuracy": 0, "ratings": 50}


def test_pareto_keeps_exact_ties_and_uses_only_positive_costs_and_comparable_scores():
    from frontier_pulse.pipeline.benchmark_analytics import pareto_frontiers

    alpha = board(
        "accuracy",
        [
            ("invalid-no-cost", 1, 100, None),
            ("invalid-zero-cost", 2, 98, 0),
            ("flagship", 3, 95, 7),
            ("dominated-same-score", 3, 95, 8),
            ("dominated-same-cost", 5, 90, 7),
            ("cheapest", 6, 80, 2),
            ("tie", 6, 80, 2),
            ("dominated-both", 8, 75, 3),
        ],
    )
    elo = board("rating", [("elo-only", 1, 1800, 1)], unit="elo")
    harness = board("harnesses", [("isolated", 1, 80, 1)], layer="harness")
    results = {row.source_id: row for row in pareto_frontiers([alpha, elo, harness])}
    assert set(results) == {"accuracy", "rating", "harnesses"}
    points = results["accuracy"].points
    assert [point.entry.entity_key for point in points] == ["cheapest", "tie", "flagship"]
    assert [point.entry.entity_key for point in points if point.flagship] == ["flagship"]
    assert [point.entry.entity_key for point in points if point.lowest_cost] == ["cheapest", "tie"]
    assert not any(point.sweet_spot for point in points)
    assert results["rating"].score_unit == "elo"
    assert not results["rating"].points[0].sweet_spot
    assert results["harnesses"].layer == "harness"


def test_pareto_marks_the_largest_chord_deviation_between_the_endpoints():
    from frontier_pulse.pipeline.benchmark_analytics import pareto_frontiers

    source = board(
        "accuracy",
        [
            ("flagship", 1, 100, 10),
            ("late-gain", 2, 92, 5),
            ("knee", 3, 80, 2),
            ("budget-endpoint", 4, 10, 0.005),
        ],
    )
    (frontier,) = pareto_frontiers([source])
    assert [p.entry.entity_key for p in frontier.points if p.sweet_spot] == ["knee"]
    assert [p.entry.entity_key for p in frontier.points if p.lowest_cost] == ["budget-endpoint"]
    assert [p.entry.entity_key for p in frontier.points if p.flagship] == ["flagship"]


@pytest.mark.parametrize(
    ("scores", "costs", "expected_knee"),
    [
        ((10, 50, 90), (1, 5, 9), []),
        ((10, 40, 70, 90), (1, 2, 5, 9), ["model-1"]),
    ],
)
def test_pareto_handles_collinear_points_and_prefers_lower_cost_for_equal_distances(
    scores,
    costs,
    expected_knee,
):
    from frontier_pulse.pipeline.benchmark_analytics import pareto_frontiers

    ascending = enumerate(zip(scores, costs, strict=True))
    source = board(
        "accuracy",
        [
            (f"model-{index}", len(scores) - index, score, cost)
            for index, (score, cost) in ascending
        ],
    )
    (frontier,) = pareto_frontiers([source])
    assert [p.entry.entity_key for p in frontier.points if p.sweet_spot] == expected_knee


def test_pareto_never_compares_different_cost_bases_even_in_one_board():
    from frontier_pulse.pipeline.benchmark_analytics import pareto_frontiers

    source = board("costs", [("model-a", 1, 100, 1), ("model-b", 2, 50, 2)])
    source.entries[1].raw_metadata["cost_basis"] = "usd_per_pass"
    assert {
        result.cost_basis: result.points[0].entry.entity_key
        for result in pareto_frontiers([source])
    } == {"usd_per_pass": "model-b", "usd_per_task": "model-a"}


def test_same_version_events_cover_rank_score_cost_and_new_entry():
    from frontier_pulse.pipeline.benchmark_analytics import detect_events

    earlier = board(
        "accuracy",
        [
            ("incumbent", 1, 85, 10),
            ("model-a", 4, 80, 10, "high"),
            ("model-a", 5, 65, 2, "low"),
        ],
    )
    current = board(
        "accuracy",
        [
            ("model-a", 1, 81.6, 8, "high"),
            ("new", 2, 80, 1),
            ("incumbent", 3, 75, 9),
            ("model-a", 5, 65, 2, "low"),
        ],
        day=1,
    )
    events = detect_events(current, earlier)
    assert {event.kind for event in events if event.effort == "high"} == {
        "new_leader",
        "entered_top3",
        "rank_jump",
        "score_jump",
        "cost_drop",
    }
    assert {event.kind for event in events if event.entity_key == "new"} == {
        "new_entry",
        "entered_top3",
    }
    assert all(event.source_id == "accuracy" and event.board_version == "1.0" for event in events)
    event = next(event for event in events if event.kind == "cost_drop")
    assert event.previous_cost_usd == 10
    assert event.cost_usd == 8
    assert event.observed_at == current.observed_at


def test_elo_significant_absolute_gain_can_be_below_two_percent():
    from frontier_pulse.pipeline.benchmark_analytics import detect_events

    earlier = board("ratings", [("model-a", 1, 1800, 10)], unit="elo")
    current = board("ratings", [("model-a", 1, 1825, 10)], unit="elo", day=1)
    assert [event.kind for event in detect_events(current, earlier)] == ["score_jump"]


def test_frontiercode_coverage_expansion_establishes_a_new_alert_baseline(tmp_path):
    from frontier_pulse.config import load_config
    from frontier_pulse.pipeline.benchmark_analytics import detect_events
    from frontier_pulse.pipeline.publish import publish
    from frontier_pulse.storage.sqlite_store import SQLiteStore

    source = "cognition_frontiercode"
    best = [("model-a", 1, 50, 3, "high"), ("model-b", 2, 45, 2, "high")]
    earlier = board(source, best, version="2.0", layer="coding_agent")

    def full_board(day, score):
        rows = [*best, ("model-a", 2, score, 1, "low")]
        result = board(source, rows, day=day, version="2.0", layer="coding_agent")
        for entry in result.entries:
            entry.raw_metadata["rank_basis"] = "score"
        return result

    db, root = tmp_path / "state.db", tmp_path / "output"
    store = SQLiteStore(db)
    current = full_board(1, 48)
    assert detect_events(current, earlier) == []
    for attempt in (earlier, current):
        store.record_run("ai", attempt.observed_at, [attempt])
    publish([load_config()], db, root)
    digest = json.loads((root / "digest/latest.json").read_bytes())
    assert not digest["alerts"]

    improved = full_board(2, 55)
    store.record_run("ai", improved.observed_at, [improved])
    publish([load_config()], db, root)
    digest = json.loads((root / "digest/latest.json").read_bytes())
    assert {alert["kind"] for alert in digest["alerts"]} == {"new_leader", "value_breakthrough"}


def test_significant_absolute_score_decline_is_reported():
    from frontier_pulse.pipeline.benchmark_analytics import detect_events

    earlier = board("accuracy", [("model-a", 1, 80, None)])
    current = board("accuracy", [("model-a", 1, 77, None)], day=1)
    (event,) = detect_events(current, earlier)
    assert (event.kind, event.previous_score, event.score) == ("score_jump", 80, 77)


@pytest.mark.parametrize(
    "version",
    ["unversioned", "  UnVeRsIoNeD  ", "ECI:UNVERSIONED", "epoch-eci:unversioned"],
)
def test_unversioned_boards_never_emit_anomalies_even_when_metrics_change(version):
    from frontier_pulse.pipeline.benchmark_analytics import detect_events

    previous = board("accuracy", [("model-a", 5, 50, 100)], version=version)
    current = board("accuracy", [("model-a", 1, 80, 50)], version=version, day=1)
    assert detect_events(current, previous) == []


def test_history_matches_previously_saved_model_aliases_without_reporting_a_new_entry():
    from frontier_pulse.pipeline.benchmark_analytics import detect_events

    previous = board(
        "terminal_bench",
        [("opus-5-5@claude-code", 1, 65, 5, "max")],
        layer="coding_agent",
    )
    current = board(
        "terminal_bench",
        [("claude-opus-5-5@claude-code", 1, 70, 5, "max")],
        layer="coding_agent",
        day=1,
    )
    (event,) = detect_events(current, previous)
    assert event.kind == "score_jump"
    assert event.entity_key == "claude-opus-5-5@claude-code"
    assert (event.previous_score, event.score) == (65, 70)


def test_history_skips_ambiguous_legacy_configurations_after_alias_resolution():
    from frontier_pulse.pipeline.benchmark_analytics import detect_events

    previous = board(
        "accuracy",
        [
            ("fable-5-2", 1, 90, 1, "max"),
            ("claude-fable-5-2", 4, 65, 1, "max"),
        ],
    )
    current = board("accuracy", [("claude-fable-5-2", 1, 90, 1, "max")], day=1)
    assert detect_events(current, previous) == []


@pytest.mark.parametrize(
    ("previous_source", "previous_version", "current_version", "unit"),
    [
        ("unrelated", "1.0", "1.0", "percent"),
        ("accuracy", "1.0", "2.0", "percent"),
        ("accuracy", "epoch-eci:unversioned", "epoch-eci:unversioned", "percent"),
        ("accuracy", "1.0", "1.0", "elo"),
    ],
)
def test_anomalies_require_known_same_version_source_and_score_units(
    previous_source,
    previous_version,
    current_version,
    unit,
):
    from frontier_pulse.pipeline.benchmark_analytics import detect_events

    previous = board(
        previous_source, [("model-a", 5, 50, 100)], version=previous_version, unit=unit
    )
    current = board("accuracy", [("model-a", 1, 80, 50)], version=current_version, day=1)
    assert detect_events(current, previous) == []
    assert detect_events(current, None) == []


def test_sqlite_keeps_attempt_and_effective_history_idempotently(tmp_path):
    from frontier_pulse.storage.sqlite_store import SQLiteStore

    path = tmp_path / "nested" / "radar.db"
    store = SQLiteStore(path)
    one = board("accuracy", [("model-a", 1, 70, 2)])
    two = board("accuracy", [("model-a", 1, 79, 1.5)], day=1)
    new_version = board("accuracy", [("model-a", 1, 69, 1.5)], day=2, version="2.0")
    failure = failed_board("accuracy", day=3)
    other = board("ratings", [("model-b", 1, 88, None)], day=3)
    for attempt in (one, two, new_version):
        store.record_run("ai", attempt.observed_at, [attempt])
    run_id = store.record_run("ai", failure.observed_at, [failure, other])
    assert store.record_run("ai", failure.observed_at, [other, failure]) == run_id
    outside_domain = board("accuracy", [("outside", 1, 100, 1)], day=4, domain="research")
    store.record_run("research", outside_domain.observed_at, [outside_domain])

    reopened = SQLiteStore(path)
    assert reopened.latest_attempt("ai", "accuracy") == failure
    assert reopened.successful_snapshots("ai", "accuracy", "1.0") == (two, one)
    assert reopened.successful_snapshots("ai", "accuracy", "2.0") == (new_version, None)
    assert reopened.successful_snapshots("research", "accuracy", "2.0") == (None, None)
    state = reopened.read_run(run_id)
    assert state.run_id == run_id
    assert state.sources[0].attempt == failure
    assert state.sources[0].latest_successful == new_version
    assert state.sources[0].previous_successful is None
    assert state.sources[1].latest_successful == other
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (1,)
        assert connection.execute("SELECT COUNT(*) FROM runs").fetchone() == (5,)
        assert connection.execute("SELECT COUNT(*) FROM source_runs").fetchone() == (6,)
        assert connection.execute("SELECT COUNT(*) FROM benchmark_entries").fetchone() == (5,)


def test_storage_rejects_duplicate_sources_before_any_insert(tmp_path):
    from frontier_pulse.storage.sqlite_store import SQLiteStore

    store = SQLiteStore(tmp_path / "radar.db")
    attempt = board("accuracy", [("model-a", 1, 80, 1)])
    with pytest.raises(ValueError, match="duplicate"):
        store.record_run("ai", attempt.observed_at, [attempt, attempt])
    assert store.read_run() is None


def test_benchmark_snapshot_and_markdown_show_failed_attempt_and_stale_board(tmp_path):
    from frontier_pulse.pipeline.benchmark_report import export_collection
    from frontier_pulse.storage.sqlite_store import SQLiteStore

    store = SQLiteStore(tmp_path / "radar.db")
    historical = board("accuracy", [("old", 1, 90, 10)])
    store.record_run("ai", historical.observed_at, [historical])
    failure = failed_board("accuracy", day=1)
    harness = board(
        "isolated",
        [("harness-flagship", 1, 95, 2), ("harness-knee", 2, 75, 0.6), ("harness-low", 3, 30, 0.3)],
        day=1,
        layer="harness",
    )
    for entry in harness.entries:
        entry.pass_rate = entry.score
        entry.cache_hit_rate = 95
        entry.raw_metadata["cost_basis"] = "usd_per_pass"
    run_id = store.record_run("ai", failure.observed_at, [failure, harness])
    state = store.read_run(run_id)
    export_collection(state, tmp_path / "out")
    dest = tmp_path / "out" / "benchmarks"
    doc = json.loads((dest / "latest.json").read_text(encoding="utf-8"))
    markdown = (dest / "latest.md").read_text(encoding="utf-8")
    assert doc["schema_version"] == 1
    assert doc["run_id"] == run_id
    assert doc["domain"] == "ai"
    assert doc["observed_at"] == "2026-11-29T03:00:00Z"
    assert json.loads((dest / "2026-11-29.json").read_text(encoding="utf-8")) == doc
    accuracy = doc["sources"][0]
    assert accuracy["attempt"]["status"] == "failed"
    assert accuracy["attempt"]["entry_count"] == 0
    assert accuracy["latest_successful"]["entries"][0]["entity_key"] == "old"
    assert accuracy["is_stale"] is True
    assert doc["analytics"]["events"] == []
    (frontier,) = doc["analytics"]["pareto_frontiers"]
    assert frontier["source_id"] == "isolated"
    assert [p["entry"]["entity_key"] for p in frontier["points"] if p["sweet_spot"]] == [
        "harness-knee",
    ]
    assert [p["entry"]["entity_key"] for p in frontier["points"] if p["lowest_cost"]] == [
        "harness-low",
    ]
    for label in (
        "Layer 1",
        "Layer 2",
        "Layer 3",
        "Cost/pass",
        "Pass rate",
        "Cache hit rate",
        "failed",
        "https://example.org/accuracy",
        "最强旗舰",
        "性价比甜点",
        "最低成本",
    ):
        assert label in markdown


def test_older_run_can_archive_its_date_without_replacing_newer_outputs(tmp_path):
    from frontier_pulse.pipeline.benchmark_report import export_collection
    from frontier_pulse.storage.sqlite_store import SQLiteStore

    store = SQLiteStore(tmp_path / "radar.db")
    newer = board("accuracy", [("new", 1, 91, 10)], day=1)
    prior_date = board("accuracy", [("prior-date", 1, 71, 10)], day=-1)
    # The second publication uses an older observation from the same UTC date.
    older = board("accuracy", [("older-same-date", 1, 81, 10)], day=0.9)
    ids = [store.record_run("ai", item.observed_at, [item]) for item in (newer, older, prior_date)]
    for run_id in ids:
        export_collection(store.read_run(run_id), tmp_path)
    folder = tmp_path / "benchmarks"
    assert json.loads((folder / "latest.json").read_text(encoding="utf-8"))["run_id"] == ids[0]
    assert ids[0][:12] in (folder / "latest.md").read_text(encoding="utf-8")
    assert json.loads((folder / "2026-11-29.json").read_text(encoding="utf-8"))["run_id"] == ids[0]
    assert json.loads((folder / "2026-11-27.json").read_text(encoding="utf-8"))["run_id"] == ids[2]
