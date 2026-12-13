"""Tests for flagship model profiles, multi-model failover, batch SQLite/Jev, and MCP caching."""

import json
import time
from hashlib import sha256
from threading import Lock

import httpx
import pytest
from test_m3_publication import NOW, seed_batch

from frontier_pulse.config import load_config
from frontier_pulse.decision import Choice, DecisionService, Noul
from frontier_pulse.mcp_server.local_files import ReadError
from frontier_pulse.mcp_server.snapshots import Snapshots
from frontier_pulse.pipeline.digest import (
    Candidate,
    _normalize_executive_summary,
    evaluate_candidates,
)
from frontier_pulse.pipeline.llm import LLM, configured_llm, extract_json_text
from frontier_pulse.publication.schema import Evidence
from frontier_pulse.storage.decision_cache import DecisionCache
from frontier_pulse.storage.ecosystem_store import EcosystemStore
from frontier_pulse.storage.extensions_store import ExtensionStore
from frontier_pulse.storage.sqlite_store import SQLiteStore


@pytest.mark.parametrize(
    ("base_url", "expected_stage2", "expected_filter"),
    [
        ("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen4-max", "qwen3.8-flash"),
        (
            "https://ws-123.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
            "qwen4-max",
            "qwen3.8-flash",
        ),
        ("https://api.openai.com/v1", "gpt-6.3-astra", "gpt-6.1-terra"),
        ("https://api.anthropic.com/v1", "claude-fable-5-2", "claude-haiku-5-5"),
        (
            "https://generativelanguage.googleapis.com/v1beta/openai",
            "gemini-4-carbon",
            "gemini-4-hydrogen",
        ),
        (
            "https://openrouter.ai/api/v1",
            "anthropic/claude-fable-5.2",
            "google/gemini-4-hydrogen",
        ),
        ("https://api.deepseek.com/v1", "deepseek-v4-pro", "deepseek-flash"),
        ("https://api.moonshot.cn/v1", "kimi-k3.1-pro", "kimi-k2.5"),
        ("https://open.bigmodel.cn/api/paas/v4", "glm-5.4", "glm-5.3-flash"),
        ("https://api.z.ai/api/paas/v4", "glm-5.4", "glm-5.3-flash"),
        ("https://api.minimax.chat/v1", "MiniMax-M4", "MiniMax-M3.1-Flash"),
        ("https://api.minimax.io/v1", "MiniMax-M4", "MiniMax-M3.1-Flash"),
    ],
)
def test_configured_llm_selects_provider_flagship_and_fallbacks(
    monkeypatch, base_url, expected_stage2, expected_filter
):
    monkeypatch.setenv("LLM_API_KEY", "fixture-key")
    monkeypatch.setenv("LLM_BASE_URL", base_url)
    for var in ("LLM_MODEL", "LLM_FILTER_MODEL", "LLM_PRESET", "LLM_FALLBACK_MODELS"):
        monkeypatch.delenv(var, raising=False)

    with configured_llm(True) as llm:
        assert llm is not None
        assert llm.model == expected_stage2
        assert llm.filter_model == expected_filter
        assert expected_stage2 not in llm.fallback_models
        assert len(llm.fallback_models) >= 1
        assert expected_stage2 not in llm.models_for(filter_stage=True)

    monkeypatch.setenv("LLM_PRESET", "fast")
    with configured_llm(True) as fast_llm:
        assert fast_llm is not None
        assert fast_llm.model == expected_filter
        assert expected_filter not in fast_llm.fallback_models
        assert expected_stage2 not in fast_llm.fallback_models
        assert expected_stage2 not in fast_llm.models_for(filter_stage=False)
        assert expected_stage2 not in fast_llm.models_for(filter_stage=True)

    monkeypatch.setenv("LLM_FALLBACK_MODELS", "none")
    with configured_llm(True) as no_fallback:
        assert no_fallback is not None
        assert no_fallback.fallback_models == ()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('{"keep_ids":["a"]}', {"keep_ids": ["a"]}),
        (
            "<think>\nReasoning step 1\n</think>\n```json\n{\"keep_ids\":[\"b\"]}\n```",
            {"keep_ids": ["b"]},
        ),
        ("Here is the JSON:\n{\"keep_ids\":[\"c\"]}\nDone.", {"keep_ids": ["c"]}),
        (
            "```text\nnot-json {draft}\n```\n"
            "Note {x} before fence:\n```json\n{\"keep_ids\":[\"d\"]}\n```",
            {"keep_ids": ["d"]},
        ),
        (
            "[1, 2, 3]\n{\"keep_ids\":[\"e\"]}\n<think>unclosed trailing thought",
            {"keep_ids": ["e"]},
        ),
    ],
)
def test_extract_json_text_handles_thinking_traces_and_code_fences(raw, expected):
    assert json.loads(extract_json_text(raw)) == expected


