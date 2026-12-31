import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from frontier_pulse.config import load_config

NOW = datetime(2026, 11, 28, 0, tzinfo=UTC)


def test_four_module_export_rebuild_and_stale_preserve_snapshot(tmp_path):
    from frontier_pulse.pipeline.publish import publish, validate_publish

    config = load_config()
    db, live, offline = (tmp_path / part for part in ("state.db", "live", "offline"))
    seed_batch(db, config, NOW, ok=True)
    first = publish([config], db, live)
    assert len(first["domains"]) == 1
    modules = first["domains"][0]["modules"]
    assert set(modules) == {"benchmarks", "extensions", "ecosystem", "digest"}
    assert {module["status"] for module in modules.values()} <= {"fresh", "partial"}
    assert len({module["snapshot_id"] for module in modules.values()}) == 1
    assert json.loads((live / "benchmarks/latest.json").read_bytes())["cohorts"]
    assert json.loads((live / "extensions/latest.json").read_bytes())["extensions"]
    assert json.loads((live / "digest/latest.json").read_bytes())["items"]
    assert (live / "briefings/daily/2026-11-28.md").read_bytes() == (
        live / "digest/latest.md"
    ).read_bytes()
    validate_publish(live)
    publish([config], db, offline)
    assert _files(offline) == _files(live)

    seed_batch(db, config, NOW + timedelta(days=1), ok=False)
    later = publish([config], db, live)
    validate_publish(live)
    for name, module in later["domains"][0]["modules"].items():
        assert module["status"] == "stale"
        assert module["issue"]["code"] == "upstream_unavailable"
        for field in ("path", "snapshot_id", "generated_at", "stale_after"):
            assert module[field] == modules[name][field]
        assert (live / name / "latest.json").read_bytes() == (live / module["path"]).read_bytes()


def test_other_domain_aliases_and_unavailable_modules(config_dir, tmp_path):
    from frontier_pulse.pipeline.publish import publish, validate_publish

    configs = [load_config(), load_config(config_dir)]
    db = tmp_path / "state.db"
    for config in configs:
        seed_ecosystem(db, config, NOW, ok=True)
    manifest = publish(configs, db, tmp_path / "data")
    assert manifest["default_domain"] == "ai"
    other = next(row for row in manifest["domains"] if row["domain"] == "quantum_computing")
    assert other["modules"]["benchmarks"]["status"] == "unavailable"
    assert other["modules"]["benchmarks"]["path"] is None
    directory = tmp_path / "data"
    alias = directory / "domains/quantum_computing/ecosystem/latest.json"
    content = json.loads(alias.read_bytes())
    assert content["domain"] == "quantum_computing"
    assert content["tools"][0]["category_id"] == "simulators"
    validate_publish(directory)


def test_publish_recovers_from_interrupted_alias_write(tmp_path):
    from frontier_pulse.pipeline.publish import publish, validate_publish

    db, root = tmp_path / "state.db", tmp_path / "data"
    config = load_config()
    seed_batch(db, config, NOW, ok=True)
    original = publish([config], db, root)
    (root / "digest/latest.json").write_bytes(b"interrupted alias")
    (root / "digest/latest.md").write_bytes(b"interrupted Markdown")

    seed_batch(db, config, NOW + timedelta(days=1), ok=False)
    manifest = publish([config], db, root)
    validate_publish(root)
    assert (
        manifest["domains"][0]["modules"]["digest"]["path"]
        == (original["domains"][0]["modules"]["digest"]["path"])
    )


def test_records_with_missing_summaries_still_provide_readable_text(tmp_path):
    from frontier_pulse.pipeline.publish import publish

    db, root = tmp_path / "state.db", tmp_path / "data"
    config = load_config()
    seed_batch(db, config, NOW, ok=True)
    publish([config], db, root)
    rows = json.loads((root / "extensions/latest.json").read_bytes())["extensions"]
    assert all(row["summary"].strip() for row in rows)


