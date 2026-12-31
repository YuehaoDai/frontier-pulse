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
    assert not list(tmp_path.glob(".state-*"))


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


def _tree_bytes(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def test_state_archive_collapses_same_day_duplicates_and_preserves_publish(tmp_path):
    from frontier_pulse.collectors.extensions.models import (
        ExtensionItem,
        ExtensionMetrics,
        ExtensionSourceResult,
    )
    from frontier_pulse.pipeline.publish import publish
    from frontier_pulse.storage.extensions_store import ExtensionStore
    from frontier_pulse.storage.state_archive import archive_state

    config = load_config()
    db = tmp_path / "local.sqlite"
    base = NOW + timedelta(hours=12)  # 2026-11-28T12:00:00Z
    ext_store = ExtensionStore(db)

    def seed_with_weekly_ext(at, *, challenger=0, weekly_ok=True, weekly_has_more=False):
        seed_batch(db, config, at, ok=True, challenger=challenger)
        current = ext_store.latest()
        assert current is not None
        with sqlite3.connect(db) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("DELETE FROM extension_runs WHERE run_id = ?", (current.run_id,))
        weekly_url = "https://www.skills.sh/"
        weekly_result = ExtensionSourceResult(
            source_id="skills_sh_leaderboard",
            source_url=weekly_url,
            status="ok" if weekly_ok else "failed",
            observed_at=at,
            has_more=weekly_has_more,
            error=None if weekly_ok else "HTTP 503",
            items=(
                ExtensionItem(
                    domain=config.domain,
                    source_id="skills_sh_leaderboard",
                    observed_at=at,
                    source_url=weekly_url,
                    canonical_id="skill:org.example/weekly-skill",
                    name="Weekly Skill",
                    extension_type="skill",
                    publisher="org.example",
                    metrics=ExtensionMetrics(total_installs=100, rank=1),
                ),
            )
            if weekly_ok
            else (),
        )
        ext_store.save(
            config.domain,
            config.taxonomy.extension_categories,
            [*current.results, weekly_result],
        )

    # Older than all windows (15 days): pruned everywhere.
    seed_with_weekly_ext(base - timedelta(days=15))
    # 9d + 1h old: pruned from extension_runs (keep 9d), kept in runs (10d) & ecosystem_runs (14d).
    seed_with_weekly_ext(base - timedelta(days=9, hours=1))
    # Historical day (7d ago, 2026-11-21) with two runs on the same UTC day: earlier one collapsed.
    seed_with_weekly_ext(base - timedelta(days=7, hours=4))
    seed_with_weekly_ext(base - timedelta(days=7))
    # Historical day (2d ago, 2026-11-26) with two runs on the same UTC day: earlier one collapsed.
    seed_with_weekly_ext(base - timedelta(days=2, hours=4))
    seed_with_weekly_ext(base - timedelta(days=2))
    # Latest UTC day (2026-11-28) with 4 runs: 3 ok (latest with has_more=True) then weekly failed.
    seed_with_weekly_ext(base - timedelta(hours=8), challenger=8)
    seed_with_weekly_ext(base - timedelta(hours=6), challenger=8)
    seed_with_weekly_ext(base - timedelta(hours=3), challenger=8, weekly_has_more=True)
    seed_with_weekly_ext(base, challenger=8, weekly_ok=False)

    dest = tmp_path / "archive/state/frontier-pulse.sqlite3"
    archive_state(db, dest)

    with sqlite3.connect(dest) as conn:
        ext_times = [
            row[0]
            for row in conn.execute("SELECT observed_at FROM extension_runs ORDER BY observed_at")
        ]
        mcp_times = [
            row[0]
            for row in conn.execute(
                "SELECT observed_at FROM extension_source_runs "
                "WHERE source_id = 'official_mcp_registry' ORDER BY observed_at"
            )
        ]
        weekly_times = [
            row[0]
            for row in conn.execute(
                "SELECT observed_at FROM extension_source_runs "
                "WHERE source_id = 'skills_sh_leaderboard' ORDER BY observed_at"
            )
        ]
        bench_times = [
            row[0] for row in conn.execute("SELECT observed_at FROM runs ORDER BY observed_at")
        ]
        eco_times = [
            row[0]
            for row in conn.execute("SELECT observed_at FROM ecosystem_runs ORDER BY observed_at")
        ]

    # official_mcp_registry: 7d, 2d, -03h (recent_status=2), 00h (recent=1, clean_rank=1).
    assert mcp_times == [
        (base - timedelta(days=7)).isoformat(timespec="microseconds"),
        (base - timedelta(days=2)).isoformat(timespec="microseconds"),
        (base - timedelta(hours=3)).isoformat(timespec="microseconds"),
        base.isoformat(timespec="microseconds"),
    ]
    # skills_sh_leaderboard: 7d, 2d, -06h (recent_status=2), -03h (clean_rank=1), 00h (recent=1).
    assert weekly_times == [
        (base - timedelta(days=7)).isoformat(timespec="microseconds"),
        (base - timedelta(days=2)).isoformat(timespec="microseconds"),
        (base - timedelta(hours=6)).isoformat(timespec="microseconds"),
        (base - timedelta(hours=3)).isoformat(timespec="microseconds"),
        base.isoformat(timespec="microseconds"),
    ]
    assert ext_times == weekly_times
    # runs & ecosystem_runs: 9d+1h kept, historical duplicates collapsed, all 4 latest-day kept.
    expected_bench_eco = [
        (base - timedelta(days=9, hours=1)).isoformat(timespec="microseconds"),
        (base - timedelta(days=7)).isoformat(timespec="microseconds"),
        (base - timedelta(days=2)).isoformat(timespec="microseconds"),
        (base - timedelta(hours=8)).isoformat(timespec="microseconds"),
        (base - timedelta(hours=6)).isoformat(timespec="microseconds"),
        (base - timedelta(hours=3)).isoformat(timespec="microseconds"),
        base.isoformat(timespec="microseconds"),
    ]
    assert bench_times == expected_bench_eco
    assert eco_times == expected_bench_eco

    out_orig, out_arch = tmp_path / "out_orig", tmp_path / "out_arch"
    publish([config], db, out_orig)
    publish([config], dest, out_arch)
    assert _tree_bytes(out_orig) == _tree_bytes(out_arch)
    digest = json.loads((out_arch / "digest/latest.json").read_bytes())
    assert any(alert["kind"] == "rising_extension" for alert in digest["alerts"])


def test_collect_pulse_cli_logs_bounded_pagination_as_ok(tmp_path, monkeypatch, capsys):
    from frontier_pulse import cli_m3
    from frontier_pulse.collectors.extensions.models import ExtensionItem, ExtensionSourceResult

    def fake_collect_pulse(_config, _db, at, _cadence, *, decision=None):
        item = ExtensionItem(
            domain="ai",
            source_id="official_mcp_registry",
            observed_at=at,
            source_url="https://registry.modelcontextprotocol.io/servers/example",
            canonical_id="mcp:example/server",
            name="Example Server",
            extension_type="mcp",
            publisher="example",
        )
        return (
            (),
            (
                ExtensionSourceResult(
                    source_id="official_mcp_registry",
                    source_url="https://registry.modelcontextprotocol.io/",
                    status="ok",
                    observed_at=at,
                    has_more=True,
                    warnings=(),
                    items=(item,),
                ),
                ExtensionSourceResult(
                    source_id="skills_sh_trending",
                    source_url="https://www.skills.sh/trending",
                    status="ok",
                    observed_at=at,
                    has_more=True,
                    warnings=("skills.sh audit coverage unavailable",),
                    items=(item,),
                ),
            ),
            (),
        )

    monkeypatch.setattr(cli_m3, "collect_pulse", fake_collect_pulse)
    for key in ("TYPESAFE_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    assert main(["collect-pulse", "--db", str(tmp_path / "state.db")]) == 0
    out = capsys.readouterr().out
    assert "official_mcp_registry ok records=1" in out
    assert "skills_sh_trending degraded records=1" in out