def test_llm_failover_records_winning_model_and_aborts_on_401(monkeypatch):
    monkeypatch.setattr("frontier_pulse.pipeline.llm.time.sleep", lambda _: None)
    cfg = load_config()
    candidate = Candidate(
        id="cand-1",
        module="ecosystem",
        title="Agent runtime release",
        summary="Adds sandboxed parallel execution",
        change="release",
        evidence=(
            Evidence(
                source_id="paseo_repo",
                source_url="https://github.com/getpaseo/paseo",
                observed_at="2026-11-28T00:00:00Z",
                published_at=None,
                external_id="1",
                kind="primary",
            ),
        ),
    )

    attempted = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        model = body["model"]
        attempted.append(model)
        if model == "filter-fast":
            return httpx.Response(
                200, json={"choices": [{"message": {"content": '{"keep_ids":["cand-1"]}'}}]}
            )
        if model == "flagship-unavailable":
            return httpx.Response(503)
        if model == "flagship-hallucinating":
            bad = {
                "executive_summary": "包含非法链接 https://example.org。第二句。",
                "items": [],
            }
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(bad)}}]}
            )
        assert model == "flagship-backup"
        good = {
            "executive_summary": (
                "<think>draft</think>```json\n"
                + json.dumps(
                    {
                        "executive_summary": (
                            "沙箱运行时新增并行执行；团队可在隔离环境验证吞吐收益。”"
                        ),
                        "items": [
                            {
                                "id": "cand-1",
                                "title_zh": "Agent 运行时新增并行沙箱执行",
                                "summary_zh": (
                                    "新版支持隔离沙箱内的并行任务调度，需核对现有资源配额。"
                                ),
                                "why_it_matters": "多工作区并发任务可在本地先验证隔离边界。",
                                "scores": {
                                    "novelty": 92,
                                    "utility": 88,
                                    "authority": 90,
                                    "value": 80,
                                    "safety": 86,
                                },
                            }
                        ],
                    }
                )
                + "\n```"
            )
        }
        return httpx.Response(
            200, json={"choices": [{"message": {"content": good["executive_summary"]}}]}
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        llm = LLM(
            client,
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "fixture",
            "flagship-unavailable",
            "filter-fast",
            fallback_models=("flagship-hallucinating", "flagship-backup"),
            max_retries=1,
        )
        scored = evaluate_candidates([candidate], cfg.preferences, llm)

    assert scored.mode == "llm_two_stage"
    assert scored.llm_model == "flagship-backup"
    assert scored.executive_summary == "沙箱运行时新增并行执行。团队可在隔离环境验证吞吐收益。"
    assert attempted == [
        "filter-fast",
        "flagship-unavailable",
        "flagship-unavailable",
        "flagship-hallucinating",
        "flagship-backup",
    ]

    auth_calls = []
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda req: (auth_calls.append(json.loads(req.content)["model"]), httpx.Response(401))[
                1
            ]
        )
    ) as client:
        auth_llm = LLM(
            client,
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "bad-key",
            "qwen4-max",
            fallback_models=("qwen3.8-max", "deepseek-v4.1-flash-1017"),
            max_retries=2,
        )
        with pytest.raises(ValueError, match="Upstream HTTP 401"):
            auth_llm.complete("Return JSON", {}, filter_stage=False)
    assert auth_calls == ["qwen4-max"]


def test_dashscope_streams_stage2_reasoning_and_disables_thinking_on_filter_stage():
    stage2_payloads = []

    def respond_sse(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        stage2_payloads.append(body)
        sse = (
            'data: {"choices":[{"delta":{"reasoning_content":"Step 1: analyze facts"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"{\\"ok\\":"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":" true}"}}],"usage":{"total_tokens":42}}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            content=sse.encode("utf-8"),
        )

    with httpx.Client(transport=httpx.MockTransport(respond_sse)) as client:
        llm = LLM(
            client,
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "fixture",
            "qwen4-max",
        )
        content, usage = llm.complete_with_usage("Output JSON", {}, filter_stage=False)
        assert json.loads(content) == {"ok": True}
        assert usage == {"total_tokens": 42}
    assert len(stage2_payloads) == 1
    assert stage2_payloads[0]["stream"] is True
    assert "enable_thinking" not in stage2_payloads[0]

    # Stage 1 filter on DashScope uses fast non-streaming enable_thinking=False with fallback.
    seen_payloads = []

    def respond_filter(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_payloads.append(body)
        if "enable_thinking" in body:
            return httpx.Response(400, json={"error": "third-party model rejects enable_thinking"})
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"ok": true}'}}]}
        )

    with httpx.Client(transport=httpx.MockTransport(respond_filter)) as client:
        filter_llm = LLM(
            client,
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "fixture",
            "qwen4-max",
            "deepseek-v4.1-flash-1017",
        )
        assert json.loads(filter_llm.complete("Output JSON", {}, filter_stage=True)) == {"ok": True}
    assert len(seen_payloads) == 2
    assert seen_payloads[0]["enable_thinking"] is False
    assert "stream" not in seen_payloads[0]
    assert "enable_thinking" not in seen_payloads[1]

    # When reasoning_effort is requested on DashScope Stage 2, retry preserves streaming reasoning.
    effort_payloads = []

    def respond_effort(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        effort_payloads.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"error": "reasoning_effort unsupported"})
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"ok": 2}'}}]}
        )

    with httpx.Client(transport=httpx.MockTransport(respond_effort)) as client:
        effort_llm = LLM(
            client,
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "fixture",
            "glm-5.4",
            reasoning_effort="high",
        )
        assert json.loads(effort_llm.complete("Output JSON", {}, filter_stage=False)) == {"ok": 2}
    assert len(effort_payloads) == 2
    assert effort_payloads[0]["reasoning_effort"] == "high"
    assert effort_payloads[0]["stream"] is True
    assert "enable_thinking" not in effort_payloads[0]
    assert "reasoning_effort" not in effort_payloads[1]
    assert effort_payloads[1]["stream"] is True
    assert "enable_thinking" not in effort_payloads[1]


