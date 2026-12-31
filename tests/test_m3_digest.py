import json
from datetime import timedelta

import httpx
import pytest
from test_m3_publication import NOW, seed_batch

from frontier_pulse.config import load_config


def test_two_stage_filters_before_scoring_and_checks_dynamic_weights():
    from frontier_pulse.pipeline.digest import Candidate, score_candidates
    from frontier_pulse.pipeline.llm import LLM
    from frontier_pulse.publication.schema import Evidence

    cfg = load_config()
    altered = cfg.preferences.model_copy(
        update={
            "weights": cfg.preferences.weights.model_copy(update={"frontier": 0, "usefulness": 55})
        }
    )

    def candidate(id):
        return Candidate(
            id=id,
            module="ecosystem",
            title="Engine release",
            summary="Official release",
            evidence=(
                Evidence(
                    source_id="paseo_repo",
                    source_url="https://github.com/getpaseo/paseo",
                    observed_at="2026-11-28T00:00:00Z",
                    published_at=None,
                    external_id=id,
                    kind="primary",
                ),
            ),
        )

    models = []

    def respond(request):
        assert request.url.path == "/v1/chat/completions"
        request_json = json.loads(request.content)
        models.append(request_json["model"])
        data = json.loads(request_json["messages"][-1]["content"])
        if request_json["model"] == "small":
            assert {row["id"] for row in data["candidates"]} == {"a", "b"}
            result = {"keep_ids": ["b"]}
        else:
            assert [row["id"] for row in data["candidates"]] == ["b"]
            result = {
                "executive_summary": "工作区引擎更新了任务调度。团队可以用并行任务核对实际收益。",
                "items": [
                    {
                        "id": "b",
                        "title_zh": "工作区引擎更新任务调度",
                        "summary_zh": "新版工作区引擎已发布",
                        "why_it_matters": "团队可在已有工作树验证并行调度。",
                        "scores": {
                            "novelty": 100,
                            "utility": 40,
                            "authority": 50,
                            "value": 0,
                            "safety": 0,
                        },
                    }
                ],
            }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        output = score_candidates(
            [candidate("a"), candidate("b")],
            altered,
            LLM(client, "https://llm.example.org/v1", "fixture", "large", "small"),
        )
    assert output.mode == "llm_two_stage"
    assert output.llm_model == "large"
    assert output.executive_summary.endswith("核对实际收益。")
    assert output.items[0]["title_zh"] == "工作区引擎更新任务调度"
    assert models == ["small", "large"]
    assert [(i["id"], i["score"], i["summary"]) for i in output.items] == [
        ("b", 32.0, "新版工作区引擎已发布")
    ]


def test_configured_llm_uses_deepseek_default_on_a_configured_compatible_endpoint(monkeypatch):
    from frontier_pulse.pipeline.llm import configured_llm

    monkeypatch.setenv("LLM_API_KEY", "fixture-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.org/v1")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    with configured_llm(True) as llm:
        assert llm.model == "deepseek-v4.1-flash-1017"
    monkeypatch.setenv("LLM_MODEL", "explicit-deployment")
    with configured_llm(True) as llm:
        assert llm.model == "explicit-deployment"


