import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from test_m3_publication import NOW, seed_batch

from frontier_pulse.config import Cadence, load_config

CONFIG = Path(__file__).resolve().parents[1] / "config"
CONTACT = "qa+access@example.invalid"
REDACTED = "[redacted-email]"


def test_publish_matches_bytes_across_hash_seeds_and_respects_field_boundaries(tmp_path):
    from frontier_pulse.collectors.ecosystem.models import Signal, SourceResult
    from frontier_pulse.publication.schema import Evidence
    from frontier_pulse.storage.ecosystem_store import EcosystemStore

    db = tmp_path / "pristine.db"
    source_id = "anthropic_sitemap"
    signals = []
    for name, title, slug in (
        ("QA Coding", "Agent toolkit release announcement", "separate-fields"),
        ("QA Tool", "Coding Agent toolkit release announcement", "one-field"),
    ):
        url = f"https://www.anthropic.com/news/{slug}"
        signals.append(
            Signal(
                url=url,
                name=name,
                title=title,
                summary="Notes from the lab",
                event_kind="capability",
                evidence=Evidence(
                    source_id=source_id,
                    source_url=url,
                    kind="primary",
                    external_id=slug,
                    observed_at="2026-11-28T00:00:00Z",
                    published_at=None,
                ),
            )
        )
    EcosystemStore(db).save(
        "ai",
        NOW,
        (
            SourceResult(
                source_id=source_id,
                observed_at=NOW,
                signals=tuple(signals),
            ),
        ),
    )
    original = db.read_bytes()
    outputs = []
    for seed in (1, 2, 4):
        copy, output = tmp_path / f"seed-{seed}.db", tmp_path / f"seed-{seed}"
        shutil.copyfile(db, copy)
        assert copy.read_bytes() == original
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from frontier_pulse.cli import main; raise SystemExit(main())",
                "publish",
                "--config-dir",
                str(CONFIG),
                "--db",
                str(copy),
                "--out-dir",
                str(output),
            ],
            env={**os.environ, "PYTHONHASHSEED": str(seed)},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        outputs.append(_tree_bytes(output))
    assert outputs[0] == outputs[1] == outputs[2]
    payload = json.loads(outputs[0]["ecosystem/latest.json"])
    assert len(payload["tools"]) == 1
    assert {row["title"]: row["category_id"] for row in payload["events"]} == {
        "Agent toolkit release announcement": "industry_updates",
        "Coding Agent toolkit release announcement": "coding_agents",
    }
    assert outputs[0]["digest/latest.md"]


def test_extension_ingest_masks_contact_before_sqlite_storage(tmp_path, monkeypatch):
    from frontier_pulse.collectors.extensions.models import ExtensionItem, ExtensionSourceResult
    from frontier_pulse.pipeline import collect_pulse
    from frontier_pulse.storage.extensions_store import ExtensionStore

    config = load_config(CONFIG)
    source = next(
        source for source in config.sources.sources if source.id == "official_mcp_registry"
    )
    config = config.model_copy(
        update={
            "sources": config.sources.model_copy(update={"sources": [source]}),
            "watchlist": config.watchlist.model_copy(update={"repositories": [], "sitemaps": []}),
        }
    )
    row = ExtensionItem(
        domain="ai",
        source_id=source.id,
        source_url="https://example.org/mcp",
        observed_at=NOW,
        canonical_id="mcp:org.example/service",
        name="Service",
        extension_type="mcp",
        publisher="Example",
        description=f"Apply at {CONTACT} for access.",
    )
    result = ExtensionSourceResult(
        source_id=source.id,
        source_url=str(source.url),
        status="ok",
        observed_at=NOW,
        items=(row,),
    )
    monkeypatch.setattr(collect_pulse, "collect_extensions", lambda *args, **kwargs: (result,))
    db = tmp_path / "state.db"
    collect_pulse.collect_pulse(config, db, NOW, Cadence.WEEKLY)
    entry = ExtensionStore(db).latest().results[0].items[0]
    assert entry.description == f"Apply at {REDACTED} for access."
    assert CONTACT.encode() not in db.read_bytes()