def test_combined_reasoning_effort_max_tokens_and_json_mode_compat():
    combined_payloads = []

    def combined_respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        combined_payloads.append(body)
        if "reasoning_effort" in body or "max_tokens" in body or "response_format" in body:
            return httpx.Response(400, json={"error": "strict custom gateway"})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "```json\n{\"ok\": 3}\n```"}}]},
        )

    with httpx.Client(transport=httpx.MockTransport(combined_respond)) as client:
        llm = LLM(
            client,
            "https://llm.example.org/v1",
            "fixture",
            "gpt-6.3-astra",
            reasoning_effort="high",
        )
        out = llm.complete("Output JSON", {}, filter_stage=False, max_tokens=256)
        assert json.loads(out) == {"ok": 3}
    assert combined_payloads[0]["reasoning_effort"] == "high"
    assert combined_payloads[0]["max_tokens"] == 256
    assert combined_payloads[-1]["max_completion_tokens"] == 256
    assert "reasoning_effort" not in combined_payloads[-1]
    assert "response_format" not in combined_payloads[-1]


def test_eval_baseline_backend_pins_single_model_and_preserves_http_status_for_circuit_breaker(
    tmp_path,
):
    from frontier_pulse.decision import DecisionError
    from frontier_pulse.pipeline.decision_eval_backends import BaselineBackend

    attempted = []

    def respond(request: httpx.Request) -> httpx.Response:
        attempted.append(json.loads(request.content)["model"])
        return httpx.Response(503)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        llm = LLM(
            client,
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "fixture",
            "qwen4-max",
            "qwen3.8-flash",
            fallback_models=("qwen3.8-max", "deepseek-v4-pro"),
        )
        backend = BaselineBackend(llm, "qwen3.8-flash")
        with pytest.raises(DecisionError, match="Upstream HTTP 503") as err:
            backend.decide({"title": "Sample"}, {"q": Noul("Relevant?")})
        assert err.value.kind == "network"
        assert err.value.status_code == 503
    assert attempted == ["qwen3.8-flash"]

    # Verify DecisionService circuit-breaks immediately on 404 from BaselineBackend.
    calls_404 = 0

    def respond_404(_request: httpx.Request) -> httpx.Response:
        nonlocal calls_404
        calls_404 += 1
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(respond_404)) as client:
        llm_404 = LLM(client, "https://api.openai.com/v1", "fixture", "gpt-6.3-astra")
        svc = DecisionService(
            BaselineBackend(llm_404, "missing-model"),
            DecisionCache(tmp_path / "cb.sqlite3"),
        )
        out = svc.evaluate_many(
            [(f"k{i}", {"title": f"Item {i}"}) for i in range(6)],
            {"q": Noul("Relevant?")},
            "rubric-v1",
            max_workers=1,
        )
    assert calls_404 == 1
    assert svc.stats.failures == 1
    assert svc.stats.unavailable_skips == 5
    assert all(val is None for val in out.values())


def test_review_repositories_handles_mixed_case_slugs_and_missing_readme():
    from frontier_pulse.collectors.ecosystem.models import Signal
    from frontier_pulse.pipeline.ecosystem_intel import (
        Community,
        HotRepository,
        review_repositories,
    )

    cfg = load_config()
    ev = Evidence(
        source_id="github_trending",
        source_url="https://github.com/MiniMax-AI/MFlashKV",
        observed_at="2026-12-12T00:00:00Z",
        published_at=None,
        external_id="1",
        kind="primary",
    )
    sig = Signal(
        url="https://github.com/MiniMax-AI/MFlashKV",
        name="MFlashKV",
        title="MFlashKV",
        summary="Fast KV cache compression engine for LLM serving",
        repository="MiniMax-AI/MFlashKV",
        stars=500,
        stars_delta=120,
        delta_window="day",
        readme=None,
        evidence=ev,
    )
    hot = HotRepository(sig, Community(), "local_runtime_sandbox")

    def respond(request: httpx.Request) -> httpx.Response:
        reply = {
            "items": [
                {
                    "repository": "MiniMax-AI/MFlashKV",
                    "keep": True,
                    "summary_zh": "面向高吞吐推理的 KV 缓存压缩引擎",
                    "verdict": "适合在本地或集群推理工作流中复测显存收益",
                    "why_trending": "ignored",
                    "highlights": ["支持 KV 缓存压缩"],
                    "category_id": "local_runtime_sandbox",
                    "value_score": 91,
                }
            ]
        }
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(reply)}}]}
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        llm = LLM(client, "https://llm.example.org/v1", "fixture", "model-a")
        reviewed = review_repositories([hot], cfg.taxonomy.ecosystem_categories, llm, None)
    assert reviewed["MiniMax-AI/MFlashKV"]["summary_zh"] == "面向高吞吐推理的 KV 缓存压缩引擎"
    assert reviewed["MiniMax-AI/MFlashKV"]["value_score"] == 91


def test_openai_max_completion_tokens_and_large_thinking_payload():
    openai_payloads = []

    def openai_respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        openai_payloads.append(body)
        if "max_completion_tokens" in body:
            return httpx.Response(400, json={"error": "legacy model requires max_tokens"})
        long_thought = "<think>" + ("reasoning " * 8000) + "</think>\n{\"ok\": true}"
        return httpx.Response(
            200, json={"choices": [{"message": {"content": long_thought}}]}
        )

    with httpx.Client(transport=httpx.MockTransport(openai_respond)) as client:
        llm = LLM(client, "https://api.openai.com/v1", "fixture", "gpt-6.3-astra")
        out = llm.complete("Output JSON", {}, filter_stage=False, max_tokens=512)
        assert json.loads(out) == {"ok": True}
    assert len(openai_payloads) == 2
    assert openai_payloads[0]["max_completion_tokens"] == 512
    assert "max_tokens" not in openai_payloads[0]
    assert openai_payloads[1]["max_tokens"] == 512
    assert "max_completion_tokens" not in openai_payloads[1]

    proxy_payloads = []

    def proxy_respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        proxy_payloads.append(body)
        if "max_tokens" in body:
            return httpx.Response(400, json={"error": "use max_completion_tokens"})
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "{\"ok\": 2}"}}]}
        )

    with httpx.Client(transport=httpx.MockTransport(proxy_respond)) as client:
        proxy_llm = LLM(client, "https://llm.example.org/v1", "fixture", "gpt-6.3-astra")
        out2 = proxy_llm.complete("Output JSON", {}, filter_stage=False, max_tokens=256)
        assert json.loads(out2) == {"ok": 2}
    assert len(proxy_payloads) == 2
    assert proxy_payloads[0]["max_tokens"] == 256
    assert proxy_payloads[1]["max_completion_tokens"] == 256


