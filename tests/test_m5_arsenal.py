import json
import os
import sqlite3
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml
from test_m3_publication import NOW, seed_batch

from frontier_pulse.arsenal.cards import ArsenalError, Library
from frontier_pulse.cli import main
from frontier_pulse.config import load_config
from frontier_pulse.pipeline.publish import apply_staged_publication, publish, validate_publish
from frontier_pulse.publication.validate import PublishError
from frontier_pulse.storage.state_archive import archive_state, validate_state

PREFIX = "frontier-pulse.arsenal.v1."


@pytest.fixture
def arsenal(tmp_path):
    def invoke(*args):
        return main(["arsenal", "--cards-dir", str(tmp_path / "cards"), *map(str, args)])

    return invoke


def test_card_upsert_preserves_unedited_fields_and_search_filters(arsenal, tmp_path, capsys):
    assert (
        arsenal(
            "upsert",
            "codex-cli",
            "--name",
            "Codex CLI",
            "--category",
            "coding",
            "--verdict",
            "可用于代码检查",
            "--pro",
            "离线可读",
            "--con",
            "需手动核对",
            "--tested-at",
            "2026-11-27",
            "--version",
            "1.0",
            "--tag",
            "terminal",
            "--notes",
            "私人环境观察\n第二行",
            "--source-url",
            "https://example.org/releases/1.0",
        )
        == 0
    )
    path = tmp_path / "cards/ai/codex-cli.md"
    first = path.read_text(encoding="utf-8")
    path.write_text(first + "\n## Notes from a manual test\nKept in the body.\n", encoding="utf-8")
    assert arsenal("upsert", "codex-cli", "--version", "1.1") == 0
    assert arsenal("status", "codex-cli", "tried") == 0
    assert arsenal("upsert", "other", "--domain", "quantum_computing", "--category", "coding") == 0
    assert arsenal("upsert", "different", "--category", "evaluation", "--tag", "terminal") == 0
    capsys.readouterr()

    assert (
        arsenal(
            "list",
            "--domain",
            "ai",
            "--status",
            "tried",
            "--category",
            "coding",
            "--keyword",
            "TERMINAL",
        )
        == 0
    )
    rows = json.loads(capsys.readouterr().out)
    assert [row["tool_id"] for row in rows] == ["codex-cli"]
    assert "notes" not in rows[0]
    assert arsenal("show", "codex-cli") == 0
    front, body = capsys.readouterr().out.removeprefix("---\n").split("\n---\n", 1)
    card = yaml.safe_load(front)
    assert card["verdict"] == "可用于代码检查"
    assert card["pros"] == ["离线可读"] and card["cons"] == ["需手动核对"]
    assert card["notes"] == "私人环境观察\n第二行"
    assert card["version"] == "1.1" and card["status"] == "tried"
    assert str(card["tested_at"]) == "2026-11-27"
    assert card["source_url"] == "https://example.org/releases/1.0"
    assert "Kept in the body." in body


def test_status_transition_validation_applies_to_status_and_upsert(arsenal, tmp_path, capsys):
    assert arsenal("upsert", "sample") == 0
    path = tmp_path / "cards/ai/sample.md"
    before = path.read_bytes()
    assert arsenal("status", "sample", "daily_driver") == 1
    assert arsenal("upsert", "sample", "--status", "daily_driver", "--version", "2") == 1
    assert path.read_bytes() == before
    assert "transition" in capsys.readouterr().err
    assert arsenal("status", "sample", "tried") == 0
    assert arsenal("status", "sample", "daily_driver") == 0
    assert arsenal("status", "sample", "dropped") == 0
    assert arsenal("status", "sample", "to_try") == 0
    assert arsenal("status", "sample", "retired") == 1
    assert arsenal("status", "missing", "tried") == 1


@pytest.mark.parametrize(
    "identifier",
    [
        "../outside",
        "..\\outside",
        "x/y",
        "x\\y",
        "C:ads",
        ".",
        "a..b",
        "a.",
        "%2e%2e",
        "space name",
        "CON",
        "NUL.txt",
        "lpt1",
        "字",
    ],
)
def test_tool_identifiers_cannot_escape_private_directory(arsenal, identifier, tmp_path, capsys):
    assert arsenal("upsert", identifier) == 1
    assert "tool_id" in capsys.readouterr().err
    assert not list(tmp_path.rglob("*.md"))


