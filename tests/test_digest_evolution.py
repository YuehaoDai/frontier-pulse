import json
from datetime import timedelta

import httpx
import pytest
from test_m3_publication import NOW, seed_batch

from frontier_pulse.collectors.ecosystem.models import Signal, SourceResult
from frontier_pulse.config import load_config
from frontier_pulse.pipeline.digest import Candidate, score_candidates
from frontier_pulse.pipeline.digest_candidates import build_candidates, fallback_snapshot_candidates
from frontier_pulse.pipeline.llm import LLM
from frontier_pulse.pipeline.publish import publish
from frontier_pulse.publication.schema import Evidence
from frontier_pulse.publication.validate import check_markdown
from frontier_pulse.storage.ecosystem_store import EcosystemStore


def _evidence(url, at=NOW, source="openai_sitemap"):
    stamp = at.isoformat().replace("+00:00", "Z")
    return Evidence(
        source_id=source,
        source_url=url,
        observed_at=stamp,
        published_at=stamp,
        external_id=url,
        kind="primary",
    )


@pytest.mark.parametrize(
    "version,title,summary,highlights,keep",
    [
        ("1.2.0-alpha.2", "Release", "Adds voice search", [], False),
        ("1.2.0", "Client Beta 2", "Adds voice search", [], False),
        ("1.2.0-rc1", "Release", "Adds voice search", [], False),
        ("1.2.0-preview.4", "Release", "Adds voice search", [], False),
        ("1.2.0-nightly", "Release", "Adds voice search", [], False),
        ("1.2.0-canary", "Release", "Adds voice search", [], False),
        ("1.2.0-dev", "Release", "Adds voice search", [], False),
        ("v1.2.3", "Client update", "Fix typos", [], False),
        ("v1.2.3", "Client update", "Improve performance", [], False),
        ("v1.2.3", "Client update", "Fix minor UI issue", ["Fixes CVE-2026-12345"], True),
        ("v1.2.3", "Client update", "Adds support for the MCP protocol", [], True),
        ("v1.2.3", "Client update", "Adds streaming tool calls", [], True),
        ("v1.2.3", "Client update", "Reduces latency by 40%", [], True),
        ("v1.3.0", "Stable release with beta API support", "General availability", [], True),
    ],
)
def test_release_gate_applies_to_regular_and_fallback_candidates(
    version,
    title,
    summary,
    highlights,
    keep,
):
    url = f"https://github.com/openai/codex/releases/tag/{version}"
    proof = _evidence(url, source="codex_repo")
    contents = {
        "benchmarks": {"cohorts": []},
        "extensions": {"extensions": [], "ranking_groups": []},
        "ecosystem": {
            "tools": [{"id": "codex", "category_id": "agent_harnesses"}],
            "events": [
                {
                    "id": "release",
                    "tool_id": "codex",
                    "kind": "release",
                    "version": version,
                    "title": title,
                    "summary": summary,
                    "highlights": highlights,
                    "evidence": [proof.model_dump()],
                }
            ],
        },
    }
    regular, _ = build_candidates(contents, {"cohorts": []}, set(), {"codex_repo"}, NOW)
    assert bool(regular) == keep
    assert bool(fallback_snapshot_candidates(contents, {"codex_repo"}, NOW)) == keep


def test_release_gate_can_identify_a_prerelease_from_primary_evidence_alone():
    proof = _evidence("https://github.com/openai/codex/releases/tag/rust-v0.174.0-alpha.9")
    contents = {
        "benchmarks": {"cohorts": []},
        "extensions": {"extensions": [], "ranking_groups": []},
        "ecosystem": {
            "tools": [{"id": "codex", "category_id": "agent_harnesses"}],
            "events": [
                {
                    "id": "entry",
                    "tool_id": "codex",
                    "kind": "capability",
                    "version": None,
                    "title": "Codex Streaming",
                    "summary": "Adds streaming tool calls",
                    "evidence": [proof.model_dump()],
                }
            ],
        },
    }
    assert not fallback_snapshot_candidates(contents, {"openai_sitemap"}, NOW)