def test_stage_two_placeholder_fallback_can_retry_the_same_batch(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from frontier_pulse.pipeline import publish as publisher
    from frontier_pulse.pipeline.llm import LLM

    config = load_config()
    database, root = tmp_path / "state.db", tmp_path / "published"
    seed_batch(database, config, NOW, ok=True)
    for key in ("TYPESAFE_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    accepted = False

    def respond(request):
        messages = json.loads(request.content)["messages"]
        identifier = json.loads(messages[-1]["content"])["candidates"][0]["id"]
        if "keep_ids" in messages[0]["content"]:
            payload = {"keep_ids": [identifier]}
        else:
            payload = {
                "executive_summary": "更新涵盖一个具体发布。采用前可以复核兼容性。",
                "items": [
                    {
                        "id": identifier,
                        "title_zh": "一手发布更新",
                        "summary_zh": "采用前请核对版本。"
                        if accepted
                        else "官方站点首次观察到该页面。",
                        "why_it_matters": "维护者需要核对兼容性。",
                        "scores": {
                            "novelty": 90,
                            "utility": 88,
                            "authority": 95,
                            "value": 60,
                            "safety": 75,
                        },
                    }
                ],
            }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload)}}]},
        )

    @contextmanager
    def llm(_enabled):
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            yield LLM(client, "https://llm.example.org/v1", "fixture", "deepseek-v4.1-flash-1017")

    monkeypatch.setattr(publisher, "configured_llm", llm)
    publisher.publish([config], database, root, use_llm=True)
    failed = json.loads((root / "pipeline.json").read_bytes())
    assert failed["stage_two"] == {
        "candidates": 1,
        "evaluated": 0,
        "model": "deepseek-v4.1-flash-1017",
        "status": "fallback",
    }
    accepted = True
    publisher.publish([config], database, root, use_llm=True)
    retried = json.loads((root / "pipeline.json").read_bytes())
    assert retried["stage_two"]["status"] == "completed"
    assert retried["stage_two"]["evaluated"] == 1
    assert retried["snapshot_id"] != failed["snapshot_id"]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(502),
        httpx.Response(
            200, json={"choices": [{"message": {"content": '{"keep_ids":["unknown"]}'}}]}
        ),
    ],
)
def test_llm_failure_has_same_deterministic_output_as_zero_key(response):
    from frontier_pulse.pipeline.digest import Candidate, score_candidates
    from frontier_pulse.pipeline.llm import LLM
    from frontier_pulse.publication.schema import Evidence

    p = load_config().preferences
    evidence = Evidence(
        source_id="paseo_repo",
        source_url="https://github.com/getpaseo/paseo",
        observed_at="2026-11-28T00:00:00Z",
        published_at=None,
        external_id=None,
        kind="primary",
    )
    rows = [
        Candidate(
            id="release",
            module="ecosystem",
            title="Engine release",
            summary="",
            evidence=(evidence,),
        ),
        Candidate(
            id="buzz",
            module="ecosystem",
            title="Community buzz",
            summary="",
            evidence=(evidence.model_copy(update={"kind": "discovery"}),),
        ),
    ]
    baseline = score_candidates(rows, p)
    with httpx.Client(transport=httpx.MockTransport(lambda request: response)) as client:
        fallback = score_candidates(
            rows, p, LLM(client, "https://llm.example.org/v1", "fixture", "large")
        )
    assert fallback == baseline
    assert baseline.mode == "deterministic_fallback"
    assert [i["id"] for i in baseline.items] == ["release"]


def test_alerts_require_comparable_history_and_point_to_selected_items(tmp_path):
    from frontier_pulse.pipeline.publish import publish

    config = load_config()
    db, root = tmp_path / "state.db", tmp_path / "out"
    seed_batch(db, config, NOW, ok=True)
    publish([config], db, root)
    assert json.loads((root / "digest/latest.json").read_bytes())["alerts"] == []
    seed_batch(db, config, NOW + timedelta(days=7), ok=True, challenger=8)
    publish([config], db, root)
    digest = json.loads((root / "digest/latest.json").read_bytes())
    assert {a["kind"] for a in digest["alerts"]} == {
        "new_leader",
        "value_breakthrough",
        "rising_extension",
    }
    assert {a["digest_item_id"] for a in digest["alerts"]} <= {i["id"] for i in digest["items"]}
    assert all(
        a["baseline"] and any(e["kind"] == "primary" for e in a["evidence"])
        for a in digest["alerts"]
    )