def test_domain_and_symlink_directory_cannot_redirect_card_edits(arsenal, tmp_path, capsys):
    assert arsenal("upsert", "sample", "--domain", "../outside") == 1
    assert "domain" in capsys.readouterr().err
    root, outside = tmp_path / "cards", tmp_path / "outside"
    root.mkdir(exist_ok=True)
    outside.mkdir()
    if os.name == "nt":
        subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "New-Item -ItemType Junction -Path $env:FP_TEST_JUNCTION "
                "-Target $env:FP_TEST_TARGET -ErrorAction Stop | Out-Null",
            ],
            env=os.environ | {"FP_TEST_JUNCTION": str(root / "ai"), "FP_TEST_TARGET": str(outside)},
            check=True,
            capture_output=True,
        )
    else:
        (root / "ai").symlink_to(outside, target_is_directory=True)
    assert arsenal("upsert", "sample") == 1
    assert not list(outside.iterdir())


@pytest.fixture(
    params=[("link", "."), ("link/cards", "cards"), ("missing/../link", ".")],
    ids=["root", "parent", "after-dotdot"],
)
def linked_cards_dir(tmp_path, request):
    configured, target_suffix = request.param
    target = tmp_path / "target"
    cards = target / target_suffix
    cards.mkdir(parents=True)
    link = tmp_path / "link"
    if os.name == "nt":
        subprocess.run(
            'cmd.exe /d /v:off /c mklink /J "%FP_TEST_LINK%" "%FP_TEST_TARGET%"',
            env=os.environ | {"FP_TEST_LINK": str(link), "FP_TEST_TARGET": str(target)},
            check=True,
            capture_output=True,
        )
        assert link.is_junction()
    else:
        link.symlink_to(target, target_is_directory=True)
    return tmp_path / configured, cards


def test_library_rejects_root_with_reparse_point(linked_cards_dir):
    root, _ = linked_cards_dir
    with pytest.raises(ArsenalError, match="reparse point"):
        Library(root)


def test_arsenal_cli_rejects_linked_root_before_file_access(
    linked_cards_dir, tmp_path, capsys, monkeypatch
):
    root, target = linked_cards_dir
    card = target / "ai/sample.md"
    card.parent.mkdir()
    card.write_bytes(b"local test sentinel")
    exchange = tmp_path / "state.json"

    def forbid_access(*args, **kwargs):
        pytest.fail("arsenal began file I/O before rejecting the configured root")

    operations = (
        ("list",),
        ("show", "sample"),
        ("upsert", "sample"),
        ("status", "sample", "tried"),
        ("export-dashboard", "--out", str(exchange)),
        ("import-dashboard", "--in", str(exchange)),
    )
    with monkeypatch.context() as guard:
        guard.setattr(os, "scandir", forbid_access)
        guard.setattr(Path, "open", forbid_access)
        guard.setattr(sqlite3, "connect", forbid_access)
        for operation in operations:
            assert main(["arsenal", "--cards-dir", str(root), *operation]) == 1
            output = capsys.readouterr()
            assert "reparse point" in output.err
            assert not output.out

    assert card.read_bytes() == b"local test sentinel"
    assert set(target.rglob("*")) == {card.parent, card}
    assert not exchange.exists()