def test_normalize_executive_summary_heals_minor_punctuation_and_rejects_noise():
    assert (
        _normalize_executive_summary("第一句说明技术变化。第二句给出核验建议")
        == "第一句说明技术变化。第二句给出核验建议。"
    )
    assert (
        _normalize_executive_summary("第一句说明变化；第二句指出工程边界")
        == "第一句说明变化。第二句指出工程边界。"
    )
    assert (
        _normalize_executive_summary("第一句。第二句。第三句。第四句补充。")
        == "第一句。第二句。第三句。"
    )
    with pytest.raises(ValueError):
        _normalize_executive_summary("只有短短一句。")


def test_evaluate_many_batches_cache_respects_budget_and_runs_concurrently(tmp_path):
    database = tmp_path / "decisions.sqlite3"
    questions = {
        "risk": Noul("Risk?"),
        "category": Choice("Category", {"coding": "Coding", "other": "Other"}),
    }
    lock = Lock()
    active = 0
    peak_active = 0
    seen_titles = []

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak_active
        title = json.loads(request.content)["state"]["title"]
        with lock:
            active += 1
            peak_active = max(peak_active, active)
            seen_titles.append(title)
        time.sleep(0.03)
        with lock:
            active -= 1
        return httpx.Response(
            200,
            json={
                "answers": {
                    "risk": {"type": "noul", "noul": 0.1},
                    "category": {"type": "choice", "choice": "coding", "confidence": 0.9},
                },
                "usage": {"input_tokens": 100, "output_tokens": 10},
            },
        )

    transport = httpx.MockTransport(respond)
    with httpx.Client(transport=transport) as client:
        from frontier_pulse.decision.jev import JevBackend

        backend = JevBackend(client, "https://api.typesafe.ai", "fixture-key", "jev-latest")
        cold = DecisionService(backend, DecisionCache(database), max_items=4)
        items = [(f"id-{i}", {"title": f"Item {i}"}) for i in range(6)]
        # Add a duplicate state to verify in-flight deduplication.
        items.append(("id-dup", {"title": "Item 0"}))
        out = cold.evaluate_many(items, questions, "rubric-v1", max_workers=4)

        assert peak_active >= 2
        assert cold.stats.calls == 4
        assert cold.stats.budget_skips == 2
        assert cold.stats.hits == 1  # id-dup reused Item 0
        assert all(out[f"id-{i}"] is not None for i in range(4))
        assert out["id-dup"] == out["id-0"]
        assert out["id-4"] is None and out["id-5"] is None

        warm = DecisionService(backend, DecisionCache(database), max_items=0)
        warm_out = warm.evaluate_many(items[:5], questions, "rubric-v1")
        assert warm.stats.calls == 0
        assert warm.stats.hits == 4
        assert warm.stats.budget_skips == 1
        assert warm_out["id-0"] is not None and out["id-0"] is not None
        assert warm_out["id-0"].answers == out["id-0"].answers
        assert warm_out["id-0"].input_tokens == out["id-0"].input_tokens == 100
        assert warm_out["id-4"] is None


def test_read_only_stores_never_create_or_mutate_partial_databases(tmp_path):
    import sqlite3
    from contextlib import closing

    absent = tmp_path / "missing.sqlite3"
    bench_absent = SQLiteStore(absent)
    eco = EcosystemStore(absent)
    ext = ExtensionStore(absent)
    assert bench_absent.latest_time("ai") is None
    assert bench_absent.source_histories("ai", ["swe_bench_verified"], NOW) == ({}, {})
    assert eco.latest_time("ai") is None
    assert eco.observations("ai") == []
    assert eco.source_histories("ai", ["openai_sitemap"], NOW) == ({}, {})
    assert eco.read_evaluations(["k1", "k2"]) == {}
    assert ext.latest() is None
    assert ext.latest_time("ai") is None
    assert ext.source_histories("ai", ["official_mcp_registry"], NOW) == ({}, {})
    assert not absent.exists()

    bench_only = tmp_path / "bench_only.sqlite3"
    with closing(sqlite3.connect(bench_only)) as conn, conn:
        conn.execute("CREATE TABLE dummy (id INTEGER PRIMARY KEY)")
    digest_before = sha256(bench_only.read_bytes()).hexdigest()
    assert SQLiteStore(bench_only).latest_time("ai") is None
    assert EcosystemStore(bench_only).latest_time("ai") is None
    assert ExtensionStore(bench_only).latest_time("ai") is None
    assert sha256(bench_only.read_bytes()).hexdigest() == digest_before