def _codex_story(db, config, at, title, *, version=None):
    repo = version is not None
    base = "https://github.com/openai/codex"
    url = f"{base}/releases/tag/{version}" if repo else f"https://openai.com/index/{at.date()}"
    proof = _evidence(url, at, "codex_repo" if repo else "openai_sitemap")
    EcosystemStore(db).save(
        config.domain,
        at,
        (
            SourceResult(
                source_id=proof.source_id,
                observed_at=at,
                status="ok",
                signals=(
                    Signal(
                        url=url,
                        name="Codex" if repo else "OpenAI",
                        repository="openai/codex" if repo else None,
                        title=title,
                        summary="Adds streaming tool calls",
                        version=version,
                        event_kind="release" if repo else "capability",
                        evidence=proof,
                    ),
                ),
            ),
        ),
    )


def _latest(root):
    return json.loads((root / "digest/latest.json").read_bytes())


def test_same_day_digest_replaces_an_ecosystem_item_missing_from_the_rebuilt_events(tmp_path):
    cfg = load_config()
    root, db = tmp_path / "data", tmp_path / "state.db"
    _codex_story(db, cfg, NOW, "Codex v1.3.0", version="v1.3.0")
    _codex_story(db, cfg, NOW, "OpenAI adds agent routing")
    publish([cfg], db, root)
    original = {row["title"]: row for row in _latest(root)["items"]}
    assert original.keys() == {"Codex v1.3.0", "OpenAI adds agent routing"}

    _codex_story(db, cfg, NOW + timedelta(hours=1), "Codex v1.4.0", version="v1.4.0")
    publish([cfg], db, root)

    current = json.loads((root / "ecosystem/latest.json").read_bytes())
    events = {event["title"]: event["id"] for event in current["events"]}
    assert original["Codex v1.3.0"]["related"]["record_id"] not in events.values()
    items = {row["title"]: row["related"]["record_id"] for row in _latest(root)["items"]}
    assert "Codex v1.3.0" not in items
    assert items["Codex v1.4.0"] == events["Codex v1.4.0"]