def test_seven_day_window_accepts_cron_jitter_and_rejects_out_of_bounds_baselines(tmp_path):
    from frontier_pulse.pipeline.publish import publish, validate_publish

    config = load_config()
    db, root = tmp_path / "state.db", tmp_path / "out"
    seed_batch(db, config, NOW, ok=True)
    seed_batch(db, config, NOW + timedelta(days=7, hours=2), ok=True, challenger=8)
    publish([config], db, root)
    validate_publish(root)
    groups = json.loads((root / "extensions/latest.json").read_bytes())["ranking_groups"]
    assert any(group["kind"] == "rising" for group in groups)
    digest = json.loads((root / "digest/latest.json").read_bytes())
    assert any(alert["kind"] == "rising_extension" for alert in digest["alerts"])

    db_early, root_early = tmp_path / "early.db", tmp_path / "out_early"
    seed_batch(db_early, config, NOW, ok=True)
    seed_batch(db_early, config, NOW + timedelta(days=5, hours=12), ok=True, challenger=8)
    publish([config], db_early, root_early)
    early_groups = json.loads((root_early / "extensions/latest.json").read_bytes())[
        "ranking_groups"
    ]
    assert all(group["kind"] != "rising" for group in early_groups)


def test_stage_two_accepts_non_http_custom_scheme_literals():
    from frontier_pulse.pipeline.digest import Candidate, score_candidates
    from frontier_pulse.pipeline.llm import LLM
    from frontier_pulse.publication.schema import (
        DigestEvolution,
        DigestMilestoneRef,
        Evidence,
    )

    prior = DigestMilestoneRef(
        date="2026-12-09",
        snapshot_id="pulse-prev",
        item_id="item-prev",
        title="opencode v2.5.0",
        summary="共享远程 MCP 连接池。",
    )
    candidate = Candidate(
        id="opencode-v270",
        module="ecosystem",
        title="v2.7.0",
        summary='Scripts can call fetch("opencode:///api/...") with opencode_api permission.',
        change="release",
        evidence=(
            Evidence(
                source_id="opencode_repo",
                source_url="https://github.com/anomalyco/opencode/releases/tag/v2.7.0",
                observed_at="2026-12-30T07:58:50Z",
                published_at="2026-12-29T08:51:22Z",
                external_id="v2.7.0",
                kind="primary",
            ),
        ),
        evolution=DigestEvolution(
            subject_key="repo.anomalyco-opencode",
            subject_label="OpenCode",
            stage="capability_update",
            stage_label="能力演进",
            previous=prior,
            recent_milestones=[prior],
            history_count=2,
        ),
    )

    def make_responder(summary_zh: str):
        def respond(request):
            messages = json.loads(request.content)["messages"]
            if "keep_ids" in messages[0]["content"]:
                payload = {"keep_ids": ["opencode-v270"]}
            else:
                payload = {
                    "executive_summary": "OpenCode 更新了脚本权限模型。团队需核对白名单路由范围。",
                    "items": [
                        {
                            "id": "opencode-v270",
                            "title_zh": "OpenCode v2.7.0 新增 opencode:///api 路由权限",
                            "summary_zh": summary_zh,
                            "why_it_matters": (
                                "本地脚本调用 opencode:///api 前需核对 opencode_api 授权。"
                            ),
                            "delta_note": "相较 v2.5.0 新增 opencode:///api 本地路由白名单调用",
                            "scores": dict.fromkeys(
                                ("novelty", "utility", "authority", "value", "safety"), 80
                            ),
                        }
                    ],
                }
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(payload)}}]}
            )

        return respond

    prefs = load_config().preferences
    with httpx.Client(
        transport=httpx.MockTransport(
            make_responder('支持在脚本中通过 fetch("opencode:///api/...") 调用白名单接口。')
        )
    ) as client:
        accepted = score_candidates(
            [candidate], prefs, LLM(client, "https://llm.example.org/v1", "fixture", "large")
        )
    assert accepted.mode == "llm_two_stage"
    assert "opencode:///api/..." in accepted.items[0]["summary_zh"]
    assert "opencode:///api" in accepted.items[0]["evolution"]["delta_note"]

    with httpx.Client(
        transport=httpx.MockTransport(
            make_responder("详情请访问 https://example.org/docs 查看说明。")
        )
    ) as client:
        rejected = score_candidates(
            [candidate], prefs, LLM(client, "https://llm.example.org/v1", "fixture", "large")
        )
    assert rejected.mode == "deterministic_fallback"


def test_first_benchmark_observation_does_not_fill_digest_with_one_source(tmp_path):
    from frontier_pulse.pipeline.digest_candidates import build_candidates
    from frontier_pulse.pipeline.publish import publish

    config = load_config()
    db, root = tmp_path / "state.db", tmp_path / "out"
    seed_batch(db, config, NOW, ok=True)
    publish([config], db, root)
    benchmark = json.loads((root / "benchmarks/latest.json").read_bytes())
    board = benchmark["cohorts"][0]
    benchmark["cohorts"].append({**board, "id": "same-board-another-setting"})
    candidates, alerts = build_candidates(
        {
            "benchmarks": benchmark,
            "extensions": {"extensions": [], "ranking_groups": []},
            "ecosystem": {"tools": [], "events": []},
        },
        {"cohorts": []},
        set(),
        {"livebench"},
        NOW,
    )
    assert len(candidates) == 1
    assert alerts == []


def test_same_day_rerun_falls_back_to_current_snapshot_candidates(tmp_path):
    from frontier_pulse.pipeline.digest_candidates import build_candidates
    from frontier_pulse.pipeline.publish import publish

    config = load_config()
    db, root = tmp_path / "state.db", tmp_path / "out"
    seed_batch(db, config, NOW, ok=True)
    publish([config], db, root)
    benchmark = json.loads((root / "benchmarks/latest.json").read_bytes())
    extensions = json.loads((root / "extensions/latest.json").read_bytes())
    ecosystem = json.loads((root / "ecosystem/latest.json").read_bytes())
    seen_ids = {event["id"] for event in ecosystem["events"]}
    candidates, alerts = build_candidates(
        {
            "benchmarks": benchmark,
            "extensions": extensions,
            "ecosystem": ecosystem,
        },
        benchmark,
        seen_ids,
        {"livebench", "anthropic_sitemap", "claude_code_repo"},
        NOW,
    )
    assert len(candidates) >= 1
    assert alerts == []


def test_same_day_rerun_preserves_existing_digest_when_delta_is_filtered_out(
    tmp_path,
    monkeypatch,
):
    from frontier_pulse.pipeline import publish as publish_module
    from frontier_pulse.pipeline.publish import publish
    from frontier_pulse.publication.validate import check_archive, read_file

    config = load_config()
    db, root = tmp_path / "state.db", tmp_path / "out"
    seed_batch(db, config, NOW, ok=True)
    publish([config], db, root)
    first = json.loads((root / "digest/latest.json").read_bytes())
    assert len(first["items"]) >= 1

    later = NOW + timedelta(hours=1)
    seed_batch(db, config, later, ok=True)
    monkeypatch.setattr(
        publish_module,
        "_score_digest_candidates",
        lambda *args, **kwargs: {
            "mode": "jev_stage1",
            "items": [],
            "model": "jev-latest",
            "decision_stats": {
                "evaluated": 1,
                "irrelevant": 1,
                "injection_blocked": 0,
                "fallback": 0,
                "stage2_candidates": 0,
                "stage2_evaluated": 0,
            },
        },
    )
    publish([config], db, root)
    second = json.loads((root / "digest/latest.json").read_bytes())
    assert [row["id"] for row in second["items"]] == [row["id"] for row in first["items"]]
    assert second["analysis_mode"] == first["analysis_mode"]
    check_archive(lambda path: read_file(root, path))


@pytest.mark.parametrize(
    "retained_count,replacement_count,rerun_llm",
    [(4, 3, True), (4, 6, True), (4, 3, False), (0, 3, True)],
)
def test_same_day_rerun_refills_clipped_digest_with_current_news(
    tmp_path, monkeypatch, retained_count, replacement_count, rerun_llm
):
    from contextlib import contextmanager, nullcontext

    from frontier_pulse.collectors.ecosystem.models import Signal, SourceResult
    from frontier_pulse.pipeline import publish as publisher
    from frontier_pulse.pipeline.llm import LLM
    from frontier_pulse.public_data import utc_time
    from frontier_pulse.publication.schema import Evidence
    from frontier_pulse.storage.ecosystem_store import EcosystemStore

    config = load_config()
    config = config.model_copy(
        update={"preferences": config.preferences.model_copy(update={"daily_limit": 10})}
    )
    db, root = tmp_path / "state.db", tmp_path / "out"
    store = EcosystemStore(db)
    source = "hacker_news_algolia"
    retired = {f"Inference runtime legacy release {i}" for i in range(10 - retained_count)}
    retained = {f"Streaming SDK release {i}" for i in range(retained_count)}
    replacements = {f"Parallel tool-calling API release {i}" for i in range(replacement_count)}

    def seed(at, titles):
        seed_batch(db, config, at, ok=True)
        signals = []
        for title in sorted(titles):
            url = f"https://research.example.org/news/{title.lower().replace(' ', '-')}"
            signals.append(
                Signal(
                    url=url,
                    tool_url="https://research.example.org/",
                    name="Inference research",
                    title=title,
                    summary="Adds parallel inference and structured tool responses.",
                    event_kind="capability",
                    evidence=Evidence(
                        source_id=source,
                        source_url=url,
                        observed_at=utc_time(at),
                        published_at=utc_time(NOW),
                        external_id=url,
                        kind="primary",
                    ),
                )
            )
        store.save(
            config.domain,
            at,
            [SourceResult(source_id=source, observed_at=at, signals=tuple(signals))],
        )

    wanted = retained | retired
    lead = "旧版简报收录了推理引擎更新。开发者可以查看各项发布记录。"
    calls = []

    def respond(request):
        payload = json.loads(request.content)
        rows = json.loads(payload["messages"][-1]["content"])["candidates"]
        assert all(row["change"] != "observation" for row in rows)
        calls.append(payload["model"])
        if payload["model"] == "filter":
            result = {"keep_ids": [row["id"] for row in rows if row["title"] in wanted]}
        else:
            result = {
                "executive_summary": lead,
                "items": [
                    {
                        "id": row["id"],
                        "title_zh": "推理接口更新",
                        "summary_zh": "接口支持并行推理和结构化输出。",
                        "why_it_matters": "开发者可以并行运行工具。",
                        "scores": dict.fromkeys(
                            ("novelty", "utility", "authority", "value", "safety"), 80
                        ),
                    }
                    for row in rows
                ],
            }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})

    @contextmanager
    def llm(enabled):
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            yield (
                LLM(client, "https://llm.example.org/v1", "fixture", "editor", "filter")
                if enabled
                else None
            )

    monkeypatch.setattr(publisher, "configured_llm", llm)
    monkeypatch.setattr(publisher, "configured_jev", nullcontext)
    seed(NOW, wanted | replacements)
    publisher.publish([config], db, root, use_llm=True)
    before = json.loads((root / "digest/latest.json").read_bytes())
    assert {row["title"] for row in before["items"]} == wanted
    assert before["executive_summary"] == lead

    wanted = retained | replacements
    lead = "本期收录了工具调用接口更新。开发者可以测试并行推理。"
    seed(NOW + timedelta(hours=1), wanted)
    publisher.publish([config], db, root, use_llm=rerun_llm)
    after = json.loads((root / "digest/latest.json").read_bytes())
    expected = wanted if rerun_llm else wanted | {"Public simulation engine"}
    assert {row["title"] for row in after["items"]} == expected
    if rerun_llm:
        assert after["executive_summary"] == lead
    else:
        assert after["items"][0]["title"] in after["executive_summary"]
    assert [row["rank"] for row in after["items"]] == list(range(1, len(expected) + 1))

    seed(NOW + timedelta(hours=2), wanted)
    publisher.publish([config], db, root, use_llm=rerun_llm)
    unchanged = json.loads((root / "digest/latest.json").read_bytes())
    assert unchanged["items"] == after["items"]
    assert unchanged["executive_summary"] == after["executive_summary"]
    assert calls == ["filter", "editor"] * (2 if rerun_llm else 1)