def test_mcp_snapshots_cache_hits_and_detects_in_place_corruption(tmp_path):
    config = load_config()
    db, published = tmp_path / "radar.db", tmp_path / "published"
    seed_batch(db, config, NOW, ok=True)
    from frontier_pulse.pipeline.publish import publish

    publish([config], db, published)
    snapshots = Snapshots(published)
    manifest = snapshots.manifest()
    entry = snapshots.domain(manifest, "ai")
    first = snapshots.module(entry, "benchmarks")
    # Mutating caller copy must not poison cached snapshot.
    first["cohorts"].clear()
    second = snapshots.module(entry, "benchmarks")
    assert len(second["cohorts"]) >= 1

    # Corrupting the underlying snapshot file on disk must immediately invalidate the cache.
    bench_path = published / entry["modules"]["benchmarks"]["path"]
    bench_path.write_text("{broken json", encoding="utf-8")
    with pytest.raises(ReadError) as err:
        snapshots.module(entry, "benchmarks")
    assert err.value.code == "invalid_json"


def test_parallel_extension_collection_fetches_skills_audits_once():
    from test_extension_collectors import SOURCE_IDS, _public_catalog

    from frontier_pulse.collectors.extensions import collect_extensions

    audit_calls = 0
    lock = Lock()

    def counting_handler(request: httpx.Request) -> httpx.Response:
        nonlocal audit_calls
        if request.url.host == "www.skills.sh" and request.url.path == "/audits":
            with lock:
                audit_calls += 1
        return _public_catalog(request)

    results = collect_extensions(
        load_config(),
        SOURCE_IDS,
        transport=httpx.MockTransport(counting_handler),
        observed_at=NOW,
    )
    assert tuple(row.source_id for row in results) == SOURCE_IDS
    assert all(row.status == "ok" for row in results)
    assert audit_calls == 1


def test_smol_ai_news_supports_redesigned_news_issue_articles():
    from frontier_pulse.collectors.ecosystem.discovery import collect_discovery

    cfg = load_config()
    source = next(row for row in cfg.sources.sources if row.id == "smol_ai_news")
    edition = "https://latent.space/p/ainews-template-substack-style-c0d3c3f9f64c1b07"

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "news.smol.ai":
            return httpx.Response(302, headers={"location": "https://latent.space/news/"})
        if str(request.url) == "https://latent.space/news/":
            return httpx.Response(
                200,
                text=(
                    '<article class="news-issue">'
                    '<time datetime="2026-11-28T04:30:34.000Z">Nov 28</time>'
                    '<div class="issue-copy"><h2>'
                    '<a href="/p/ainews-template-substack-style-c0d3c3f9f64c1b07/">'
                    "GPT-6.3 Astra release notes and benchmarks</a></h2></div>"
                    '<div class="post-meta"><span>40 min read</span></div>'
                    "</article>"
                ),
            )
        if str(request.url) == edition:
            return httpx.Response(
                200,
                text='<main><a href="https://github.com/MiniMax-AI/MFlashKV">MFlashKV</a></main>',
            )
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(respond), follow_redirects=True) as client:
        rows = collect_discovery(source, NOW, client, [], frozenset())

    assert any(
        row.url == edition and row.evidence.published_at == "2026-11-28T04:30:34Z"
        for row in rows
    )
    assert any(row.repository == "minimax-ai/mflashkv" for row in rows)


def test_terminal_bench_parses_top_level_flight_records_and_chunk_refs():
    from frontier_pulse.collectors.benchmarks.adapters import terminal_bench

    class StaticFetch:
        def __init__(self, html: str) -> None:
            self._html = html

        def get(self, url: str):
            return httpx.Response(200, text=self._html, request=httpx.Request("GET", url))

    leaderboard_obj = {
        "id": "947c0b13-1d0f-43e0-bd7b-7e5d8c16187a",
        "name": "4-1-0",
        "title": "Terminal-Bench 4.1",
    }
    row_obj = {
        "id": "9ab09ca7",
        "leaderboard_id": "947c0b13-1d0f-43e0-bd7b-7e5d8c16187a",
        "rank": 1,
        "status": "display",
        "metadata": {
            "date": "2026-11-17",
            "agent_display": {"label": "GitHub Copilot"},
            "model_display": {"label": "Copilot Fusion"},
            "reasoning_effort": "max",
        },
        "metrics": {
            "accuracy": 71.21,
            "n_trials": 330,
            "total_cost_usd": 1980.0,
            "total_tokens": 11000,
            "output_tokens": 1000,
            "cached_input_tokens": 9000,
            "avg_trial_duration_sec": 4233.6,
        },
    }
    direct_flight = (
        f"28:{json.dumps({'leaderboard': leaderboard_obj, 'rows': [row_obj]})}\n"
    )
    direct_html = (
        f"<script>self.__next_f.push({json.dumps([1, direct_flight])})</script>"
    )
    board = terminal_bench(StaticFetch(direct_html), "https://www.tbench.ai/")
    assert board.version == "4.1.0"
    assert len(board.rows) == 1
    assert board.rows[0].model_name == "Copilot Fusion"
    assert board.rows[0].harness_name == "GitHub Copilot"
    assert board.rows[0].score == 71.21

    # Also verify Flight chunk reference resolution for chained/nested row and display refs.
    nested_row = {
        **row_obj,
        "metadata": {
            **row_obj["metadata"],
            "agent_display": "$31",
            "model_display": "$L32",
        },
    }
    ref_flight = (
        f"28:{json.dumps({'leaderboard': leaderboard_obj, 'rows': '$29'})}\n"
        f"29:{json.dumps(['$30'])}\n"
        f"30:{json.dumps(nested_row)}\n"
        f"31:{json.dumps({'label': 'GitHub Copilot'})}\n"
        f"32:{json.dumps({'label': 'Copilot Fusion'})}\n"
    )
    ref_html = f"<script>self.__next_f.push({json.dumps([1, ref_flight])})</script>"
    ref_board = terminal_bench(StaticFetch(ref_html), "https://www.tbench.ai/")
    assert ref_board.version == "4.1.0"
    assert len(ref_board.rows) == 1
    assert ref_board.rows[0].model_name == "Copilot Fusion"
    assert ref_board.rows[0].harness_name == "GitHub Copilot"


