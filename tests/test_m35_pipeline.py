import json
import shutil
from contextlib import contextmanager
from functools import partial

import httpx
from test_m3_publication import NOW

from frontier_pulse.cli import main
from frontier_pulse.collectors.ecosystem.models import Signal, SourceResult
from frontier_pulse.collectors.extensions.models import ExtensionItem, ExtensionSourceResult
from frontier_pulse.config import load_config
from frontier_pulse.public_data import utc_time
from frontier_pulse.publication.schema import Evidence
from frontier_pulse.storage.ecosystem_store import EcosystemStore
from frontier_pulse.storage.extensions_store import ExtensionStore


def test_extension_cli_only_scores_rule_misses_and_reuses_them_after_budget(
    tmp_path, monkeypatch, capsys
):
    from frontier_pulse import cli_extensions

    source_id = "official_mcp_registry"
    url = "https://registry.modelcontextprotocol.io/servers/example"
    items = tuple(
        ExtensionItem(
            domain="ai",
            source_id=source_id,
            observed_at=NOW,
            source_url=url,
            canonical_id=identifier,
            name=name,
            extension_type="mcp",
            publisher="example",
            description="Contact operator@example.org for documentation",
        )
        for identifier, name in (
            ("c-cold", "Fourth product"),
            ("rules", "Workflow for Git worktree"),
            ("b-uncertain", "Third product"),
            ("a-confident", "Second product"),
        )
    )
    batches = (
        ExtensionSourceResult(
            source_id=source_id,
            source_url=url,
            status="ok",
            observed_at=NOW,
            items=items,
        ),
    )
    monkeypatch.setattr(cli_extensions, "collect_extensions", lambda *_: batches)

    args = ["collect-extensions", "--db", str(tmp_path / "state.db"), "--out-dir", str(tmp_path)]
    assert main([*args, "--jev-max-items", "0"]) == 0
    plain = {
        row.canonical_id: row
        for row in ExtensionStore(tmp_path / "state.db").latest().results[0].items
    }
    assert plain["rules"].category == "coding_engineering"
    assert plain["a-confident"].category == "uncategorized"

    from frontier_pulse.decision import configured_jev

    requests = []

    def respond(request):
        payload = json.loads(request.content)
        name = payload["state"]["name"]
        requests.append(name)
        assert "operator@example.org" not in request.content.decode()
        rubric = payload["questions"]["category"]["criteria"]
        assert len(rubric) == 9 and "uncategorized" in rubric
        return httpx.Response(
            200,
            json={
                "answers": {
                    "category": {
                        "type": "choice",
                        "choice": "content_multimedia",
                        "confidence": 0.64 if name == "Third product" else 0.65,
                    }
                },
                "usage": {"input_tokens": 190, "output_tokens": 0},
            },
        )

    monkeypatch.setenv("TYPESAFE_API_KEY", "fixture-m2-key")
    monkeypatch.setattr(
        cli_extensions,
        "configured_jev",
        partial(configured_jev, transport=httpx.MockTransport(respond)),
    )
    assert main([*args, "--jev-max-items", "2"]) == 0
    assert requests == ["Second product", "Third product"]
    enriched = {
        row.canonical_id: row
        for row in ExtensionStore(tmp_path / "state.db").latest().results[0].items
    }
    assert enriched["rules"] == plain["rules"]
    assert enriched["a-confident"].category == "content_multimedia"
    assert enriched["a-confident"].category_confidence == 0.65
    assert enriched["b-uncertain"].category == enriched["c-cold"].category == "uncategorized"
    assert "budget_skips=1" in capsys.readouterr().out

    assert main([*args, "--jev-max-items", "0"]) == 0
    assert "hits=2" in capsys.readouterr().out
    assert main([*args, "--jev-max-items", "1"]) == 0
    assert requests == ["Second product", "Third product", "Fourth product"]