@pytest.mark.parametrize(
    "corruption",
    [
        "outside",
        "missing",
        "alias",
        "cross_domain",
        "snapshot_id",
        "time",
        "prompt",
        "private_url",
        "sensitive_query",
        "wrong_score",
        "discovery_only",
        "pipeline",
    ],
)
def test_publication_gate_refuses_corruption(tmp_path, corruption):
    from frontier_pulse.pipeline.publish import publish, validate_publish
    from frontier_pulse.publication.validate import PublishError

    config = load_config()
    db = tmp_path / "state.db"
    seed_batch(db, config, NOW, ok=True)
    root = tmp_path / "data"
    live = publish([config], db, root)
    desc = live["domains"][0]["modules"]["digest"]
    immutable, alias = root / desc["path"], root / "digest/latest.json"
    if corruption == "pipeline":
        telemetry = root / "pipeline.json"
        payload = json.loads(telemetry.read_bytes())
        payload["jev"]["evaluated"] = 123
        telemetry.write_text(json.dumps(payload), encoding="utf-8")
    elif corruption == "outside":
        desc["path"] = "../digest.json"
        (root / "manifest.json").write_text(json.dumps(live), encoding="utf8")
    elif corruption == "missing":
        immutable.unlink()
    elif corruption == "alias":
        alias.write_bytes(alias.read_bytes() + b"\n")
    else:
        payload = json.loads(immutable.read_bytes())
        item = payload["items"][0]
        if corruption == "cross_domain":
            payload["domain"] = "quantum_computing"
        elif corruption == "snapshot_id":
            payload["snapshot_id"] = "mismatched"
        elif corruption == "time":
            payload["generated_at"] = "2026-11-28T01:00:00Z"
        elif corruption == "prompt":
            item["hidden"] = {"prompt": "should never be persisted"}
        elif corruption == "private_url":
            item["evidence"][0]["source_url"] = "https://127.0.0.1/status"
        elif corruption == "sensitive_query":
            item["evidence"][0]["source_url"] = "https://example.org/status?token=fixture"
        elif corruption == "wrong_score":
            item["score"] = 1
        elif corruption == "discovery_only":
            for evidence in item["evidence"]:
                evidence["kind"] = "discovery"
        new_bytes = json.dumps(payload).encode()
        immutable.write_bytes(new_bytes)
        alias.write_bytes(new_bytes)
    with pytest.raises(PublishError):
        validate_publish(root)


def _files(directory: Path):
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file()
    }


def seed_ecosystem(db, config, at, *, ok):
    from frontier_pulse.collectors.ecosystem.models import Signal, SourceResult
    from frontier_pulse.publication.schema import Evidence
    from frontier_pulse.storage.ecosystem_store import EcosystemStore

    source = config.watchlist.sitemaps[0]
    url = "https://example.org/updates/simulator"
    store = EcosystemStore(db)
    store.save(
        config.domain,
        at,
        (
            SourceResult(
                source_id=source.id,
                observed_at=at,
                status="ok" if ok else "failed",
                issue_code=None if ok else "upstream_unavailable",
                signals=(
                    Signal(
                        url=url,
                        name="Public simulation engine",
                        title="Public simulation engine",
                        summary="Reproducible simulation results",
                        event_kind="capability",
                        evidence=Evidence(
                            source_id=source.id,
                            source_url=url,
                            observed_at=at.isoformat().replace("+00:00", "Z"),
                            published_at=None,
                            external_id=url,
                            kind="primary",
                        ),
                    ),
                )
                if ok
                else (),
            ),
        ),
    )


def seed_batch(db, config, at, *, ok, challenger=0):
    from frontier_pulse.collectors.benchmarks import (
        BenchmarkEntry,
        BenchmarkLayer,
        SourceFetchResult,
    )
    from frontier_pulse.collectors.extensions.models import (
        ExtensionItem,
        ExtensionMetrics,
        ExtensionSourceResult,
        SecurityAssessment,
    )
    from frontier_pulse.storage.extensions_store import ExtensionStore
    from frontier_pulse.storage.sqlite_store import SQLiteStore

    source = "livebench"
    url = "https://livebench.ai/data/20261117/table.csv"
    board = "2.0/2026-11-17"
    entry_fields = {
        "domain": config.domain,
        "source_id": source,
        "source_url": url,
        "observed_at": at,
        "board_version": board,
        "layer": BenchmarkLayer.MODEL,
        "score_unit": "percent",
    }
    entries = (
        [
            BenchmarkEntry(
                **entry_fields,
                entity_key="Atlas-2",
                model_name="Atlas 2",
                rank=2 if challenger else 1,
                score=80,
                cost_usd=2,
                raw_metadata={"external_id": "atlas-2", "cost_basis": "usd_per_task"},
            ),
            BenchmarkEntry(
                **entry_fields,
                entity_key="Nova-3",
                model_name="Nova 3",
                rank=1 if challenger else 2,
                score=84 if challenger else 70,
                cost_usd=1,
                raw_metadata={"external_id": "nova-3", "cost_basis": "usd_per_task"},
            ),
        ]
        if ok
        else []
    )
    SQLiteStore(db).record_run(
        config.domain,
        at,
        [
            SourceFetchResult(
                source_id=source,
                source_url=url,
                layer=BenchmarkLayer.MODEL,
                observed_at=at,
                status="ok" if ok else "failed",
                entries=entries,
                board_version=board if ok else None,
                error=None if ok else "HTTP 503",
            )
        ],
    )
    sid, catalog = "official_mcp_registry", "https://registry.modelcontextprotocol.io/servers/test"
    row = ExtensionItem(
        domain=config.domain,
        source_id=sid,
        observed_at=at,
        source_url=catalog,
        canonical_id="mcp:org.example/tool",
        name="Useful Tool",
        extension_type="mcp",
        publisher="org.example",
        version="2.1",
        repo_url="https://github.com/example/tool",
        metrics=ExtensionMetrics(total_installs=15 + challenger),
        security=SecurityAssessment(status="yellow", is_verified=True, has_public_repo=True),
    )
    ExtensionStore(db).save(
        config.domain,
        config.taxonomy.extension_categories,
        [
            ExtensionSourceResult(
                source_id=sid,
                source_url=catalog,
                status="ok" if ok else "failed",
                observed_at=at,
                items=(row,) if ok else (),
                error=None if ok else "503",
            )
        ],
    )
    seed_ecosystem(db, config, at, ok=ok)


def _compact_config():
    config = load_config()
    selected_sources = [
        source
        for source in config.sources.sources
        if source.id in {"livebench", "official_mcp_registry", "skills_sh_leaderboard"}
    ]
    return config.model_copy(
        update={
            "sources": config.sources.model_copy(update={"sources": selected_sources}),
            "watchlist": config.watchlist.model_copy(
                update={"repositories": [], "sitemaps": config.watchlist.sitemaps[:1]}
            ),
        }
    )


def _seed_compact_batch(
    db,
    config,
    at,
    *,
    mcp_has_more=False,
    mcp_warnings=(),
    include_leaderboard=True,
    leaderboard_ok=True,
    leaderboard_has_more=False,
    leaderboard_warnings=(),
):
    from frontier_pulse.collectors.benchmarks import (
        BenchmarkEntry,
        BenchmarkLayer,
        SourceFetchResult,
    )
    from frontier_pulse.collectors.extensions.models import (
        ExtensionItem,
        ExtensionMetrics,
        ExtensionSourceResult,
        SecurityAssessment,
    )
    from frontier_pulse.storage.extensions_store import ExtensionStore
    from frontier_pulse.storage.sqlite_store import SQLiteStore

    board = "2.0/2026-11-17"
    bench_url = "https://livebench.ai/data/20261117/table.csv"
    SQLiteStore(db).record_run(
        config.domain,
        at,
        [
            SourceFetchResult(
                source_id="livebench",
                source_url=bench_url,
                layer=BenchmarkLayer.MODEL,
                observed_at=at,
                status="ok",
                board_version=board,
                entries=[
                    BenchmarkEntry(
                        domain=config.domain,
                        source_id="livebench",
                        source_url=bench_url,
                        observed_at=at,
                        board_version=board,
                        layer=BenchmarkLayer.MODEL,
                        score_unit="percent",
                        entity_key="Atlas-2",
                        model_name="Atlas 2",
                        rank=1,
                        score=80,
                        cost_usd=2,
                        raw_metadata={"external_id": "atlas-2", "cost_basis": "usd_per_task"},
                    )
                ],
            )
        ],
    )
    mcp_url = "https://registry.modelcontextprotocol.io/servers/test"
    leaderboard_url = "https://www.skills.sh/"
    results = [
        ExtensionSourceResult(
            source_id="official_mcp_registry",
            source_url=mcp_url,
            status="ok",
            observed_at=at,
            has_more=mcp_has_more,
            warnings=mcp_warnings,
            items=(
                ExtensionItem(
                    domain=config.domain,
                    source_id="official_mcp_registry",
                    observed_at=at,
                    source_url=mcp_url,
                    canonical_id="mcp:org.example/tool",
                    name="Useful Tool",
                    extension_type="mcp",
                    publisher="org.example",
                    version="2.1",
                    repo_url="https://github.com/example/tool",
                    metrics=ExtensionMetrics(total_installs=15),
                    security=SecurityAssessment(
                        status="yellow", is_verified=True, has_public_repo=True
                    ),
                ),
            ),
        ),
    ]
    if include_leaderboard:
        results.append(
            ExtensionSourceResult(
                source_id="skills_sh_leaderboard",
                source_url=leaderboard_url,
                status="ok" if leaderboard_ok else "failed",
                observed_at=at,
                has_more=leaderboard_has_more,
                warnings=leaderboard_warnings,
                error=None if leaderboard_ok else "HTTP 503",
                items=(
                    ExtensionItem(
                        domain=config.domain,
                        source_id="skills_sh_leaderboard",
                        observed_at=at,
                        source_url=leaderboard_url,
                        canonical_id="skill:org.example/weekly-skill",
                        name="Weekly Skill",
                        extension_type="skill",
                        publisher="org.example",
                        repo_url="https://github.com/example/weekly-skill",
                        metrics=ExtensionMetrics(total_installs=120, rank=1),
                        security=SecurityAssessment(
                            status="green", is_verified=True, has_public_repo=True
                        ),
                    ),
                )
                if leaderboard_ok
                else (),
            )
        )
    ExtensionStore(db).save(config.domain, config.taxonomy.extension_categories, results)
    seed_ecosystem(db, config, at, ok=True)