def test_windows_extended_path_sqlite_ro_uri_works_across_all_read_only_call_sites(tmp_path):
    import os
    from pathlib import Path

    from frontier_pulse.pipeline.decision_corpus import sqlite_corpus
    from frontier_pulse.storage import sqlite_ro_uri
    from frontier_pulse.storage.state_archive import archive_state, validate_state

    config = load_config()
    db = tmp_path / "extended.sqlite3"
    seed_batch(db, config, NOW, ok=True)
    cache = DecisionCache(db)
    questions = {"q": Noul("Relevant?")}
    from frontier_pulse.decision.models import DecisionResult, NoulAnswer

    cache.save(
        "0" * 64,
        "jev-latest",
        "m3-stage-one-v2",
        questions,
        DecisionResult({"q": NoulAnswer(0.8)}, 10, 0),
        0.0001,
    )

    uri_plain = sqlite_ro_uri(db)
    assert uri_plain.endswith("?mode=ro")
    assert "%3F" not in uri_plain.split("?")[0]

    extended = Path("\\\\?\\" + str(db.resolve())) if os.name == "nt" else db
    uri_ext = sqlite_ro_uri(extended)
    assert uri_ext.endswith("?mode=ro")
    assert "%3F" not in uri_ext.split("?")[0]

    assert SQLiteStore(extended).latest_time("ai") == NOW
    assert EcosystemStore(extended).latest_time("ai") == NOW
    assert ExtensionStore(extended).latest_time("ai") == NOW
    assert DecisionCache(extended).read_raw_many(["0" * 64]) != {}
    assert len(sqlite_corpus(extended, config)[0]) >= 1
    archived = tmp_path / "archived.sqlite3"
    archive_state(extended, archived)
    validate_state(Path("\\\\?\\" + str(archived.resolve())) if os.name == "nt" else archived)


def test_llm_circuit_breaker_compat_memory_anthropic_zhipu_and_primary_validator_retry():
    # 1. Anthropic omits json_object on the first try.
    anthropic_payloads = []

    def anthropic_respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        anthropic_payloads.append(body)
        if "response_format" in body:
            return httpx.Response(400)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"ok": "anthropic"}'}}]}
        )

    with httpx.Client(transport=httpx.MockTransport(anthropic_respond)) as client:
        ant = LLM(client, "https://api.anthropic.com/v1", "fixture", "claude-fable-5-2")
        assert json.loads(ant.complete("JSON", {}, filter_stage=False)) == {"ok": "anthropic"}
    assert len(anthropic_payloads) == 1
    assert "response_format" not in anthropic_payloads[0]

    # 2. Zhipu (open.bigmodel.cn & api.z.ai) never forces enable_thinking=False and remembers
    # working compat variant across calls when reasoning_effort is unsupported.
    zhipu_payloads = []

    def zhipu_respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        zhipu_payloads.append(body)
        if "enable_thinking" in body or "reasoning_effort" in body:
            return httpx.Response(400)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"ok": "zhipu"}'}}]}
        )

    with httpx.Client(transport=httpx.MockTransport(zhipu_respond)) as client:
        zhipu = LLM(
            client,
            "https://open.bigmodel.cn/api/paas/v4",
            "fixture",
            "glm-5.4",
            reasoning_effort="high",
        )
        assert json.loads(zhipu.complete("JSON", {}, filter_stage=False)) == {"ok": "zhipu"}
        assert json.loads(zhipu.complete("JSON", {}, filter_stage=False)) == {"ok": "zhipu"}
    assert len(zhipu_payloads) == 3  # 2 on first call (effort -> stripped), 1 on second call!
    assert all("enable_thinking" not in p for p in zhipu_payloads)

    # 3. Cross-call circuit breaker on 404/403 and primary flagship retry on validator ValueError.
    call_log = []
    primary_attempts = 0

    def cb_respond(request: httpx.Request) -> httpx.Response:
        nonlocal primary_attempts
        model = json.loads(request.content)["model"]
        call_log.append(model)
        if model == "flagship-404":
            return httpx.Response(404)
        assert model == "flagship-backup"
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"valid": true}'}}]}
        )

    with httpx.Client(transport=httpx.MockTransport(cb_respond)) as client:
        cb_llm = LLM(
            client,
            "https://api.openai.com/v1",
            "fixture",
            "flagship-404",
            fallback_models=("flagship-backup",),
            max_retries=2,
        )
        assert cb_llm.complete_detailed("JSON", {}, filter_stage=False).model == "flagship-backup"
        # Second call must skip flagship-404 completely via cross-call circuit breaker!
        assert cb_llm.complete_detailed("JSON", {}, filter_stage=False).model == "flagship-backup"
    assert call_log == ["flagship-404", "flagship-backup", "flagship-backup"]

    def retry_respond(_request: httpx.Request) -> httpx.Response:
        nonlocal primary_attempts
        primary_attempts += 1
        payload = '{"bad": 1}' if primary_attempts == 1 else '{"good": 2}'
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    def strict_validator(raw: str) -> int:
        parsed = json.loads(raw)
        if "good" not in parsed:
            raise ValueError("missing good field")
        return parsed["good"]

    with httpx.Client(transport=httpx.MockTransport(retry_respond)) as client:
        retry_llm = LLM(
            client,
            "https://api.openai.com/v1",
            "fixture",
            "gpt-6.3-astra",
            fallback_models=("gpt-6.2-astra",),
            max_retries=2,
        )
        res = retry_llm.complete_detailed(
            "JSON", {}, filter_stage=False, validator=strict_validator
        )
    assert res.model == "gpt-6.3-astra"
    assert res.parsed == 2
    assert primary_attempts == 2