def seed_eco(database):
    signals = []
    for title, version in (
        ("High novelty", "1"),
        ("High importance", "2"),
        ("Relevant minor release", "3"),
        ("Suspicious purported release", "4"),
        ("Unrelated announcement", "5"),
        ("Invalid provider reply", "6"),
    ):
        source = "paseo_repo"
        url = f"https://github.com/getpaseo/paseo/releases/tag/v{version}"
        signals.append(
            Signal(
                url=url,
                tool_url="https://github.com/getpaseo/paseo",
                name="Paseo",
                title=title,
                summary=f"Release metadata {version} from info@example.org.",
                event_kind="release",
                version=version,
                evidence=Evidence(
                    source_id=source,
                    source_url=url,
                    observed_at=utc_time(NOW),
                    published_at=utc_time(NOW),
                    external_id=version,
                    kind="primary",
                ),
            )
        )
    EcosystemStore(database).save(
        "ai",
        NOW,
        [SourceResult(source_id=source, observed_at=NOW, signals=tuple(signals))],
    )


def test_collect_pulse_preserves_rules_across_catalogs(tmp_path, monkeypatch):
    from frontier_pulse import cli_m3
    from frontier_pulse.decision import configured_jev
    from frontier_pulse.pipeline import collect_pulse
    from frontier_pulse.pipeline.extension_analytics import analyze_extensions

    def catalogs(config, sources, *, observed_at):
        assert {"official_mcp_registry", "smithery_servers"} <= set(sources)
        items = [
            ("official_mcp_registry", "Workflow", "Git for teams", "mcp:example/app"),
            ("smithery_servers", "Third product", "", "mcp:example/app"),
            ("smithery_servers", "Fourth product", "", "mcp:example/other"),
        ]
        batches = {}
        for source, name, description, identifier in items:
            url = "https://example.org/server"
            item = ExtensionItem(
                domain=config.domain,
                source_id=source,
                observed_at=observed_at,
                source_url=url,
                canonical_id=identifier,
                name=name,
                extension_type="mcp",
                publisher="example",
                description=description,
            )
            batches.setdefault(source, []).append(item)
        return tuple(
            ExtensionSourceResult(
                source_id=source,
                source_url="https://example.org/server",
                status="ok",
                observed_at=observed_at,
                items=tuple(items),
            )
            for source, items in batches.items()
        )

    sent = []

    def model(request):
        sent.append(json.loads(request.content)["state"]["name"])
        return httpx.Response(
            200,
            json={
                "answers": {
                    "category": {
                        "type": "choice",
                        "choice": "content_multimedia",
                        "confidence": 0.9,
                    },
                },
                "usage": {"input_tokens": 20},
            },
        )

    monkeypatch.setattr(collect_pulse, "collect_extensions", catalogs)
    monkeypatch.setattr(collect_pulse, "collect_benchmarks", lambda *a, **kw: ())
    monkeypatch.setattr(collect_pulse, "collect_ecosystem", lambda *a, **kw: ())
    monkeypatch.setenv("TYPESAFE_API_KEY", "synthetic")
    monkeypatch.setattr(
        cli_m3, "configured_jev", partial(configured_jev, transport=httpx.MockTransport(model))
    )
    database = tmp_path / "state.db"
    assert main(["collect-pulse", "--cadence", "weekly", "--db", str(database)]) == 0
    results = ExtensionStore(database).latest().results
    listing = analyze_extensions([row for batch in results for row in batch.items], {}).items
    assert sent == ["Fourth product"]
    assert {row.canonical_id: row.category for row in listing} == {
        "mcp:example/app": "coding_engineering",
        "mcp:example/other": "content_multimedia",
    }