def test_new_day_falls_back_to_snapshot_candidates_when_delta_is_filtered_out(
    tmp_path,
    monkeypatch,
):
    from frontier_pulse.pipeline import publish as publish_module
    from frontier_pulse.pipeline.digest_candidates import fallback_snapshot_candidates
    from frontier_pulse.pipeline.publish import publish
    from frontier_pulse.publication.validate import check_archive, read_file

    config = load_config()
    db, root = tmp_path / "state.db", tmp_path / "out"
    seed_batch(db, config, NOW, ok=True)
    publish([config], db, root)

    next_day = NOW + timedelta(days=1)
    seed_batch(db, config, next_day, ok=True, challenger=1)
    real_score = publish_module._score_digest_candidates
    calls = []

    def one_delta(contents, previous_benchmarks, previous_event_ids, sources, at, *, fallback=True):
        observation = fallback_snapshot_candidates(contents, sources, at)[0]
        return [observation.model_copy(update={"change": "new_leader"})], []

    def score_once_empty(cfg, at, candidates, stores, llm, decision):
        calls.append(len(candidates))
        if len(calls) == 1:
            return {"mode": "jev_stage1", "items": [], "model": "jev-latest"}
        return real_score(cfg, at, candidates, stores, llm, decision)

    monkeypatch.setattr(publish_module, "build_candidates", one_delta)
    monkeypatch.setattr(publish_module, "_score_digest_candidates", score_once_empty)
    publish([config], db, root)
    second = json.loads((root / "digest/latest.json").read_bytes())
    assert calls[0] == 1
    assert len(calls) == 2
    assert calls[1] >= 1
    assert len(second["items"]) >= 1
    check_archive(lambda path: read_file(root, path))


def test_same_day_rerun_merges_small_delta_without_shrinking_digest(
    tmp_path,
    monkeypatch,
):
    from frontier_pulse.pipeline import publish as publish_module
    from frontier_pulse.pipeline.digest_candidates import fallback_snapshot_candidates
    from frontier_pulse.pipeline.publish import publish
    from frontier_pulse.publication.validate import check_archive, read_file

    config = load_config()
    db, root = tmp_path / "state.db", tmp_path / "out"
    seed_batch(db, config, NOW, ok=True)
    publish([config], db, root)
    first = json.loads((root / "digest/latest.json").read_bytes())
    assert len(first["items"]) >= 2

    later = NOW + timedelta(hours=2)
    seed_batch(db, config, later, ok=True)

    def one_new_delta(
        contents, previous_benchmarks, previous_event_ids, sources, at, *, fallback=True
    ):
        cand = fallback_snapshot_candidates(contents, sources, at)[0]
        return [
            cand.model_copy(
                update={
                    "id": "digest-new-benchmark-leader",
                    "title": "New benchmark leader",
                    "summary": "The leader changed on the same benchmark.",
                    "change": "new_leader",
                }
            )
        ], []

    monkeypatch.setattr(publish_module, "build_candidates", one_new_delta)
    publish([config], db, root)
    second = json.loads((root / "digest/latest.json").read_bytes())
    assert len(second["items"]) >= len(first["items"])
    assert "digest-new-benchmark-leader" in {row["id"] for row in second["items"]}
    assert [row["rank"] for row in second["items"]] == list(range(1, len(second["items"]) + 1))
    check_archive(lambda path: read_file(root, path))