def test_review_repositories_handles_duplicate_slugs_validates_batches_and_isolates_effort_cache(
    tmp_path,
):
    from frontier_pulse.collectors.ecosystem.models import Signal
    from frontier_pulse.pipeline.ecosystem_intel import (
        Community,
        HotRepository,
        review_repositories,
    )

    cfg = load_config()
    store = EcosystemStore(tmp_path / "eco_intel.sqlite3")
    repos = []
    for idx in range(3):
        slug = f"org/repo-{idx}"
        ev = Evidence(
            source_id="github_trending",
            source_url=f"https://github.com/{slug}",
            observed_at="2026-12-12T00:00:00Z",
            published_at=None,
            external_id=str(idx),
            kind="primary",
        )
        sig = Signal(
            url=f"https://github.com/{slug}",
            name=f"repo-{idx}",
            title=f"repo-{idx}",
            summary=f"Agent framework {idx} for sandboxed execution",
            repository=slug,
            stars=800 + idx * 100,
            stars_delta=150,
            delta_window="day",
            readme="# Overview\nSupports parallel tool execution and local sandboxing.",
            evidence=ev,
        )
        repos.append(HotRepository(sig, Community(), "coding_agents"))

    models_called = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        model = body["model"]
        models_called.append(model)
        if model == "broken-primary":
            # Invalid batch reply (missing repos / invalid category) -> must fail over!
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {"items": [{"repository": "org/repo-0", "keep": "not-bool"}]}
                                )
                            }
                        }
                    ]
                },
            )
        # Backup model emits a duplicate first item before the 3rd valid item (4 items total).
        valid_items = [
            {
                "repository": f"org/repo-{i}",
                "keep": True,
                "summary_zh": f"核实说明 {i}",
                "verdict": "可在隔离环境复测。",
                "why_trending": "ignored",
                "highlights": ["支持并行沙箱执行"],
                "category_id": "coding_agents",
                "value_score": 88,
            }
            for i in range(3)
        ]
        reply = {"items": [valid_items[0], *valid_items]}
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(reply)}}]}
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        llm = LLM(
            client,
            "https://llm.example.org/v1",
            "fixture",
            "broken-primary",
            fallback_models=("working-backup",),
            max_retries=0,
        )
        reviewed = review_repositories(repos, cfg.taxonomy.ecosystem_categories, llm, store)
        assert [reviewed[f"org/repo-{i}"]["summary_zh"] for i in range(3)] == [
            "核实说明 0",
            "核实说明 1",
            "核实说明 2",
        ]
        assert models_called == ["broken-primary", "working-backup"]

        # Changing reasoning_effort must isolate cache keys rather than colliding with None effort.
        llm_high = LLM(
            client,
            "https://llm.example.org/v1",
            "fixture",
            "working-backup",
            reasoning_effort="high",
            max_retries=0,
        )
        models_called.clear()
        review_repositories(repos, cfg.taxonomy.ecosystem_categories, llm_high, store)
        assert len(models_called) >= 1


def test_archive_state_prunes_expired_observations_legacy_evaluations_and_old_rubrics(tmp_path):
    import sqlite3
    from contextlib import closing
    from datetime import timedelta

    from frontier_pulse.collectors.ecosystem.models import Observation, Signal, SourceResult
    from frontier_pulse.storage.state_archive import archive_state, validate_state

    config = load_config()
    db = tmp_path / "prunable.sqlite3"
    seed_batch(db, config, NOW, ok=True)
    eco = EcosystemStore(db)
    old_time = NOW - timedelta(days=20)
    ev = Evidence(
        source_id="github_trending",
        source_url="https://github.com/acme/old-repo",
        observed_at="2026-11-01T00:00:00Z",
        published_at=None,
        external_id="1",
        kind="primary",
    )
    sig = Signal(
        url="https://github.com/acme/old-repo",
        name="old-repo",
        title="old-repo",
        summary="Old repo",
        repository="acme/old-repo",
        stars=100,
        evidence=ev,
    )
    eco.save(
        "ai",
        old_time,
        (SourceResult(source_id="github_trending", observed_at=old_time, status="ok"),),
        [
            Observation(
                source_id="github_trending",
                identity="acme/old-repo",
                signal=sig,
                first_seen_at=old_time,
                last_seen_at=old_time,
            ),
        ],
    )
    eco.save(
        "ai",
        NOW,
        (SourceResult(source_id="github_trending", observed_at=NOW, status="ok"),),
        [
            Observation(
                source_id="github_trending",
                identity="acme/fresh-repo",
                signal=sig.model_copy(update={"repository": "acme/fresh-repo"}),
                first_seen_at=NOW,
                last_seen_at=NOW,
            ),
        ],
    )
    eco.save_evaluation("jev-evaluation-0123456789abcdef", {"legacy": True})
    eco.save_evaluation("jev-evaluation-v2-current", {"current": True})

    cache = DecisionCache(db)
    q = {"q": Noul("Relevant?")}
    from frontier_pulse.decision.models import DecisionResult, NoulAnswer
    from frontier_pulse.decision.rubrics import DIGEST_RUBRIC

    cache.save(
        "a" * 64,
        "jev-latest",
        "m2-category-v0",
        q,
        DecisionResult({"q": NoulAnswer(0.5)}, 5, 0),
        0.0,
    )
    cache.save(
        "b" * 64,
        "jev-latest",
        DIGEST_RUBRIC,
        q,
        DecisionResult({"q": NoulAnswer(0.9)}, 5, 0),
        0.0,
    )

    out1 = tmp_path / "out1.sqlite3"
    out2 = tmp_path / "out2.sqlite3"
    archive_state(db, out1)
    validate_state(out1)
    archive_state(out1, out2)
    assert out1.read_bytes() == out2.read_bytes()

    with closing(sqlite3.connect(out1)) as conn:
        obs_ids = [
            row[0] for row in conn.execute("SELECT identity FROM ecosystem_observations").fetchall()
        ]
        eval_keys = [
            row[0]
            for row in conn.execute("SELECT evaluation_id FROM digest_evaluations").fetchall()
        ]
        rubrics = [
            row[0] for row in conn.execute("SELECT rubric_version FROM decision_cache").fetchall()
        ]
    assert obs_ids == ["acme/fresh-repo"]
    assert "jev-evaluation-0123456789abcdef" not in eval_keys
    assert "jev-evaluation-v2-current" in eval_keys
    assert rubrics == [DIGEST_RUBRIC]