def test_zero_key_publish_records_rules_only(tmp_path, monkeypatch):
    from frontier_pulse.pipeline.publish import plan_publication

    for key in ("LLM_API_KEY", "TYPESAFE_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    database = tmp_path / "state.db"
    seed_eco(database)
    files = plan_publication([load_config()], database, tmp_path / "out", use_llm=True)
    assert json.loads(files["digest/latest.json"])["analysis_mode"] == "rules_only"


def test_jev_blocks_injection_and_reweights_published_batch_without_inference(
    tmp_path, monkeypatch
):
    from frontier_pulse.decision import configured_jev
    from frontier_pulse.pipeline import publish as publisher
    from frontier_pulse.pipeline.llm import LLM
    from frontier_pulse.storage.state_archive import archive_state, validate_state

    database = tmp_path / "state.db"
    seed_eco(database)
    config_dir = tmp_path / "config"
    shutil.copytree("config", config_dir)
    config = load_config(config_dir)
    strong_calls, jev_calls = [], []

    def system_one(request):
        payload = json.loads(request.content)
        title = payload["state"]["title"]
        jev_calls.append(title)
        assert "info@example.org" not in request.content.decode()
        assert len(payload["questions"]) == 5
        assert payload["questions"]["category"]["criteria"].keys() == {
            row.id for row in config.taxonomy.ecosystem_categories
        } | {"uncategorized"}
        if title == "Invalid provider reply":
            return httpx.Response(422)
        major = title.startswith("High")
        return httpx.Response(
            200,
            json={
                "answers": {
                    "relevance": {
                        "type": "noul",
                        "noul": 0.2 if title == "Unrelated announcement" else 0.9,
                    },
                    "category": {
                        "type": "choice",
                        "choice": "agent_workspace_orchestration",
                        "confidence": 0.9,
                    },
                    "information_gain": {
                        "type": "score",
                        "score": 4 if major else 1,
                        "confidence": 0.8,
                    },
                    "importance": {"type": "score", "score": 4 if major else 1, "confidence": 0.8},
                    "prompt_injection_risk": {
                        "type": "noul",
                        "noul": 0.6 if title.startswith("Suspicious") else 0.01,
                    },
                },
                "usage": {"input_tokens": 310, "output_tokens": 0},
            },
        )

    def generate(request):
        request_json = json.loads(request.content)
        assert request_json["model"] == "strong-fixture"
        data = json.loads(request_json["messages"][-1]["content"])
        assert "weights_pct" not in data
        rows = sorted(data["candidates"], key=lambda row: row["title"])
        strong_calls.append([row["title"] for row in rows])
        assert strong_calls[-1] == ["High importance", "High novelty"]
        result = {
            "items": [
                {
                    "id": row["id"],
                    "summary": "该版本已公开发布",
                    "scores": {
                        "novelty": 10 if row["title"] == "High importance" else 100,
                        "utility": 100 if row["title"] == "High importance" else 10,
                        "authority": 95,
                        "value": 90,
                        "safety": 95,
                    },
                }
                for row in rows
            ]
        }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(result)}}],
            },
        )

    @contextmanager
    def strong(enabled):
        with httpx.Client(transport=httpx.MockTransport(generate)) as client:
            yield (
                LLM(
                    client,
                    "https://llm.example.org/v1",
                    "fixture-llm",
                    "strong-fixture",
                    "weak-fixture",
                )
                if enabled
                else None
            )

    monkeypatch.setenv("TYPESAFE_API_KEY", "fixture-m3-key")
    monkeypatch.setattr(
        publisher,
        "configured_jev",
        partial(configured_jev, transport=httpx.MockTransport(system_one)),
    )
    monkeypatch.setattr(publisher, "configured_llm", strong)
    root = tmp_path / "publication"
    publisher.publish([config], database, root)
    stage1 = json.loads((root / "digest/latest.json").read_bytes())
    assert stage1["analysis_mode"] == "jev_stage1"
    assert stage1["decision_stats"]["injection_blocked"] == 1
    assert stage1["decision_stats"]["irrelevant"] == 1
    assert stage1["decision_stats"]["fallback"] == 1
    assert "Suspicious purported release" not in {row["title"] for row in stage1["items"]}
    assert any(row.get("category_id") == "agent_workspace_orchestration" for row in stage1["items"])

    publisher.publish([config], database, root, use_llm=True)
    first = json.loads((root / "digest/latest.json").read_bytes())
    assert first["analysis_mode"] == "jev_plus_llm"
    assert first["items"][0]["title"] == "High novelty"
    assert len(strong_calls) == 1
    assert len(jev_calls) == 7  # Only the rejected response remains uncached across modes.

    prefs = config_dir / "preferences.md"
    prefs.write_text(
        prefs.read_text(encoding="utf-8")
        .replace("前沿性 30%", "前沿性 0%")
        .replace("实用性 25%", "实用性 55%"),
        encoding="utf-8",
    )
    publisher.publish([load_config(config_dir)], database, root, use_llm=True)
    second = json.loads((root / "digest/latest.json").read_bytes())
    assert second["items"][0]["title"] == "High importance"
    assert len(strong_calls) == 1 and len(jev_calls) == 7

    archive = tmp_path / "archived.db"
    archive_state(database, archive)
    validate_state(archive)
    repacked = tmp_path / "repacked.db"
    archive_state(archive, repacked)
    assert archive.read_bytes() == repacked.read_bytes()
    assert b"info@example.org" not in archive.read_bytes()
