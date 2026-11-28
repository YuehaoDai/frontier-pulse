"""Exercise both CLI entry points with real storage and offline HTTP responses."""

import json
from pathlib import Path

import httpx
from benchmark_fixtures import BOARDS

from frontier_pulse.cli import main

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"


def test_collect_and_report_cli_agree_for_a_partial_http_failure(tmp_path, monkeypatch, capsys):
    from frontier_pulse.collectors import benchmarks

    def respond(request):
        if request.url.host == "www.tbench.ai":
            return httpx.Response(403)
        assert request.url.path == BOARDS["frontier_harness_eval"][0]
        return httpx.Response(200, text=BOARDS["frontier_harness_eval"][1])

    monkeypatch.setattr(
        benchmarks, "create_client", lambda: httpx.Client(transport=httpx.MockTransport(respond))
    )
    db = tmp_path / "benchmarks.db"
    output = tmp_path / "export"
    assert (
        main(
            [
                "collect-benchmarks",
                "--db",
                str(db),
                "--out-dir",
                str(output),
                "--config-dir",
                str(CONFIG_DIR),
                "--sources",
                "frontier_harness_eval,terminal_bench",
            ]
        )
        == 0
    )
    text = capsys.readouterr().out
    assert "terminal_bench" in text and "403" in text
    assert "frontier_harness_eval" in text
    json_path = output / "benchmarks" / "latest.json"
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["summary"] == {"sources": 2, "ok": 1, "failed": 1, "entries": 2}
    assert [row["attempt"]["source_id"] for row in payload["sources"]] == [
        "frontier_harness_eval",
        "terminal_bench",
    ]
    rebuilt_md = tmp_path / "reports" / "new.md"
    rebuilt_json = tmp_path / "reports" / "new.json"
    assert (
        main(
            [
                "report-benchmarks",
                "--db",
                str(db),
                "--out",
                str(rebuilt_md),
                "--json-out",
                str(rebuilt_json),
            ]
        )
        == 0
    )
    assert rebuilt_json.read_bytes() == json_path.read_bytes()
    assert rebuilt_md.read_bytes() == (output / "benchmarks" / "latest.md").read_bytes()


def test_collect_cli_rejects_unknown_sources_without_creating_database(tmp_path, capsys):
    db = tmp_path / "unexpected.db"
    assert (
        main(
            [
                "collect-benchmarks",
                "--config-dir",
                str(CONFIG_DIR),
                "--sources",
                "unknown_source",
                "--db",
                str(db),
            ]
        )
        == 1
    )
    assert "unknown_source" in capsys.readouterr().err
    assert not db.exists()


def test_report_cli_reports_no_runs_without_creating_database(tmp_path, capsys):
    db = tmp_path / "missing.db"
    assert main(["report-benchmarks", "--db", str(db)]) == 1
    assert "No benchmark runs" in capsys.readouterr().err
    assert not db.exists()


def test_all_failed_collection_keeps_manifest_and_exits_nonzero(tmp_path, monkeypatch):
    from frontier_pulse.collectors import benchmarks

    transport = httpx.MockTransport(lambda _: httpx.Response(403))
    monkeypatch.setattr(benchmarks, "create_client", lambda: httpx.Client(transport=transport))
    assert (
        main(
            [
                "collect-benchmarks",
                "--config-dir",
                str(CONFIG_DIR),
                "--sources",
                "terminal_bench",
                "--db",
                str(tmp_path / "radar.db"),
                "--out-dir",
                str(tmp_path),
            ]
        )
        == 1
    )
    payload = json.loads((tmp_path / "benchmarks/latest.json").read_text(encoding="utf-8"))
    assert payload["summary"] == {"sources": 1, "ok": 0, "failed": 1, "entries": 0}
    assert payload["sources"][0]["latest_successful"] is None


def test_collect_cli_never_overwrites_database_with_report_json(tmp_path):
    db = tmp_path / "benchmarks" / "latest.json"
    assert (
        main(
            [
                "collect-benchmarks",
                "--config-dir",
                str(CONFIG_DIR),
                "--sources",
                "terminal_bench",
                "--db",
                str(db),
                "--out-dir",
                str(tmp_path),
            ]
        )
        == 1
    )
    assert not db.exists()
