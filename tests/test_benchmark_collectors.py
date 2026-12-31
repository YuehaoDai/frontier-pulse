"""Offline response contracts derived from the publishers' public pages."""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from benchmark_fixtures import (
    AA_FEATURED,
    BOARDS,
    COGNITION_DATA,
    COGNITION_DATA_PATH,
    LIVE_FILES,
    flight_html,
)
from pydantic import ValidationError

from frontier_pulse.config import ModuleName, load_config

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"
OBSERVED = datetime(2026, 11, 28, 3, tzinfo=UTC)


def _sources():
    return {
        source.id: source
        for source in load_config(CONFIG_DIR).sources.sources
        if source.module == ModuleName.BENCHMARKS
    }


def _collect(source_ids, handler, *, cognition_data=COGNITION_DATA):
    from frontier_pulse.collectors.benchmarks import collect_sources

    def respond(request):
        if request.url.host == "cognition.com" and request.url.path == COGNITION_DATA_PATH:
            return httpx.Response(200, json=cognition_data)
        return handler(request)

    sources = _sources()
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        return collect_sources(
            [sources[source_id] for source_id in source_ids], OBSERVED, client=client
        )


@pytest.mark.parametrize(
    ("source_id", "layer", "version", "count", "leader", "effort", "score", "cost"),
    [
        ("frontier_harness_eval", "harness", "1.1", 2, "Codex CLI", None, 61.1, 0.937),
        ("frontier_harness_arena", "harness", "lite-1.0.0", 2, "Pi", None, 82.4, 0.227),
        (
            "cognition_frontiercode",
            "coding_agent",
            "2.0",
            3,
            "Claude Fable 5.2",
            "xhigh",
            50.18,
            17.734,
        ),
        ("terminal_bench", "coding_agent", "4.1.0", 3, "GPT-6.2 Astra", "max", 71.21, 6.0),
        (
            "artificial_analysis_coding_agents",
            "coding_agent",
            "2.1",
            4,
            "Gemini 4 Neon",
            "xhigh",
            58.6395593,
            6.86,
        ),
        (
            "artificial_analysis_models",
            "model",
            "5.0.2",
            2,
            "Claude Fable 5.2",
            "max",
            64.7656159,
            26.54,
        ),
        ("livebench", "model", "2.0/2026-11-06", 2, "Claude Fable 5.2", "xhigh", 84.9, 2.0),
        (
            "benchmark_almanac",
            "model",
            "epoch-eci:unversioned",
            2,
            "Claude Fable 5.2",
            None,
            173.2,
            None,
        ),
    ],
)
def test_collects_public_board_shape(source_id, layer, version, count, leader, effort, score, cost):
    path, markup = BOARDS[source_id]

    def respond(request):
        if request.url.path == path:
            return httpx.Response(200, text=markup)
        return httpx.Response(200, text=LIVE_FILES[request.url.path])

    (result,) = _collect([source_id], respond)
    assert result.status == "ok", result.error
    assert result.layer == layer
    assert result.board_version == version
    assert result.http_status == 200
    assert result.observed_at == OBSERVED
    assert len(result.entries) == count
    top = result.entries[0]
    assert top.rank == 1
    assert (top.harness_name if layer == "harness" else top.model_name) == leader
    assert top.effort == effort
    assert top.score == pytest.approx(score)
    assert top.cost_usd == cost
    assert top.source_url == result.source_url
    resource = {
        "livebench": "/data/20261106/table.csv",
        "cognition_frontiercode": COGNITION_DATA_PATH,
    }.get(source_id, path)
    assert top.raw_metadata["data_url"].endswith(resource)

    if source_id == "frontier_harness_eval":
        assert top.pass_rate == 61.1
        assert top.cache_hit_rate == 93.9
        assert top.duration_seconds == 2628
        assert top.raw_metadata["cost_basis"] == "usd_per_pass"
    if source_id == "cognition_frontiercode":
        assert top.pass_rate == 54.7
        assert top.output_tokens == 156009
        assert top.entity_key == "claude-fable-5-2@claude-code"
        assert [(entry.effort, entry.rank) for entry in result.entries] == [
            ("xhigh", 1), ("max", 2), ("low", 3),
        ]
    if source_id == "terminal_bench":
        assert top.cache_hit_rate == 90
        assert top.duration_seconds == 4000
        assert top.output_tokens == 1000
        assert top.raw_metadata["total_cost_usd"] == 60
        assert top.entity_key == "gpt-6-2-astra@codex-cli"
    if source_id == "artificial_analysis_coding_agents":
        assert top.score_unit == "index"
        assert top.pass_rate is None
        assert top.duration_seconds == 1829
        assert top.cache_hit_rate == pytest.approx(95.24)
        assert top.output_tokens == 125640.25
    if source_id == "artificial_analysis_models":
        assert top.duration_seconds == 2422.67
        assert top.raw_metadata["variant"] == "default-fallback"
        assert top.entity_key == "claude-fable-5-2"
    if source_id == "benchmark_almanac":
        assert top.raw_metadata["score_source_url"] == "https://epoch.ai/eci"