def test_publish_compacts_large_snapshots_and_prunes_superseded_same_day_batches(tmp_path):
    from datetime import timedelta

    from frontier_pulse.pipeline.publish import publish, validate_publish

    config = load_config()
    db, root = tmp_path / "state.db", tmp_path / "archive"
    seed_batch(db, config, NOW, ok=True)
    first = publish([config], db, root)
    first_id = first["domains"][0]["modules"]["extensions"]["snapshot_id"]
    ext_bytes = (root / "extensions/latest.json").read_bytes()
    # Compact JSON has a single trailing newline and no multi-line indentation bloat.
    assert ext_bytes.endswith(b"\n")
    assert b'\n  "extensions"' not in ext_bytes

    # Same-day later run produces a new snapshot_id and prunes the superseded batch directory
    # unless referenced by preserved digest items.
    later_same_day = NOW + timedelta(hours=3)
    seed_batch(db, config, later_same_day, ok=True)
    second = publish([config], db, root)
    validate_publish(root)
    second_id = second["domains"][0]["modules"]["extensions"]["snapshot_id"]
    assert second_id != first_id

    # Inject an explicitly unreferenced orphan batch directory under the finalized archive date.
    day_dir = root / "snapshots/ai/2026-11-28"
    orphan = day_dir / "pulse-unreferenced-orphan"
    orphan.mkdir(parents=True)
    (orphan / "extensions.json").write_bytes(ext_bytes)

    seed_batch(db, config, later_same_day + timedelta(hours=1), ok=True)
    publish([config], db, root)
    validate_publish(root)
    assert not orphan.exists()


def test_openrouter_jev_accepts_1_14_and_tilde_latest_identifiers(monkeypatch):
    from frontier_pulse.decision import configured_jev
    from frontier_pulse.decision.models import identifier

    assert identifier("typesafe/jev-1.13")
    assert identifier("typesafe/jev-1.14")
    assert identifier("~typesafe/jev-latest")
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-router-key")
    monkeypatch.setenv("JEV_OPENROUTER_MODEL", "~typesafe/jev-latest")
    with configured_jev() as backend:
        assert backend is not None
        assert backend.model == "~typesafe/jev-latest"


def test_decision_eval_cold_run_executes_concurrently_via_evaluate_many(tmp_path):
    from frontier_pulse.decision import DecisionPricing
    from frontier_pulse.decision.models import DecisionResult, parse_result
    from frontier_pulse.pipeline.decision_corpus import DecisionSample
    from frontier_pulse.pipeline.decision_eval import evaluate_backend

    cfg = load_config()
    lock = Lock()
    active = 0
    peak_active = 0

    class ConcurrentBackend:
        model = "jev-latest"

        def decide(self, state: dict, questions) -> DecisionResult:
            nonlocal active, peak_active
            with lock:
                active += 1
                peak_active = max(peak_active, active)
            time.sleep(0.025)
            with lock:
                active -= 1
            first_cat = next(iter(questions["category"].criteria))
            answers = {"category": {"type": "choice", "choice": first_cat, "confidence": 0.9}}
            if "relevance" in questions:
                answers.update(
                    {
                        "relevance": {"type": "noul", "noul": 0.8},
                        "prompt_injection_risk": {"type": "noul", "noul": 0.05},
                        "information_gain": {"type": "score", "score": 3, "confidence": 0.8},
                        "importance": {"type": "score", "score": 3, "confidence": 0.8},
                    }
                )
            return parse_result(
                {"answers": answers, "usage": {"input_tokens": 20, "output_tokens": 0}},
                questions,
            )

    samples = [
        DecisionSample(
            f"ext-{i}",
            "extension",
            {
                "domain": "ai",
                "name": f"Skill {i}",
                "description": f"Tool {i}",
                "publisher": "org",
                "topics": [],
            },
        )
        for i in range(4)
    ] + [
        DecisionSample(
            f"eco-{i}",
            "ecosystem",
            {
                "domain": "ai",
                "title": f"Release {i}",
                "summary": f"Notes {i}",
                "change": "release",
                "primary_sources": [],
            },
        )
        for i in range(4)
    ]
    report = evaluate_backend(
        samples,
        cfg,
        ConcurrentBackend(),
        tmp_path / "eval_cache.sqlite3",
        execution="live",
        origin="live",
        pricing=DecisionPricing(),
    )
    assert peak_active >= 2
    assert report["cold"]["calls"] == 8
    assert report["warm"]["cache_hit_rate"] == 1.0
