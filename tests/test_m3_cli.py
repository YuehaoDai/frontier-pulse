import json
import sqlite3
from datetime import timedelta

import pytest
from test_m3_publication import NOW, seed_batch

from frontier_pulse.cli import main
from frontier_pulse.config import load_config


def test_operational_cli_rebuilds_and_verifies_archive(tmp_path, capsys):
    db, root = tmp_path / "state.db", tmp_path / "output"
    seed_batch(db, load_config(), NOW, ok=True)
    assert main(["publish", "--db", str(db), "--out-dir", str(root)]) == 0
    assert main(["validate-publish", "--out-dir", str(root)]) == 0
    assert "schema v1" in capsys.readouterr().out
    report = tmp_path / "ecosystem.json"
    assert main(["ecosystem", "report", "--db", str(db), "--out", str(report)]) == 0
    assert json.loads(report.read_bytes())["events"]
    digest_md = tmp_path / "daily.md"
    assert main(["digest", "build", "--db", str(db), "--out", str(digest_md)]) == 0
    assert digest_md.read_bytes() == (root / "digest/latest.md").read_bytes()


def test_state_archive_preserves_baselines_and_removes_unneeded_old_batches(tmp_path):
    from frontier_pulse.storage.state_archive import archive_state

    config, db = load_config(), tmp_path / "local.sqlite"
    seed_batch(db, config, NOW - timedelta(days=30), ok=True)
    seed_batch(db, config, NOW - timedelta(days=7), ok=True)
    seed_batch(db, config, NOW, ok=True, challenger=8)
    dest = tmp_path / "archive/state/frontier-pulse.sqlite3"
    archive_state(db, dest)
    with sqlite3.connect(dest) as conn:
        assert conn.execute("SELECT COUNT(*) FROM extension_runs").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM ecosystem_runs").fetchone()[0] == 2
        assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    assert main(["publish", "--db", str(dest), "--out-dir", str(tmp_path / "out")]) == 0
    digest = json.loads((tmp_path / "out/digest/latest.json").read_bytes())
    assert any(alert["kind"] == "rising_extension" for alert in digest["alerts"])


def test_state_gate_refuses_credentials_and_leaves_previous_file(tmp_path, monkeypatch):
    from frontier_pulse.publication.validate import PublishError
    from frontier_pulse.storage.state_archive import archive_state

    db, dest = tmp_path / "local.sqlite", tmp_path / "archived.sqlite"
    seed_batch(db, load_config(), NOW, ok=True)
    archive_state(db, dest)
    original = dest.read_bytes()
    marker = "fixture-blocked-secret"
    monkeypatch.setenv("LLM_API_KEY", marker)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "UPDATE extension_items SET item_json=?",
            (
                json.dumps(
                    {
                        "summary": marker,
                    }
                ),
            ),
        )
    with pytest.raises(PublishError, match="unsafe"):
        archive_state(db, dest)
    assert dest.read_bytes() == original
    assert not list(tmp_path.glob(".state-*.sqlite3"))


def test_state_allows_public_sitemap_page_about_prompts(tmp_path):
    from frontier_pulse.storage.state_archive import archive_state

    db, destination = tmp_path / "state.db", tmp_path / "archive.sqlite"
    seed_batch(db, load_config(), NOW, ok=True)
    with sqlite3.connect(db) as conn:
        raw = conn.execute("SELECT result_json FROM ecosystem_sources").fetchone()[0]
        result = json.loads(raw)
        result["sitemap"] = {"https://example.org/updates/new-prompt-design": None}
        conn.execute("UPDATE ecosystem_sources SET result_json=?", (json.dumps(result),))
    archive_state(db, destination)
    assert destination.is_file()