def test_public_board_aliases_align_claude_code_across_all_three_coding_sources():
    from frontier_pulse.pipeline.benchmark_analytics import composite_index

    routes = {}
    for source_id, source in _sources().items():
        path, markup = BOARDS[source_id]
        host = source.url.host
        if host == "github.com":
            host = "raw.githubusercontent.com"
        routes[host, path] = markup
    routes.update({("livebench.ai", path): markup for path, markup in LIVE_FILES.items()})

    def respond(request):
        return httpx.Response(200, text=routes[request.url.host, request.url.path])

    boards = _collect(list(BOARDS), respond)
    assert all(board.status == "ok" for board in boards)
    index = {(row.layer, row.entity_key): row for row in composite_index(boards)}
    coding_sources = {
        "terminal_bench",
        "cognition_frontiercode",
        "artificial_analysis_coding_agents",
    }
    for model_key in ("claude-fable-5-2", "claude-opus-5-5"):
        coding = index["coding_agent", model_key + "@claude-code"]
        assert coding.board_count == 3
        assert set(coding.percentiles) == coding_sources
    assert set(index["model", "claude-fable-5-2"].percentiles) == {
        "artificial_analysis_models",
        "benchmark_almanac",
        "livebench",
    }
    assert set(index["harness", "pi"].percentiles) == {
        "frontier_harness_eval",
        "frontier_harness_arena",
    }
    terminal = next(board for board in boards if board.source_id == "terminal_bench")
    fable = next(entry for entry in terminal.entries if entry.model_name == "Fable 5.2")
    assert fable.entity_key == "claude-fable-5-2@claude-code"


def test_dashboard_publishes_all_eight_sources_as_complete_versioned_cohorts():
    from frontier_pulse.pipeline.dashboard_benchmarks import build_benchmarks

    def respond(request):
        if request.url.path == "/":
            source = "livebench" if request.url.host == "livebench.ai" else "terminal_bench"
            return httpx.Response(200, text=BOARDS[source][1])
        for path, markup in BOARDS.values():
            if request.url.path == path:
                return httpx.Response(200, text=markup)
        return httpx.Response(200, text=LIVE_FILES[request.url.path])

    boards = _collect(list(BOARDS), respond)
    payload, incomplete = build_benchmarks(load_config(CONFIG_DIR), boards)
    cohorts = {row["benchmark"]["id"]: row for row in payload["cohorts"]}
    assert len(payload["cohorts"]) == len(cohorts) == 8
    assert set(cohorts) == set(BOARDS)
    assert not incomplete and payload["coverage"]["status"] == "complete"
    assert set(payload["coverage"]["mapped_source_ids"]) == set(BOARDS)
    for row in cohorts.values():
        assert all(row[field] for field in ("label", "description", "metric_label", "category"))
        assert "tasks-" not in row["label"]
        assert row["runs"]
    assert cohorts["frontier_harness_eval"]["fixed_model"] is None
    assert "GLM-5.3" in cohorts["frontier_harness_eval"]["evaluation_models"]
    assert cohorts["frontier_harness_arena"]["evaluation_models"] is None
    assert cohorts["frontier_harness_arena"]["cost_basis"]["unit"] == "usd_per_pass"
    assert cohorts["benchmark_almanac"]["metric_label"] == "Epoch Capabilities Index"
    cognition = cohorts["cognition_frontiercode"]
    assert len(cognition["runs"]) == 3
    assert {run["effort"] for run in cognition["runs"]} == {"xhigh", "max", "low"}
    assert {run["rank"] for run in cognition["runs"]} == {None}
    assert all(
        run["evidence"][0]["source_url"].endswith(COGNITION_DATA_PATH) for run in cognition["runs"]
    )