def test_cross_source_evolution_uses_backfilled_legacy_items_and_skips_alpha(tmp_path):
    cfg = load_config()
    root, db = tmp_path / "data", tmp_path / "state.db"
    _codex_story(db, cfg, NOW, "Codex adds CLI tool support")
    published = publish([cfg], db, root)
    previous = _latest(root)
    first = previous["items"][0]
    assert first["evolution"]["subject_key"] == "repo.openai-codex"

    # Make the first day a legacy snapshot, and the second a legacy alpha-only digest.
    first.pop("evolution")
    (root / "archives/ai/2026-11-28/manifest.json").unlink()
    (root / published["domains"][0]["modules"]["digest"]["path"]).write_text(
        json.dumps(previous),
        encoding="utf-8",
    )
    bad_day = NOW + timedelta(days=1)
    path = root / "snapshots/ai/2026-11-29/pulse-alpha/digest.json"
    path.parent.mkdir(parents=True)
    version = "0.174.0-alpha.9"
    bad_url = f"https://github.com/openai/codex/releases/tag/rust-v{version}"
    item = {
        **first,
        "id": "old-alpha",
        "related": None,
        "title": version,
        "evidence": [_evidence(bad_url, bad_day, "codex_repo").model_dump()],
    }
    path.write_text(
        json.dumps(
            {
                **previous,
                "snapshot_date": "2026-11-29",
                "snapshot_id": "pulse-alpha",
                "items": [item],
                "generated_at": "2026-11-29T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )

    _codex_story(db, cfg, NOW + timedelta(days=2), "Codex v1.3.0", version="v1.3.0")
    publish([cfg], db, root)
    latest = _latest(root)["items"][0]["evolution"]
    assert latest["subject_key"] == "repo.openai-codex"
    assert latest["stage"] == "major_release"
    assert latest["history_count"] == 2
    assert latest["recent_milestones"] == [latest["previous"]]
    assert latest["previous"]["date"] == "2026-11-28"
    assert latest["previous"]["item_id"] == first["id"]
    assert latest["previous"]["snapshot_id"] == previous["snapshot_id"]
    assert latest["delta_note"]
    markdown = (root / "digest/latest.md").read_bytes()
    check_markdown(markdown)
    assert "演进脉络".encode() in markdown
    assert latest["previous"]["evidence_url"].encode() in markdown


@pytest.mark.parametrize("explicit_null", [False, True])
def test_preserved_same_day_digest_links_legacy_items_to_yesterday(tmp_path, explicit_null):
    from frontier_pulse.pipeline.evolution import load_history
    from frontier_pulse.pipeline.publish import _preserved_same_day_digest
    from frontier_pulse.publication.schema import Manifest
    from frontier_pulse.publication.validate import read_snapshot

    cfg = load_config()
    root, db = tmp_path / "data", tmp_path / "state.db"
    seed_batch(db, cfg, NOW, ok=True)
    _codex_story(db, cfg, NOW, "Codex adds CLI tool support")
    publish([cfg], db, root)
    yesterday = _latest(root)

    today = NOW + timedelta(days=1)
    seed_batch(db, cfg, today, ok=True, challenger=1)
    _codex_story(db, cfg, today, "Codex v1.3.0", version="v1.3.0")
    manifest = Manifest.model_validate(publish([cfg], db, root))
    prior = manifest.domains[0]
    path = prior.modules["digest"].path
    archived = _latest(root)
    expected = {
        "ecosystem": ("repo.openai-codex", "major_release"),
        "benchmarks": ("bench.livebench", "breakthrough"),
    }
    for row in archived["items"]:
        if row["module"] in expected:
            if explicit_null:
                row["evolution"] = None
            else:
                row.pop("evolution")
    (root / path).write_text(json.dumps(archived), encoding="utf-8")

    day = archived["snapshot_date"]
    sources = {row.source_id for row in prior.source_health}
    history = load_history(root, {}, cfg.domain, day)
    ecosystem = json.loads((root / "ecosystem/latest.json").read_bytes())
    preserved = _preserved_same_day_digest(
        root,
        prior,
        day,
        today + timedelta(hours=1),
        sources,
        history,
        ecosystem_event_ids={event["id"] for event in ecosystem["events"]},
    )
    assert preserved is not None and not preserved.clipped
    snapshot = read_snapshot({**archived, **preserved.payload}, path, prior.timezone, sources)
    rows = {row.module: row for row in snapshot.items if row.module in expected}
    assert rows.keys() == expected.keys()
    previous_by_subject = {row["evolution"]["subject_key"]: row for row in yesterday["items"]}
    for module, row in rows.items():
        evolution = row.evolution
        assert evolution is not None
        subject, stage = expected[module]
        assert evolution.stage == stage
        assert evolution.subject_key == subject
        previous = previous_by_subject[subject]
        assert evolution.previous.date == yesterday["snapshot_date"]
        assert evolution.previous.snapshot_id == yesterday["snapshot_id"]
        assert evolution.previous.item_id == previous["id"]
        assert evolution.recent_milestones == [evolution.previous]
        assert evolution.history_count == 2
        assert evolution.delta_note.startswith(f"{yesterday['snapshot_date']} 报道「")
        assert evolution.delta_note.endswith("」。")
        assert len(evolution.delta_note) <= 180


def test_unchanged_benchmark_and_extension_only_return_as_empty_issue_fallback(tmp_path):
    cfg = load_config()
    root, db = tmp_path / "data", tmp_path / "state.db"
    seed_batch(db, cfg, NOW, ok=True)
    publish([cfg], db, root)

    # The extension is new on the steady day, so it can stand on its own.
    seed_batch(db, cfg, NOW + timedelta(days=1), ok=True)
    publish([cfg], db, root)
    items = _latest(root)["items"]
    assert {row["module"] for row in items} == {"extensions"}

    at = NOW + timedelta(days=2)
    seed_batch(db, cfg, at, ok=True)
    _codex_story(db, cfg, at, "Codex adds CLI tool support")
    publish([cfg], db, root)
    assert {row["module"] for row in _latest(root)["items"]} == {"ecosystem"}

    seed_batch(db, cfg, NOW + timedelta(days=3), ok=True)
    publish([cfg], db, root)
    items = _latest(root)["items"]
    assert 1 <= len(items) <= 2
    assert not any(row.get("evolution") for row in items)

    at += timedelta(days=2)
    seed_batch(db, cfg, at, ok=True, challenger=1)
    publish([cfg], db, root)
    assert any(row["kind"] == "new_leader" for row in _latest(root)["alerts"])
    extension = next(row for row in _latest(root)["items"] if row["module"] == "extensions")
    assert extension["evolution"]["history_count"] == 2


def test_history_count_includes_older_dates_beyond_the_five_recent_refs(tmp_path):
    cfg = load_config()
    root, db = tmp_path / "data", tmp_path / "state.db"
    snapshot_ids = []
    for offset in range(7):
        at = NOW + timedelta(days=offset)
        _codex_story(db, cfg, at, f"Codex adds support for project workflow {offset}")
        publish([cfg], db, root)
        snapshot_ids.append(_latest(root)["snapshot_id"])
    evolution = _latest(root)["items"][0]["evolution"]
    assert evolution["history_count"] == 7
    assert len(evolution["recent_milestones"]) == 5
    assert [row["snapshot_id"] for row in evolution["recent_milestones"]] == snapshot_ids[-2:-7:-1]


@pytest.mark.parametrize("invalid", ["count", "previous", "same-day", "duplicate-day", "limit"])
def test_publication_rejects_invalid_milestone_chain(tmp_path, invalid):
    from frontier_pulse.pipeline.publish import validate_publish
    from frontier_pulse.publication.validate import PublishError

    cfg = load_config()
    root, db = tmp_path / "data", tmp_path / "state.db"
    _codex_story(db, cfg, NOW, "Codex adds CLI tool support")
    publish([cfg], db, root)
    _codex_story(db, cfg, NOW + timedelta(days=1), "Codex v1.3.0", version="v1.3.0")
    manifest = publish([cfg], db, root)
    digest = _latest(root)
    evolution = digest["items"][0]["evolution"]
    if invalid == "count":
        evolution["history_count"] = 1
    elif invalid == "previous":
        evolution["previous"] = None
    elif invalid == "same-day":
        evolution["recent_milestones"][0]["date"] = digest["snapshot_date"]
        evolution["previous"] = evolution["recent_milestones"][0]
    elif invalid == "duplicate-day":
        evolution["recent_milestones"] *= 2
        evolution["history_count"] = 3
    else:
        evolution["recent_milestones"] *= 6
        evolution["history_count"] = 7
    for path in ("digest/latest.json", manifest["domains"][0]["modules"]["digest"]["path"]):
        (root / path).write_text(json.dumps(digest), encoding="utf-8")
    with pytest.raises(PublishError, match="milestone"):
        validate_publish(root)


def test_metric_signature_uses_the_ranking_source_that_proved_the_observation():
    from frontier_pulse.pipeline.evolution import metric_signature
    from frontier_pulse.publication.schema import Related

    candidate = Candidate(
        id="extension",
        module="extensions",
        title="Runner · 累计排行",
        summary="Rank 1",
        related=Related(snapshot_id="current", record_id="runner", cohort_id=None),
        evidence=(_evidence("https://example.org/runner", source="actual"),),
    )

    def group(source, rank, value):
        return {
            "id": source,
            "kind": "established",
            "label": "累计排行",
            "source_id": source,
            "observed_at": candidate.evidence[0].observed_at,
            "entries": [{"extension_id": "runner", "rank": rank, "value": value}],
        }

    content = {"ranking_groups": [group("other", 3, 30), group("actual", 1, 60)]}
    assert metric_signature(candidate, content) == ("extensions", "actual", "runner", "1", "60")


@pytest.mark.parametrize("note", [None, "本次新增流式工具调用。"])
def test_stage_two_receives_previous_and_returns_or_fills_delta(note):
    from frontier_pulse.publication.schema import DigestEvolution, DigestMilestoneRef

    prior = DigestMilestoneRef(
        date="2026-11-27",
        snapshot_id="prev",
        item_id="old",
        title="Codex hosts tools",
        summary="Registered local tools.",
    )
    item = Candidate(
        id="new",
        module="ecosystem",
        title="Codex release",
        summary="Adds streaming tool calls",
        change="release",
        evidence=(_evidence("https://github.com/openai/codex"),),
        evolution=DigestEvolution(
            subject_key="repo.openai-codex",
            subject_label="Codex",
            stage="capability_update",
            stage_label="能力演进",
            previous=prior,
            recent_milestones=[prior],
            history_count=2,
        ),
    )

    def respond(request):
        messages = json.loads(request.content)["messages"]
        candidate = json.loads(messages[-1]["content"])["candidates"][0]
        if "keep_ids" in messages[0]["content"]:
            result = {"keep_ids": ["new"]}
        else:
            assert candidate["previous_milestone"] == prior.model_dump(
                include={"date", "title", "summary"},
            )
            result = {
                "executive_summary": "Codex 更新了工具调用。可验证流式响应。",
                "items": [
                    {
                        "id": "new",
                        "title_zh": "Codex 更新工具调用",
                        "summary_zh": "新增流式工具调用。",
                        "why_it_matters": "支持长耗时工具。",
                        "scores": dict.fromkeys(
                            ("novelty", "utility", "authority", "value", "safety"), 80
                        ),
                        **({"delta_note": note} if note else {}),
                    }
                ],
            }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = score_candidates(
            [item],
            load_config().preferences,
            LLM(client, "https://example.org/v1", "fixture", "large"),
        )
    assert result.mode == "llm_two_stage"
    delta = result.items[0]["evolution"]["delta_note"]
    assert delta == note if note else prior.date in delta


def test_deterministic_delta_shortens_both_quotes_at_word_boundaries():
    from frontier_pulse.publication.schema import DigestEvolution, DigestMilestoneRef

    title = (
        "Claude Fable 5.2 × Claude Code（xhigh）在 Cognition FrontierCode "
        "benchmarking established a new record across evaluation tracks"
    )
    summary = "Today records updated scores across several independent evaluation tracks " * 3
    prior = DigestMilestoneRef(
        date="2026-11-28",
        snapshot_id="prev",
        item_id="old",
        title=title,
        summary="Old score.",
    )
    item = Candidate(
        id="new",
        module="benchmarks",
        title="Updated scores",
        summary=summary,
        evidence=(_evidence("https://example.org/benchmark"),),
        evolution=DigestEvolution(
            subject_key="bench.example",
            subject_label="Example",
            stage="milestone",
            stage_label="持续演进",
            previous=prior,
            recent_milestones=[prior],
            history_count=2,
        ),
    )

    result = score_candidates([item], load_config().preferences)
    evolution = DigestEvolution.model_validate(result.items[0]["evolution"])
    note = evolution.delta_note
    prefix = f"{prior.date} 报道「"
    assert result.mode == "deterministic_fallback"
    assert note.startswith(prefix) and note.endswith("」。")
    assert len(note) <= 180
    before, after = note.removeprefix(prefix).removesuffix("」。").split("」，本期记录「")
    assert before == "Claude Fable 5.2 × Claude Code（xhigh）在 Cognition FrontierCode…"
    assert after.endswith("…")
    assert summary.startswith(f"{after.removesuffix('…')} ")