def test_bounded_extension_pagination_is_ok_and_fresh_without_warnings(tmp_path):
    from frontier_pulse.pipeline.publish import publish, validate_publish

    config = _compact_config()
    db, root = tmp_path / "state.db", tmp_path / "out"
    _seed_compact_batch(db, config, NOW, mcp_has_more=True, leaderboard_has_more=True)
    manifest = publish([config], db, root)
    validate_publish(root)
    domain = manifest["domains"][0]
    health = {row["source_id"]: row for row in domain["source_health"]}
    for source_id in ("official_mcp_registry", "skills_sh_leaderboard"):
        assert health[source_id]["status"] == "ok"
        assert health[source_id]["issue"] is None
        assert health[source_id]["last_success_at"] == "2026-11-28T00:00:00Z"
    assert domain["modules"]["extensions"]["status"] == "fresh"
    assert domain["modules"]["extensions"]["issue"] is None
    assert domain["modules"]["digest"]["status"] == "fresh"
    assert domain["modules"]["digest"]["issue"] is None


def test_extension_warnings_still_mark_degraded_and_partial(tmp_path):
    from frontier_pulse.collectors.ecosystem.models import Signal, SourceResult
    from frontier_pulse.pipeline.publish import publish, validate_publish
    from frontier_pulse.publication.schema import Evidence
    from frontier_pulse.storage.ecosystem_store import EcosystemStore

    config = _compact_config()
    db, root = tmp_path / "state.db", tmp_path / "out"
    _seed_compact_batch(
        db,
        config,
        NOW,
        mcp_has_more=True,
        mcp_warnings=("audit coverage unavailable",),
    )
    manifest = publish([config], db, root)
    validate_publish(root)
    domain = manifest["domains"][0]
    health = {row["source_id"]: row for row in domain["source_health"]}
    assert health["official_mcp_registry"]["status"] == "degraded"
    assert health["official_mcp_registry"]["issue"]["code"] == "incomplete"
    assert domain["modules"]["extensions"]["status"] == "partial"
    # official_mcp_registry is not cited in day-1 digest, so digest stays fresh!
    assert domain["modules"]["digest"]["status"] == "fresh"
    assert domain["modules"]["digest"]["issue"] is None

    # When a source cited by digest IS degraded, digest becomes partial.
    day2 = NOW + timedelta(days=1)
    _seed_compact_batch(db, config, day2, mcp_has_more=True)
    sitemap = config.watchlist.sitemaps[0]
    url = "https://www.anthropic.com/news/partial-crawl-update"
    EcosystemStore(db).save(
        config.domain,
        day2 + timedelta(minutes=1),
        (
            SourceResult(
                source_id=sitemap.id,
                observed_at=day2 + timedelta(minutes=1),
                status="degraded",
                issue_code="incomplete",
                signals=(
                    Signal(
                        url=url,
                        name=sitemap.name,
                        title="Anthropic partial sitemap article",
                        summary="Concrete release details from official page metadata.",
                        event_kind="capability",
                        evidence=Evidence(
                            source_id=sitemap.id,
                            source_url=url,
                            observed_at=(day2 + timedelta(minutes=1))
                            .isoformat()
                            .replace("+00:00", "Z"),
                            published_at=(day2 + timedelta(minutes=1))
                            .isoformat()
                            .replace("+00:00", "Z"),
                            external_id=url,
                            kind="primary",
                        ),
                    ),
                ),
            ),
        ),
    )
    manifest_cited = publish([config], db, root)
    validate_publish(root)
    assert manifest_cited["domains"][0]["modules"]["ecosystem"]["status"] == "partial"
    assert manifest_cited["domains"][0]["modules"]["digest"]["status"] == "partial"
    assert manifest_cited["domains"][0]["modules"]["digest"]["issue"]["code"] == "incomplete"