def test_cognition_does_not_publish_a_missing_main_result_as_a_partial_board():
    data = {**COGNITION_DATA, "data": {"Claude Fable 5.2": {"xhigh": {}}}}
    (board,) = _collect(
        ["cognition_frontiercode"],
        lambda _: httpx.Response(200, text=BOARDS["cognition_frontiercode"][1]),
        cognition_data=data,
    )
    assert board.status == "failed"
    assert "main" in board.error
    assert not board.entries


def test_aa_coding_dashboard_keeps_run_settings_and_unpinned_versions_together():
    from frontier_pulse.pipeline.dashboard_benchmarks import build_benchmarks

    versions = {
        key: {"min": {"version": "0.1.8"}, "max": {"version": "0.1.8"}}
        for key in ("frontiercode-v2.0", "swe-atlas-qna", "terminal-bench-v4")
    }
    unpinned = dict(versions)
    unpinned["terminal-bench-v4"] = {
        "min": {"version": "0.1.8"}, "max": {"version": "0.1.9"},
    }
    markup = flight_html({"benchmarkRows": [
        {**AA_FEATURED, "versions": versions},
        {**AA_FEATURED, "versions": versions, "model": {
            **AA_FEATURED["model"], "suffix": "High, Default Fallback",
        }},
        {**AA_FEATURED, "agentName": "Rolling CLI", "versions": unpinned},
    ]}, "Artificial Analysis Coding Agent Index v2.1")
    boards = _collect(["artificial_analysis_coding_agents"],
                      lambda request: httpx.Response(200, text=markup))
    payload, incomplete = build_benchmarks(load_config(CONFIG_DIR), boards)
    assert not incomplete
    cohort, = payload["cohorts"]
    assert cohort["layer"] == "model_harness"
    assert cohort["task_set"]["version"] == "frontiercode-v2.0+swe-atlas-qna+terminal-bench-v4"
    runs = cohort["runs"]
    assert len({run["subject_id"] for run in runs}) == len(runs) == 3
    assert len({run["display_name"] for run in runs}) == len(runs)
    assert {run["harness"]["version"] for run in runs} == {"0.1.8", "未公布"}
    assert {run["model"]["version"] for run in runs} == {"Gemini 4 Neon"}
    assert {run["effort"] for run in runs} == {"xhigh", "high"}
    assert {run["variant"] for run in runs} == {None, "default-fallback"}


def test_almanac_sub_benchmarks_preserve_independent_scores_from_sqlite(tmp_path):
    from frontier_pulse.pipeline.dashboard_benchmarks import build_benchmarks
    from frontier_pulse.storage.sqlite_store import SQLiteStore

    [board] = _collect(
        ["benchmark_almanac"],
        lambda _: httpx.Response(200, text=BOARDS["benchmark_almanac"][1]),
    )
    first = board.entries[0]
    other = first.model_copy(update={
        "score": 65.0,
        "raw_metadata": {
            "sub_benchmark": "aa-intelligence",
            "sub_benchmark_label": "Artificial Analysis Intelligence Index",
        },
    })
    multi = type(board).model_validate({
        **board.model_dump(), "entries": [*board.entries, other],
    })
    store = SQLiteStore(tmp_path / "almanac.db")
    store.record_run("ai", OBSERVED, [multi])
    stored = store.source_history("ai", "benchmark_almanac", OBSERVED)
    payload, incomplete = build_benchmarks(load_config(CONFIG_DIR), [stored])
    assert not incomplete
    cohorts = {row["metric_label"]: row for row in payload["cohorts"]}
    assert set(cohorts) == {"Epoch Capabilities Index", "Artificial Analysis Intelligence Index"}
    assert len(cohorts["Epoch Capabilities Index"]["runs"]) == 2
    aa_runs = cohorts["Artificial Analysis Intelligence Index"]["runs"]
    assert [run["score"] for run in aa_runs] == [65]


