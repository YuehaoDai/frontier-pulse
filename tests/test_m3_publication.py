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