def test_weekly_bounded_extension_source_falls_back_after_subsequent_failure(tmp_path):
    from frontier_pulse.pipeline.publish import publish, validate_publish

    config = _compact_config()
    db, root = tmp_path / "state.db", tmp_path / "out"
    _seed_compact_batch(db, config, NOW - timedelta(days=3), leaderboard_has_more=True)
    _seed_compact_batch(db, config, NOW - timedelta(days=1), leaderboard_ok=False)
    _seed_compact_batch(db, config, NOW, include_leaderboard=False)
    manifest = publish([config], db, root)
    validate_publish(root)
    domain = manifest["domains"][0]
    health = {row["source_id"]: row for row in domain["source_health"]}
    assert health["skills_sh_leaderboard"]["status"] == "failed"
    assert health["skills_sh_leaderboard"]["attempted_at"] == "2026-11-27T00:00:00Z"
    assert health["skills_sh_leaderboard"]["last_success_at"] == "2026-11-25T00:00:00Z"
    extensions = json.loads((root / "extensions/latest.json").read_bytes())["extensions"]
    assert any(row["name"] == "Weekly Skill" for row in extensions)


def test_daily_stale_after_uses_36_hour_window(tmp_path):
    from frontier_pulse.pipeline.publish import publish, validate_publish

    config = _compact_config()
    db, root = tmp_path / "state.db", tmp_path / "out"
    _seed_compact_batch(db, config, NOW)
    manifest = publish([config], db, root)
    validate_publish(root)
    modules = manifest["domains"][0]["modules"]
    for name in ("benchmarks", "extensions", "ecosystem", "digest"):
        assert modules[name]["stale_after"] == "2026-11-29T12:00:00Z"


def test_hygiene_omitted_rows_keep_extension_source_ok_and_advance_last_success(tmp_path):
    from frontier_pulse.collectors.extensions.models import ExtensionItem, ExtensionSourceResult
    from frontier_pulse.pipeline.collect_pulse import _catalog
    from frontier_pulse.pipeline.publish import publish, validate_publish

    good = ExtensionItem(
        domain="ai",
        source_id="official_mcp_registry",
        observed_at=NOW,
        source_url="https://registry.modelcontextprotocol.io/servers/good",
        canonical_id="mcp:org.example/good",
        name="Good Server",
        extension_type="mcp",
        publisher="org.example",
    )
    bad = ExtensionItem(
        domain="ai",
        source_id="official_mcp_registry",
        observed_at=NOW,
        source_url="https://clawhub.ai/skills/excluded",
        canonical_id="mcp:org.example/excluded",
        name="Excluded Server",
        extension_type="mcp",
        publisher="org.example",
    )
    filtered = _catalog(
        ExtensionSourceResult(
            source_id="official_mcp_registry",
            source_url="https://registry.modelcontextprotocol.io/",
            status="ok",
            observed_at=NOW,
            items=(good, bad),
        ),
        frozenset({"clawhub.ai"}),
    )
    assert filtered.status == "ok"
    assert len(filtered.items) == 1
    assert filtered.warnings == ()

    all_bad = _catalog(
        ExtensionSourceResult(
            source_id="official_mcp_registry",
            source_url="https://registry.modelcontextprotocol.io/",
            status="ok",
            observed_at=NOW,
            items=(bad,),
        ),
        frozenset({"clawhub.ai"}),
    )
    assert all_bad.status == "failed"

    # Historical archived rows that already recorded the legacy hygiene warning must also stay ok.
    config = _compact_config()
    db, root = tmp_path / "state.db", tmp_path / "out"
    _seed_compact_batch(
        db,
        config,
        NOW,
        mcp_warnings=("Unpublishable catalog rows were omitted",),
    )
    manifest = publish([config], db, root)
    validate_publish(root)
    domain = manifest["domains"][0]
    health = {row["source_id"]: row for row in domain["source_health"]}
    assert health["official_mcp_registry"]["status"] == "ok"
    assert health["official_mcp_registry"]["last_success_at"] == "2026-11-28T00:00:00Z"
    assert domain["modules"]["extensions"]["status"] == "fresh"
    assert domain["modules"]["digest"]["status"] == "fresh"


def test_collect_pulse_daily_retries_missing_or_failed_weekly_sources(tmp_path, monkeypatch):
    from frontier_pulse.collectors.extensions.models import ExtensionItem, ExtensionSourceResult
    from frontier_pulse.config import Cadence
    from frontier_pulse.pipeline import collect_pulse

    config = _compact_config()
    db = tmp_path / "state.db"
    requested_batches: list[list[str]] = []

    def make_ext(source_id: str, at: datetime, *, ok: bool) -> ExtensionSourceResult:
        url = f"https://example.org/{source_id}"
        return ExtensionSourceResult(
            source_id=source_id,
            source_url=url,
            status="ok" if ok else "failed",
            observed_at=at,
            error=None if ok else "ConnectError",
            items=(
                ExtensionItem(
                    domain="ai",
                    source_id=source_id,
                    observed_at=at,
                    source_url=f"{url}/item",
                    canonical_id=f"skill:example.org/{source_id}",
                    name=source_id,
                    extension_type="skill",
                    publisher="example",
                ),
            )
            if ok
            else (),
        )

    outcomes = {"skills_sh_leaderboard": False}

    def fake_extensions(_cfg, source_ids, *, observed_at):
        requested_batches.append(sorted(source_ids))
        return tuple(
            make_ext(sid, observed_at, ok=outcomes.get(sid, True)) for sid in source_ids
        )

    monkeypatch.setattr(collect_pulse, "collect_benchmarks", lambda *a, **kw: ())
    monkeypatch.setattr(collect_pulse, "collect_ecosystem", lambda *a, **kw: ())
    monkeypatch.setattr(collect_pulse, "collect_extensions", fake_extensions)

    # Run 1 (daily, empty DB): weekly skills_sh_leaderboard is missing -> included, fails.
    collect_pulse.collect_pulse(config, db, NOW, Cadence.DAILY)
    assert requested_batches[-1] == ["official_mcp_registry", "skills_sh_leaderboard"]

    # Run 2 (daily, next day): weekly skills_sh_leaderboard failed previously -> retried, succeeds!
    outcomes["skills_sh_leaderboard"] = True
    collect_pulse.collect_pulse(config, db, NOW + timedelta(days=1), Cadence.DAILY)
    assert requested_batches[-1] == ["official_mcp_registry", "skills_sh_leaderboard"]

    # Run 3 (daily, day 2): weekly skills_sh_leaderboard is now clean ok -> skipped on daily run.
    collect_pulse.collect_pulse(config, db, NOW + timedelta(days=2), Cadence.DAILY)
    assert requested_batches[-1] == ["official_mcp_registry"]


def test_failed_daily_and_monday_weekly_sources_fall_back_to_recent_ok_data_and_decouple_digest(
    tmp_path,
):
    from frontier_pulse.collectors.benchmarks import (
        BenchmarkEntry,
        BenchmarkLayer,
        SourceFetchResult,
    )
    from frontier_pulse.pipeline.publish import publish, validate_publish
    from frontier_pulse.storage.sqlite_store import SQLiteStore

    full = load_config()
    selected = [
        source
        for source in full.sources.sources
        if source.id
        in {"livebench", "terminal_bench", "official_mcp_registry", "skills_sh_leaderboard"}
    ]
    config = full.model_copy(
        update={
            "sources": full.sources.model_copy(update={"sources": selected}),
            "watchlist": full.watchlist.model_copy(
                update={"repositories": [], "sitemaps": full.watchlist.sitemaps[:1]}
            ),
        }
    )
    db, root = tmp_path / "state.db", tmp_path / "out"
    _seed_compact_batch(db, config, NOW)
    tbench_url = "https://www.tbench.ai/"
    SQLiteStore(db).record_run(
        config.domain,
        NOW,
        [
            SQLiteStore(db).latest_attempt(config.domain, "livebench"),
            SourceFetchResult(
                source_id="terminal_bench",
                source_url=tbench_url,
                layer=BenchmarkLayer.CODING_AGENT,
                observed_at=NOW,
                status="ok",
                board_version="4.1",
                entries=[
                    BenchmarkEntry(
                        domain=config.domain,
                        source_id="terminal_bench",
                        source_url=tbench_url,
                        observed_at=NOW,
                        board_version="4.1",
                        layer=BenchmarkLayer.CODING_AGENT,
                        score_unit="percent",
                        entity_key="Claude-Agent",
                        model_name="Claude 4.5",
                        harness_name="Claude Code",
                        rank=1,
                        score=72.5,
                        cost_usd=1.2,
                        raw_metadata={"external_id": "claude-agent", "cost_basis": "usd_per_trial"},
                    )
                ],
            ),
        ],
    )
    # Use a distinct timestamp for day 1 initial clean batch
    t0 = NOW + timedelta(minutes=5)
    _seed_compact_batch(db, config, t0)
    SQLiteStore(db).record_run(
        config.domain,
        t0,
        [
            SQLiteStore(db).latest_attempt(config.domain, "livebench").model_copy(
                update={"observed_at": t0}
            ),
            SourceFetchResult(
                source_id="terminal_bench",
                source_url=tbench_url,
                layer=BenchmarkLayer.CODING_AGENT,
                observed_at=t0,
                status="ok",
                board_version="4.1",
                entries=[
                    BenchmarkEntry(
                        domain=config.domain,
                        source_id="terminal_bench",
                        source_url=tbench_url,
                        observed_at=t0,
                        board_version="4.1",
                        layer=BenchmarkLayer.CODING_AGENT,
                        score_unit="percent",
                        entity_key="Claude-Agent",
                        model_name="Claude 4.5",
                        harness_name="Claude Code",
                        rank=1,
                        score=72.5,
                        cost_usd=1.2,
                        raw_metadata={"external_id": "claude-agent", "cost_basis": "usd_per_trial"},
                    )
                ],
            ),
        ],
    )
    publish([config], db, root)

    # Day 2 (Monday weekly batch): terminal_bench and skills_sh_leaderboard both fail.
    day2 = NOW + timedelta(days=1)
    _seed_compact_batch(db, config, day2, include_leaderboard=True, leaderboard_ok=False)
    livebench_day2 = (
        SQLiteStore(db)
        .latest_attempt(config.domain, "livebench")
        .model_copy(update={"observed_at": day2})
    )
    SQLiteStore(db).record_run(
        config.domain,
        day2,
        [
            livebench_day2,
            SourceFetchResult(
                source_id="terminal_bench",
                source_url=tbench_url,
                layer=BenchmarkLayer.CODING_AGENT,
                observed_at=day2,
                status="failed",
                http_status=200,
                error="Flight format changed",
            ),
        ],
    )
    manifest = publish([config], db, root)
    validate_publish(root)
    domain = manifest["domains"][0]
    health = {row["source_id"]: row for row in domain["source_health"]}
    assert health["terminal_bench"]["status"] == "failed"
    assert health["skills_sh_leaderboard"]["status"] == "failed"

    # Both failed sources retain their last-known-good data in the published snapshots!
    bench_payload = json.loads((root / "benchmarks/latest.json").read_bytes())
    assert {c["benchmark"]["id"] for c in bench_payload["cohorts"]} == {
        "livebench",
        "terminal_bench",
    }
    ext_payload = json.loads((root / "extensions/latest.json").read_bytes())
    assert any(row["name"] == "Weekly Skill" for row in ext_payload["extensions"])

    # Benchmarks & extensions modules are partial, while digest (citing only ok sources) is fresh!
    assert domain["modules"]["benchmarks"]["status"] == "partial"
    assert domain["modules"]["extensions"]["status"] == "partial"
    assert domain["modules"]["ecosystem"]["status"] == "fresh"
    digest_payload = json.loads((root / "digest/latest.json").read_bytes())
    cited = {
        ev["source_id"]
        for row in (*digest_payload["items"], *digest_payload["alerts"])
        for ev in row["evidence"]
    }
    assert cited.isdisjoint({"terminal_bench", "skills_sh_leaderboard"})
    assert domain["modules"]["digest"]["status"] == "fresh"
    assert domain["modules"]["digest"]["issue"] is None
    assert set(domain["modules"]["digest"]["source_ids"]) == cited