@pytest.mark.parametrize(
    ("names", "expected_key"),
    [
        (("Fable 5.2", "Claude Fable 5.2"), "claude-fable-5-2"),
        (("Opus 5.5", "Claude Opus 5.5"), "claude-opus-5-5"),
        (("Sonnet 5.5", "Claude Sonnet 5.5"), "claude-sonnet-5-5"),
        (("Haiku 5.5", "Claude Haiku 5.5"), "claude-haiku-5-5"),
        (("GPT-6.2 Astra", "GPT 6.2 Astra"), "gpt-6-2-astra"),
        (("Gemini 4 Neon", "Gemini-4-Neon"), "gemini-4-neon"),
        (("Kimi K3", "Kimi-K3"), "kimi-k3"),
        (("GLM 5.3 Flash", "GLM-5.3-Flash"), "glm-5-3-flash"),
        (("DeepSeek V4.1 Flash 1017", "DeepSeek-V4.1-Flash-1017"), "deepseek-v4-1-flash-1017"),
        (("Grok 4.7", "Grok-4.7"), "grok-4-7"),
        (("Muse Wonder", "Muse Wonder 1", "Muse Wonder 1.0"), "muse-wonder"),
        (("Muse Wonder Full",), "muse-wonder-full"),
        (("Muse Spark Open",), "muse-spark-open"),
        (("Claude Fable 5.1",), "claude-fable-5-1"),
    ],
)
def test_model_keys_normalize_publisher_aliases_without_merging_distinct_releases(
    names, expected_key
):
    from frontier_pulse.collectors.benchmarks import BenchmarkLayer
    from frontier_pulse.collectors.benchmarks.models import BenchmarkRow
    from frontier_pulse.collectors.benchmarks.parsing import entity_key

    assert {
        entity_key(
            BenchmarkLayer.MODEL, BenchmarkRow(model_name=name, score=1.0, score_unit="index")
        )
        for name in names
    } == {expected_key}


@pytest.mark.parametrize("source_id", BOARDS)
@pytest.mark.parametrize("body", ["", "<html><table><tr><td>unrelated 99</td></tr></table></html>"])
def test_empty_or_malformed_board_is_a_failed_attempt(source_id, body):
    (result,) = _collect([source_id], lambda _: httpx.Response(200, text=body))
    assert result.status == "failed"
    assert result.http_status == 200
    assert result.error
    assert result.entries == []


def test_livebench_checks_the_release_columns_before_scoring():
    def respond(request):
        path = request.url.path
        if path == "/":
            return httpx.Response(200, text=BOARDS["livebench"][1])
        if path.endswith("categories.json"):
            return httpx.Response(200, json={"Changed": ["unknown_column"]})
        return httpx.Response(200, text=LIVE_FILES[path])

    (result,) = _collect(["livebench"], respond)
    assert result.status == "failed"
    assert "column" in result.error.lower()


def test_fetch_retries_transient_http_and_isolates_terminal_failure(monkeypatch):
    attempts = 0

    def respond(request):
        nonlocal attempts
        if request.url.path == "/frontiercode":
            attempts += 1
            return httpx.Response(503)
        assert request.url.path == BOARDS["frontier_harness_arena"][0]
        return httpx.Response(200, text=BOARDS["frontier_harness_arena"][1])

    monkeypatch.setattr("time.sleep", lambda _: None)
    failed, good = _collect(["cognition_frontiercode", "frontier_harness_arena"], respond)
    assert attempts == 3
    assert failed.status == "failed"
    assert failed.http_status == 503
    assert "503" in failed.error
    assert good.status == "ok"


def test_benchmark_contract_rejects_wrong_types_and_cross_layer_rows():
    from frontier_pulse.collectors.benchmarks import BenchmarkEntry, SourceFetchResult

    source_url = "https://example.org/board"
    entry = {
        "domain": "ai",
        "source_id": "sample",
        "source_url": source_url,
        "observed_at": "2026-11-28T03:00:00Z",
        "board_version": "v1",
        "layer": "model",
        "entity_key": "sample-model",
        "model_name": "Sample Model",
        "rank": 1,
        "score": 15,
        "score_unit": "percent",
    }
    assert BenchmarkEntry.model_validate_json(json.dumps(entry)).observed_at == OBSERVED
    for override in (
        {"score": "15"},
        {"rank": True},
        {"score": 101},
        {"observed_at": "2026-11-28T03:00:00"},
        {"observed_at": "2026-11-28T11:00:00+08:00"},
        {"harness_name": "wrong layer"},
        {"layer": "coding_agent"},
        {"pass_rate": -1},
        {"source_url": "https://example.org user:pass@invalid"},
    ):
        with pytest.raises(ValidationError):
            BenchmarkEntry.model_validate_json(json.dumps({**entry, **override}))

    data = {
        "source_id": "sample",
        "source_url": source_url,
        "layer": "coding_agent",
        "status": "ok",
        "observed_at": "2026-11-28T03:00:00Z",
        "board_version": "v1",
        "entries": [entry],
        "http_status": 200,
    }
    with pytest.raises(ValidationError, match="match"):
        SourceFetchResult.model_validate_json(json.dumps(data))
    with pytest.raises(ValidationError):
        SourceFetchResult.model_validate_json(json.dumps({**data, "status": "failed"}))


def test_terminal_bench_accepts_top_level_flight_leaderboard_without_data_wrapper():
    markup = flight_html(
        {
            "leaderboard": {
                "id": "947c0b13-1d0f-43e0-bd7b-7e5d8c16187a",
                "name": "4-1-0",
                "title": "Terminal-Bench 4.1",
            },
            "rows": [
                {
                    "rank": 1,
                    "id": "row-1",
                    "leaderboard_id": "947c0b13-1d0f-43e0-bd7b-7e5d8c16187a",
                    "n_trials": 10,
                    "metadata": {
                        "agent_display": {"label": "Codex"},
                        "model_display": {"label": "GPT-6.2 Astra"},
                        "reasoning_effort": "max",
                    },
                    "metrics": {"accuracy": 71.21, "total_cost_usd": 60},
                    "status": "display",
                }
            ],
        },
        "TERMINAL-BENCH",
    )
    (result,) = _collect(["terminal_bench"], lambda _: httpx.Response(200, text=markup))
    assert result.status == "ok", result.error
    assert result.board_version == "4.1.0"
    assert len(result.entries) == 1
    assert result.entries[0].entity_key == "gpt-6-2-astra@codex-cli"


def test_frontier_harness_arena_accepts_original_versioned_results_heading():
    readme = BOARDS["frontier_harness_arena"][1].replace(
        "## Full results", "## Original v1.1 results"
    ) + "\n### Submitted results\n\n- **Community Harness** `0.1.0` scored 90/100.\n"
    (result,) = _collect(
        ["frontier_harness_arena"], lambda _: httpx.Response(200, text=readme)
    )
    assert result.status == "ok", result.error
    assert result.board_version == "lite-1.0.0"
    assert [entry.harness_name for entry in result.entries] == ["Pi", "OpenCode v2"]


def test_aa_coding_resolves_nested_best_flight_row_references():
    markup = flight_html(
        {
            "benchmarkRows": [
                "$6c:props:children:props:best:props:rows:0",
            ],
        },
        "Artificial Analysis Coding Agent Index v2.1",
        leading_records={
            "6c": [
                "$",
                "section",
                None,
                {
                    "className": "container",
                    "children": [
                        "$",
                        "$L70",
                        None,
                        {"best": ["$", "$L72", None, {"rows": [AA_FEATURED]}]},
                    ],
                },
            ]
        },
    )
    (result,) = _collect(
        ["artificial_analysis_coding_agents"], lambda _: httpx.Response(200, text=markup)
    )
    assert result.status == "ok", result.error
    assert len(result.entries) == 1
    assert result.entries[0].model_name == "Gemini 4 Neon"
    assert result.entries[0].harness_name == "Antigravity CLI"