def test_library_expands_home_in_normal_root(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE" if os.name == "nt" else "HOME", str(tmp_path))
    assert Library(Path("~/cards")).root == tmp_path / "cards"


def _dashboard_payload(tool, status, timestamp, domain="ai"):
    return json.dumps(
        {"domain": domain, "tool_id": tool, "status": status, "updated_at": timestamp}
    )


def test_dashboard_round_trip_only_exchanges_state_and_keeps_local_notes(arsenal, tmp_path, capsys):
    assert (
        arsenal(
            "upsert",
            "test.tool",
            "--name",
            "Test Tool",
            "--category",
            "testing",
            "--notes",
            "private-observation",
            "--tested-at",
            "2026-11-01",
        )
        == 0
    )
    capsys.readouterr()
    bridge = tmp_path / "dashboard.json"
    assert arsenal("export-dashboard", "--out", bridge) == 0
    exported_text = bridge.read_text(encoding="utf-8")
    assert "private-observation" not in exported_text
    key = PREFIX + "ai.test.tool"
    state_value = json.loads(exported_text)[key]
    state = json.loads(state_value)
    assert state == {
        "domain": "ai",
        "tool_id": "test.tool",
        "status": "to_try",
        "updated_at": state["updated_at"],
    }
    assert state_value == json.dumps(state, separators=(",", ":"))
    assert list(state) == ["domain", "tool_id", "status", "updated_at"]
    timestamp = datetime.fromisoformat(state["updated_at"])
    newer = (
        (timestamp + timedelta(seconds=1)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    )
    browser_only = PREFIX + "quantum_computing.browser-tool"
    bridge.write_text(
        json.dumps(
            {
                key: _dashboard_payload("test.tool", "daily_driver", newer),
                browser_only: _dashboard_payload(
                    "browser-tool", "tried", newer, "quantum_computing"
                ),
                "another-app.local": "irrelevant private browser state",
            }
        ),
        encoding="utf-8",
    )
    assert arsenal("import-dashboard", "--in", bridge) == 0
    assert arsenal("import-dashboard", "--in", bridge) == 0
    assert arsenal("export-dashboard", "--out", bridge) == 0
    stored = json.loads(bridge.read_bytes())
    assert set(stored) == {key, browser_only}
    assert json.loads(stored[key])["status"] == "daily_driver"
    assert json.loads(stored[key])["updated_at"] == newer
    assert json.loads(stored[browser_only])["status"] == "tried"

    capsys.readouterr()
    assert arsenal("show", "test.tool") == 0
    shown = capsys.readouterr().out
    assert "private-observation" in shown and "Test Tool" in shown
    assert "2026-11-01" in shown and "category: testing" in shown

    bridge.write_text(exported_text, encoding="utf-8")
    assert arsenal("import-dashboard", "--in", bridge) == 0
    assert arsenal("export-dashboard", "--out", bridge) == 0
    assert json.loads(json.loads(bridge.read_bytes())[key])["status"] == "daily_driver"


@pytest.mark.parametrize("corrupt", ["key", "timestamp", "status", "tool_id", "notes", "record"])
def test_import_prevalidates_entries_and_refuses_unsafe_state(arsenal, tmp_path, corrupt):
    good = _dashboard_payload("valid", "tried", "2026-11-25T08:00:00.000Z")
    other = json.loads(good)
    other["tool_id"] = "another"
    key, value = PREFIX + "ai.another", json.dumps(other)
    if corrupt == "key":
        key = PREFIX + "ai.mismatched"
    elif corrupt == "record":
        value = other
    else:
        field, invalid = {
            "timestamp": ("updated_at", "2026-11-31T08:00:00.000Z"),
            "status": ("status", "unknown"),
            "tool_id": ("tool_id", "../outside"),
            "notes": ("notes", "untrusted field"),
        }[corrupt]
        value = json.dumps(other | {field: invalid})
    bridge = tmp_path / "bridge.json"
    bridge.write_text(json.dumps({PREFIX + "ai.valid": good, key: value}), encoding="utf-8")
    assert arsenal("import-dashboard", "--in", bridge) == 1
    assert not list(tmp_path.rglob("*.md"))


def test_legacy_card_without_state_time_remains_exportable(arsenal, tmp_path):
    root = tmp_path / "cards/ai"
    root.mkdir(parents=True)
    path = root / "handwritten.md"
    path.write_text(
        "---\ntool_id: handwritten\ndomain: ai\nname: Handwritten\ncategory: cli\n"
        "status: tried\ntested_at: 2026-11-01\nnotes: private\n---\n",
        encoding="utf-8",
    )
    bridge = tmp_path / "legacy.json"
    assert arsenal("export-dashboard", "--out", bridge) == 0
    record = json.loads(json.loads(bridge.read_bytes())[PREFIX + "ai.handwritten"])
    assert record["updated_at"] == "1970-01-01T00:00:00.000Z"
    assert record["status"] == "tried"


def test_personal_cards_stay_out_of_publication_and_state(arsenal, tmp_path):
    marker = "fixture-local-card-never-export"
    assert arsenal("upsert", "sample", "--notes", marker) == 0
    db, public = tmp_path / "source.db", tmp_path / "public"
    config = load_config()
    seed_batch(db, config, NOW, ok=True)
    publish([config], db, public)
    validate_publish(public)
    state = public / "state/frontier-pulse.sqlite3"
    archive_state(db, state)
    validate_state(state)
    assert not any(
        marker.encode() in file.read_bytes() for file in public.rglob("*") if file.is_file()
    )
    assert not (public / "knowledge/arsenal").exists()

    with sqlite3.connect(db) as private:
        private.execute("CREATE TABLE arsenal (notes TEXT)")
        private.execute("INSERT INTO arsenal VALUES (?)", (marker,))
    with pytest.raises(PublishError, match="unexpected SQLite state table"):
        archive_state(db, state)
    validate_state(state)
    assert marker.encode() not in state.read_bytes()

    malicious = tmp_path / "staged/knowledge/arsenal/sample.md"
    malicious.parent.mkdir(parents=True)
    malicious.write_text(marker, encoding="utf-8")
    with pytest.raises(PublishError, match="unexpected staged publication file"):
        apply_staged_publication(tmp_path / "staged", public)
    assert not (public / "knowledge/arsenal").exists()


def test_arsenal_library_defaults_have_no_personal_notes_in_repository(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert main(["arsenal", "upsert", "local"]) == 0
    assert (tmp_path / ".frontier-pulse/arsenal/ai/local.md").is_file()
    assert not (tmp_path / "knowledge").exists()