def test_legacy_description_is_redacted_for_publish_and_archived_state(tmp_path):
    from frontier_pulse.pipeline.publish import publish, validate_publish
    from frontier_pulse.publication.validate import PublishError
    from frontier_pulse.storage.state_archive import archive_state, validate_state

    config, db = load_config(CONFIG), tmp_path / "original.db"
    seed_batch(db, config, NOW, ok=True)
    with sqlite3.connect(db) as conn:
        item = json.loads(conn.execute("SELECT item_json FROM extension_items").fetchone()[0])
        item["description"] = f"Apply at {CONTACT} or team%40example.invalid."
        item["security"]["risk_notes"] = [f"Access request at {CONTACT}."]
        conn.execute("UPDATE extension_items SET item_json=?", (json.dumps(item),))
    with pytest.raises(PublishError, match="email"):
        validate_state(db)

    root, archived = tmp_path / "output", tmp_path / "archive.db"
    publish([config], db, root)
    validate_publish(root)
    row = json.loads((root / "extensions/latest.json").read_bytes())["extensions"][0]
    assert row["summary"] == f"Apply at {REDACTED} or {REDACTED}."
    assert row["security"]["summary"] == f"Access request at {REDACTED}."
    archive_state(db, archived)
    validate_state(archived)
    assert CONTACT.encode() not in archived.read_bytes()
    assert b"team%40example.invalid" not in archived.read_bytes()
    assert REDACTED.encode() in archived.read_bytes()
    rebuilt = tmp_path / "rebuilt"
    publish([config], archived, rebuilt)
    assert _tree_bytes(root) == _tree_bytes(rebuilt)


@pytest.mark.parametrize("format", ["json", "markdown"])
def test_publish_gate_rejects_plain_email_in_deliverables(tmp_path, format):
    from frontier_pulse.pipeline.publish import publish, validate_publish
    from frontier_pulse.publication.validate import PublishError

    config, db = load_config(CONFIG), tmp_path / "source.db"
    seed_batch(db, config, NOW, ok=True)
    root = tmp_path / "published"
    manifest = publish([config], db, root)
    if format == "json":
        path = manifest["domains"][0]["modules"]["digest"]["path"]
        payload = json.loads((root / path).read_bytes())
        payload["items"][0]["summary"] += f" Contact {CONTACT}."
        for member in (path, "digest/latest.json"):
            (root / member).write_text(json.dumps(payload), encoding="utf-8")
    else:
        datestamp = json.loads((root / "digest/latest.json").read_bytes())["snapshot_date"]
        for member in ("digest/latest.md", f"briefings/daily/{datestamp}.md"):
            with (root / member).open("a", encoding="utf-8") as stream:
                stream.write(f"\nContact {CONTACT}.\n")
    with pytest.raises(PublishError, match="email"):
        validate_publish(root)


def test_archive_gate_rejects_contact_in_structured_state(tmp_path):
    from frontier_pulse.publication.validate import PublishError
    from frontier_pulse.storage.state_archive import archive_state

    config, db, destination = load_config(CONFIG), tmp_path / "state.db", tmp_path / "archive.db"
    seed_batch(db, config, NOW, ok=True)
    archive_state(db, destination)
    previous = destination.read_bytes()
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE extension_items SET canonical_id=?", (CONTACT,))
    with pytest.raises(PublishError, match="email"):
        archive_state(db, destination)
    assert destination.read_bytes() == previous


def test_publication_handoff_validates_before_copying_any_artifact_files(tmp_path):
    from frontier_pulse.pipeline.publish import apply_staged_publication, publish, validate_publish
    from frontier_pulse.publication.validate import PublishError
    from frontier_pulse.storage.state_archive import archive_state

    config, db = load_config(CONFIG), tmp_path / "state.db"
    seed_batch(db, config, NOW, ok=True)
    staged, archive = tmp_path / "staged", tmp_path / "data"
    publish([config], db, staged)
    archive_state(db, staged / "state/frontier-pulse.sqlite3")

    (staged / "notes.txt").write_text("Unreferenced file", encoding="utf-8")
    with pytest.raises(PublishError, match="unexpected"):
        apply_staged_publication(staged, archive)
    assert not archive.exists()

    (staged / "notes.txt").unlink()
    apply_staged_publication(staged, archive)
    validate_publish(archive)
    assert _tree_bytes(archive) == _tree_bytes(staged)


def _tree_bytes(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }
