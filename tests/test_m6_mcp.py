"""M6 acceptance checks against the shipped public data and isolated test variants."""

import json
import os
import shutil
import subprocess
from io import BytesIO
from pathlib import Path
from queue import Queue
from threading import Thread

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_DATA = ROOT / "dashboard/public/data"
MODULES = ("benchmarks", "extensions", "ecosystem", "digest")
TOOL_NAMES = {
    "get_pulse_overview",
    "compare_benchmarks",
    "search_extensions",
    "query_ecosystem",
    "query_arsenal",
}
URIS = {"pulse://manifest", *(f"pulse://{module}/latest" for module in MODULES)}


class StdioClient:
    def __init__(self, process):
        self.process = process
        self.lines = Queue()
        self.next_id = 1

        def read_stdout():
            for line in process.stdout:
                self.lines.put(line)
            self.lines.put(b"")

        Thread(target=read_stdout, daemon=True).start()

    def send(self, message):
        self.send_bytes(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")

    def send_bytes(self, data):
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def receive(self):
        line = self.lines.get(timeout=20)
        assert line.endswith(b"\n"), f"Expected one complete JSON-RPC response, received {line!r}"
        return json.loads(line)

    def request(self, method, params=None):
        identifier = self.next_id
        self.next_id += 1
        message = {"jsonrpc": "2.0", "id": identifier, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        result = self.receive()
        assert result["jsonrpc"] == "2.0" and result["id"] == identifier
        return result

    def start(self, version="2025-11-25"):
        result = self.request(
            "initialize",
            {
                "protocolVersion": version,
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1.0"},
            },
        )["result"]
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return result

    def call(self, name, **arguments):
        result = self.request("tools/call", {"name": name, "arguments": arguments})["result"]
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
        return result

    def resource(self, uri):
        (row,) = self.request("resources/read", {"uri": uri})["result"]["contents"]
        assert (row["uri"], row["mimeType"]) == (uri, "application/json")
        return json.loads(row["text"])


@pytest.fixture
def mcp_process(tmp_path):
    guard = tmp_path / "no-sockets"
    guard.mkdir()
    (guard / "sitecustomize.py").write_text(
        "import sys\n"
        "def deny_sockets(event, args):\n"
        "    if event.startswith('socket.'):\n"
        "        raise RuntimeError('Socket use is disabled for the MCP subprocess')\n"
        "sys.addaudithook(deny_sockets)\n",
        encoding="utf-8",
    )
    env = {**os.environ, "UV_OFFLINE": "1", "PYTHONPATH": str(guard)}
    env.pop("FRONTIER_PULSE_DATA_DIR", None)
    env.pop("FRONTIER_PULSE_ARSENAL_DIR", None)

    def start(data_dir=PUBLIC_DATA, arsenal_dir=tmp_path / "absent-arsenal"):
        command = [
            "uv",
            "run",
            "frontier-pulse",
            "mcp",
            "serve",
            "--data-dir",
            str(data_dir),
            "--arsenal-dir",
            str(arsenal_dir),
        ]
        return subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    return start


@pytest.fixture
def client(mcp_process):
    with mcp_process() as process:
        session = StdioClient(process)
        try:
            yield session
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


@pytest.fixture
def data_dir(tmp_path):
    return shutil.copytree(PUBLIC_DATA, tmp_path / "data")


def _load(path):
    return json.loads(path.read_bytes())


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def _module(data_dir, name):
    manifest = _load(data_dir / "manifest.json")
    return data_dir / manifest["domains"][0]["modules"][name]["path"]


def _exchange(process, requests, version="2025-03-26"):
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": version,
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1.0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        *requests,
    ]
    with process:
        stdout, stderr = process.communicate(
            b"".join(json.dumps(row).encode("utf-8") + b"\n" for row in messages),
            timeout=20,
        )
        assert process.returncode == 0, stderr.decode(errors="replace")
        return [json.loads(line) for line in stdout.splitlines()][1:]


def _call(identifier, name, **kwargs):
    return {
        "jsonrpc": "2.0",
        "id": identifier,
        "method": "tools/call",
        "params": {"name": name, "arguments": kwargs},
    }


def _result(reply):
    return reply["result"]["structuredContent"]


def _benchmark_run(subject, score, cost, rank=None):
    return {
        "subject_id": subject,
        "model": {"id": subject, "name": subject.capitalize(), "version": "1"},
        "harness": None,
        "score": score,
        "cost": cost,
        "rank": rank,
        "started_tasks": 12,
        "runtime_seconds": None,
        "evidence": [
            {
                "kind": "primary",
                "source_id": "livebench",
                "source_url": "https://livebench.ai/",
                "observed_at": "2026-11-28T07:37:58Z",
                "published_at": None,
                "external_id": None,
            }
        ],
    }


def _resource_read(identifier, uri):
    return {"jsonrpc": "2.0", "id": identifier, "method": "resources/read", "params": {"uri": uri}}


def _card(directory, filename, *, domain="ai", status="tried", tool_id="task-browser"):
    path = directory / filename
    path.write_text(
        f"---\ndomain: {domain}\ntool_id: {tool_id}\nstatus: {status}\n"
        "title: 'Task Browser: local'\nupdated_at: '2026-11-28'\n---\n\n"
        "# 实测记录\n可从任务轨迹恢复操作。\n",
        encoding="utf-8",
    )
    return path


def test_live_stdio_round_trip_for_all_tools_and_resources(client):
    assert client.start()["capabilities"] == {"tools": {}, "resources": {}}
    assert client.request("ping")["result"] == {}
    tools = client.request("tools/list")["result"]["tools"]
    assert {tool["name"] for tool in tools} == TOOL_NAMES
    assert all(tool["inputSchema"]["additionalProperties"] is False for tool in tools)

    overview = client.call("get_pulse_overview", limit=2)["structuredContent"]
    assert overview["domain"] == "ai"
    manifest = _load(PUBLIC_DATA / "manifest.json")
    assert overview["manifest_generated_at"] == manifest["generated_at"]
    assert overview["source_health"] == {"ok": 9, "degraded": 0, "failed": 0, "not_run": 2}
    assert [item["id"] for item in overview["items"]] == ["fhe-fixed-model", "paseo-release"]
    assert overview["alerts"] == []

    model = client.call("compare_benchmarks", layer="model", benchmark="livebench")
    assert [row["cohort_id"] for row in model["structuredContent"]["cohorts"]] == [
        "livebench-2.0-20261106"
    ]
    extensions = client.call("search_extensions", ranking="top", type="skill", limit=1)
    rows = extensions["structuredContent"]["extensions"]
    assert len(rows) == 1 and rows[0]["primary_evidence_urls"]
    assert rows[0]["security"]["status"] == "unreviewed" and rows[0]["install_command"] is None

    ecosystem = client.call("query_ecosystem", query="paseo")["structuredContent"]
    assert ecosystem["tools"][0]["relations"][0]["target_name"] == "Paseo 内置浏览器"
    assert ecosystem["events"][0]["kind"] == "release"
    assert {row["name"] for row in ecosystem["browser_comparison"]} == {
        "Ego Lite",
        "Playwright MCP",
        "Paseo 内置浏览器",
    }
    arsenal = client.call("query_arsenal")
    assert arsenal["isError"] is False
    assert arsenal["structuredContent"]["warning"]["code"] == "arsenal_missing"

    resources = client.request("resources/list")["result"]["resources"]
    assert {row["uri"] for row in resources} == URIS
    for uri in sorted(URIS):
        document = client.resource(uri)
        assert document["schema_version"] == 1
        if uri != "pulse://manifest":
            module = uri.removeprefix("pulse://").split("/")[0]
            assert (
                document["snapshot_id"] == manifest["domains"][0]["modules"][module]["snapshot_id"]
            )
    client.process.stdin.close()
    assert client.process.wait(timeout=10) == 0
    assert client.lines.get(timeout=10) == b""
    assert client.process.stderr.read() == b""


@pytest.mark.parametrize(
    ("requested", "expected"),
    [("2024-11-05", "2024-11-05"), ("2025-03-26", "2025-03-26"), ("future", "2025-11-25")],
)
def test_version_negotiation_preserves_legacy_text_content(client, requested, expected):
    assert client.start(requested)["protocolVersion"] == expected
    response = client.call("get_pulse_overview", limit=1)
    assert json.loads(response["content"][0]["text"])["items"][0]["rank"] == 1


def test_protocol_errors_keep_the_connection_live(client):
    assert client.request("tools/list")["error"]["code"] == -32002
    client.start()
    client.send_bytes(b"{unclosed\n")
    error = client.receive()
    assert error["id"] is None and error["error"]["code"] == -32700
    client.send({"jsonrpc": "2.0", "id": True, "method": "ping"})
    assert client.receive()["error"]["code"] == -32600
    assert client.request("other/action")["error"]["code"] == -32601
    for arguments in ({"limit": True}, {"limit": 0}, {"limit": 51}, {"path": "../escape.json"}):
        reply = client.request("tools/call", {"name": "get_pulse_overview", "arguments": arguments})
        assert reply["error"]["code"] == -32602
    assert client.request("ping")["result"] == {}


def test_march_2025_handles_batch_requests_with_silent_notifications(client):
    client.start("2025-03-26")
    client.send(
        [
            {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 5}},
            {"jsonrpc": "2.0", "id": "one", "method": "ping"},
            {"jsonrpc": "2.0", "id": "two", "method": "resources/list"},
        ]
    )
    replies = client.receive()
    assert [reply["id"] for reply in replies] == ["one", "two"]
    assert replies[0]["result"] == {}
    assert {row["uri"] for row in replies[1]["result"]["resources"]} == URIS


def test_benchmark_metrics_stay_within_each_cohort_and_composites_use_tie_midranks(
    mcp_process,
    data_dir,
):
    path = _module(data_dir, "benchmarks")
    data = _load(path)
    first, second = data["cohorts"][-2:]
    first["metric"]["better"] = "lower"
    first["cost_basis"] = second["cost_basis"] = {
        "unit": "usd_per_task",
        "scope": "per completed task",
        "metering_id": "test-meter",
        "pricing_at": None,
        "input_token_share": None,
    }
    first["runs"] = [
        _benchmark_run("alpha", 55, 1),
        _benchmark_run("beta", 23, 2),
        _benchmark_run("beta-tie", 23, 2),
        _benchmark_run("gamma", 15, 5, 1),
        _benchmark_run("delta", 40, 4),
        _benchmark_run("no-cost", 58, None),
    ]
    second["runs"] = [_benchmark_run("alpha", 5, 0), _benchmark_run("beta", 50, 1)]
    _write(path, data)
    (reply,) = _exchange(
        mcp_process(data_dir),
        [
            _call(2, "compare_benchmarks", layer="model", entities=["alpha", "beta", "gamma"]),
        ],
    )
    payload = _result(reply)
    cohorts = {row["cohort_id"]: row for row in payload["cohorts"]}
    left, right = cohorts[first["id"]], cohorts[second["id"]]
    assert left["pareto"]["frontier"] == ["alpha", "beta", "beta-tie", "gamma"]
    assert left["pareto"]["knee"] == "beta"
    assert left["pareto"]["lowest_cost"] == ["alpha"]
    assert left["pareto"]["missing_cost"] == 1
    assert left["pareto"]["points"][0] == {
        "subject_id": "alpha",
        "score": 55,
        "cost": 1,
    }
    assert right["pareto"]["lowest_cost"] == ["alpha"]
    ranks = {row["subject_id"]: (row["rank"], row["rank_source"]) for row in left["runs"]}
    assert ranks == {
        "alpha": (5, "calculated"),
        "beta": (2, "calculated"),
        "beta-tie": (2, "calculated"),
        "gamma": (1, "published"),
    }
    rows = {row["subject_id"]: row for row in payload["composites"][0]["rows"]}
    assert rows["beta"]["percentiles"] == {first["id"]: 70, second["id"]: 100}
    assert rows["beta"]["weighted_percentile"] == 85
    assert rows["gamma"]["coverage"] == 1 and rows["gamma"]["weighted_percentile"] is None


def test_blocked_and_unreviewed_install_never_leaks_through_tool_or_resource(mcp_process, data_dir):
    path = _module(data_dir, "extensions")
    snapshot = _load(path)
    for index, status in enumerate(("blocked", "unreviewed")):
        row = snapshot["extensions"][index]
        row["security"]["status"] = status
        row["install"] = {"command": "example do-not-disclose-this-command"}
        row["install_command"] = "example do-not-disclose-legacy-field"
    _write(path, snapshot)
    replies = _exchange(
        mcp_process(data_dir),
        [
            _call(2, "search_extensions", security_status="blocked"),
            _call(3, "search_extensions", security_status="unreviewed"),
            _resource_read(4, "pulse://extensions/latest"),
            _call(5, "search_extensions", query="Skills CLI", security_status="needs_review"),
        ],
    )
    assert "do-not-disclose" not in json.dumps(replies)
    for reply, status in zip(replies[:2], ("blocked", "unreviewed"), strict=True):
        row = _result(reply)["extensions"][0]
        assert row["security"]["status"] == status
        assert row["install_command"] is None
        assert row["install_reason"]
        assert "permissions" in row["security"]
    resource = json.loads(replies[2]["result"]["contents"][0]["text"])
    assert all(row["install"] is None for row in resource["extensions"][:2])
    safe = _result(replies[3])["extensions"][0]
    assert safe["install_command"] == snapshot["extensions"][6]["install"]["command"]


def test_rising_and_uncategorized_filter_only_match_the_requested_ranking(mcp_process, data_dir):
    path = _module(data_dir, "extensions")
    data = _load(path)
    first = data["extensions"][0]
    first["category_ids"] = ["uncategorized"]
    established = data["ranking_groups"][0]
    data["ranking_groups"].append(
        {
            **established,
            "id": "fixture-seven-day-window",
            "kind": "rising",
            "window_start": "2026-11-21T07:42:06Z",
            "entries": [{"extension_id": first["id"], "value": 1, "rank": 1}],
        }
    )
    _write(path, data)
    (reply,) = _exchange(
        mcp_process(data_dir),
        [
            _call(2, "search_extensions", ranking="rising", category="uncategorized"),
        ],
    )
    result = _result(reply)
    assert [row["id"] for row in result["extensions"]] == [first["id"]]
    assert [row["kind"] for row in result["ranking_groups"]] == ["rising"]


@pytest.mark.parametrize(
    "invalid_reference",
    ["../escape.json", "/tmp/escape.json", "C:/x.json", r"snapshots\ai\escape.json"],
)
def test_unsafe_snapshot_paths_are_rejected(mcp_process, data_dir, invalid_reference):
    path = data_dir / "manifest.json"
    manifest = _load(path)
    manifest["domains"][0]["modules"]["digest"]["path"] = invalid_reference
    _write(path, manifest)
    replies = _exchange(
        mcp_process(data_dir),
        [
            _call(2, "get_pulse_overview"),
            _resource_read(3, "pulse://digest/latest"),
            _call(4, "query_ecosystem"),
        ],
    )
    assert _result(replies[0])["error"]["code"] == "unsafe_path"
    assert replies[1]["error"]["data"]["code"] == "unsafe_path"
    assert replies[2]["result"]["isError"] is False


def _junction(link, destination):
    subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(destination)],
        check=True,
        capture_output=True,
        timeout=10,
    )


def _link_directory(link, destination):
    try:
        link.symlink_to(destination, target_is_directory=True)
    except OSError as error:
        if os.name != "nt" or error.winerror != 1314:
            raise
        _junction(link, destination)


def test_linked_snapshot_directory_and_linked_arsenal_root_are_denied(
    mcp_process, data_dir, tmp_path
):
    snapshot_root = _module(data_dir, "digest").parent
    outside = tmp_path / "outside-snapshots"
    snapshot_root.rename(outside)
    _link_directory(snapshot_root, outside)
    card_root = tmp_path / "outside-arsenal"
    card_root.mkdir()
    _card(card_root, "outside.md")
    link = tmp_path / "linked-arsenal"
    _link_directory(link, card_root)
    replies = _exchange(
        mcp_process(data_dir, link),
        [
            _call(2, "get_pulse_overview"),
            _call(3, "query_arsenal"),
        ],
    )
    assert [_result(reply)["error"]["code"] for reply in replies] == ["unsafe_path", "unsafe_path"]


def test_a_linked_arsenal_entry_is_skipped_without_reading_the_target(tmp_path):
    from frontier_pulse.mcp_server.arsenal import read_arsenal

    root = tmp_path / "library"
    root.mkdir()
    outside = _card(tmp_path, "outside.md")
    link = root / "redirect.md"
    try:
        link.symlink_to(outside)
    except OSError as error:
        if os.name != "nt" or error.winerror != 1314:
            raise
        outside_dir = tmp_path / "outside-dir"
        outside_dir.mkdir()
        _link_directory(link, outside_dir)
    result = read_arsenal(root)
    assert result["cards"] == []
    assert result["warnings"] == [{"code": "unsafe_path", "count": 1}]


def test_arsenal_rejects_links_to_domains_and_links_inside_domains(tmp_path):
    from frontier_pulse.mcp_server.arsenal import read_arsenal

    root = tmp_path / "library"
    domain = root / "ai"
    domain.mkdir(parents=True)
    _card(domain, "local.md", tool_id="local")
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_card = _card(outside, "outside.md", tool_id="outside")
    if os.name == "nt":
        _junction(root / "linked-domain", outside)
        _junction(domain / "linked-card.md", outside)
    else:
        (root / "linked-domain").symlink_to(outside, target_is_directory=True)
        (domain / "linked-card.md").symlink_to(outside_card)

    result = read_arsenal(root)

    assert result["warnings"] == [{"code": "unsafe_path", "count": 2}]
    assert [card["tool_id"] for card in result["cards"]] == ["local"]


@pytest.mark.skipif(os.name != "nt", reason="uses the Windows final handle path check")
def test_arsenal_warns_if_windows_domain_handle_path_cannot_be_verified(tmp_path, monkeypatch):
    from frontier_pulse.mcp_server import local_files
    from frontier_pulse.mcp_server.arsenal import read_arsenal

    domain = tmp_path / "ai"
    domain.mkdir()
    _card(domain, "local.md")
    final_path = local_files._final_path

    def fail_for_domain(handle, buffer, size, flags):
        length = final_path(handle, buffer, size, flags)
        return 0 if buffer.value.endswith("\\ai") else length

    monkeypatch.setattr(local_files, "_final_path", fail_for_domain)

    result = read_arsenal(tmp_path)

    assert result["warnings"] == [{"code": "unsafe_path", "count": 1}]
    assert result["cards"] == []


def test_tools_read_secondary_domain_and_resources_keep_default_domain(mcp_process, data_dir):
    path = data_dir / "manifest.json"
    manifest = _load(path)
    domain = "quantum_computing"
    second = _load(path)["domains"][0]
    second["domain"] = domain
    reference = second["modules"]["digest"]
    new_path = reference["path"].replace("/ai/", f"/{domain}/")
    source = _load(data_dir / reference["path"])
    source["domain"] = domain
    destination = data_dir / new_path
    destination.parent.mkdir(parents=True)
    _write(destination, source)
    reference["path"] = new_path
    manifest["domains"].append(second)
    _write(path, manifest)

    reply, resource = _exchange(
        mcp_process(data_dir),
        [_call(2, "get_pulse_overview", domain=domain), _resource_read(3, "pulse://digest/latest")],
    )
    assert _result(reply)["domain"] == domain
    assert json.loads(resource["result"]["contents"][0]["text"])["domain"] == "ai"


def test_deep_corruption_is_reported_by_resources_and_check(mcp_process, data_dir, tmp_path):
    from frontier_pulse.cli_mcp import _check
    from frontier_pulse.mcp_server.snapshots import Snapshots

    path = _module(data_dir, "extensions")
    document = _load(path)
    payload = json.dumps(document)[:-1] + ',"deep":' + "[" * 300 + "0" + "]" * 300 + "}"
    path.write_text(payload, encoding="utf-8")
    (reply,) = _exchange(mcp_process(data_dir), [_resource_read(2, "pulse://extensions/latest")])
    assert reply["error"]["data"]["code"] == "invalid_json"
    assert _check(Snapshots(data_dir), tmp_path / "absent") == 1


@pytest.mark.parametrize(
    ("field", "invalid", "code"),
    [
        ("schema_version", True, "unsupported_schema"),
        ("schema_version", 2, "unsupported_schema"),
        ("domain", "another_domain", "snapshot_identity"),
        ("snapshot_id", "a-different-snapshot", "snapshot_identity"),
        ("snapshot_date", "2026-11-27", "snapshot_identity"),
        ("generated_at", "2026-11-28T09:00:00Z", "snapshot_identity"),
    ],
)
def test_snapshot_identity_mismatch_is_reported(mcp_process, data_dir, field, invalid, code):
    path = _module(data_dir, "digest")
    data = _load(path)
    data[field] = invalid
    _write(path, data)
    (reply,) = _exchange(mcp_process(data_dir), [_call(2, "get_pulse_overview")])
    assert _result(reply)["error"]["code"] == code


def test_bad_json_and_unknown_domain_are_isolated_and_do_not_echo_data(mcp_process, data_dir):
    _module(data_dir, "digest").write_bytes(b'{"invalid":"do-not-echo",')
    replies = _exchange(
        mcp_process(data_dir),
        [
            _call(2, "get_pulse_overview"),
            _call(3, "compare_benchmarks", domain="unavailable_domain"),
            _resource_read(4, "pulse://digest/latest"),
            _resource_read(5, "pulse://digest/../manifest"),
            {"jsonrpc": "2.0", "id": 6, "method": "ping"},
        ],
    )
    assert "do-not-echo" not in json.dumps(replies)
    assert _result(replies[0])["error"]["code"] == "invalid_json"
    assert _result(replies[1])["error"]["code"] == "unknown_domain"
    assert replies[2]["error"]["data"]["code"] == "invalid_json"
    assert replies[3]["error"]["code"] == -32002
    assert replies[4]["result"] == {}


def test_arsenal_reads_markdown_filters_status_and_domain_and_skips_template(mcp_process, tmp_path):
    directory = tmp_path / "arsenal"
    directory.mkdir()
    card = _card(directory, "browser.md")
    template = _card(directory, "TEMPLATE.md")
    other = _card(directory, "other.md", domain="quantum", status="daily_driver")
    (directory / "broken.md").write_text("---\n[malformed\n---\n", encoding="utf-8")
    nested = directory / ".hidden"
    nested.mkdir()
    _card(nested, "hidden.md")
    before = {p: p.read_bytes() for p in (card, template, other)}
    replies = _exchange(
        mcp_process(arsenal_dir=directory),
        [
            _call(2, "query_arsenal", domain="ai", status="tried", query="任务轨迹"),
            _call(3, "query_arsenal", domain="quantum", status="daily_driver"),
            _call(4, "query_arsenal", status="dropped"),
        ],
    )
    cards = _result(replies[0])["cards"]
    assert len(cards) == 1 and cards[0]["title"] == "Task Browser: local"
    assert "实测记录" in cards[0]["body"]
    assert _result(replies[0])["warnings"] == [{"code": "invalid_card", "count": 1}]
    assert [row["domain"] for row in _result(replies[1])["cards"]] == ["quantum"]
    assert _result(replies[2])["cards"] == []
    assert {p: p.read_bytes() for p in before} == before


def test_m5_arsenal_card_metadata_and_legacy_state_are_readable(tmp_path):
    from frontier_pulse.mcp_server.arsenal import read_arsenal

    (tmp_path / "local.md").write_text(
        "---\ntool_id: desktop-app\ndomain: ai\nname: Desktop App\n"
        "category: coding\nversion: '1.1'\ntested_at: 2026-11-28\n"
        "verdict: Works offline\nstatus: tried\nsource_url: https://example.org/release\n"
        "---\n## Local evidence\nVerified the startup.\n",
        encoding="utf-8",
    )
    (card,) = read_arsenal(tmp_path)["cards"]
    assert card["title"] == "Desktop App" and card["category_id"] == "coding"
    assert card["tested_at"] == "2026-11-28" and card["updated_at"] is None
    assert card["source_url"] == "https://example.org/release"
    assert card["version"] == "1.1" and card["verdict"] == "Works offline"
    assert "Verified the startup" in card["body"]


@pytest.mark.parametrize(
    ("notes", "query"),
    [
        ("仅存前言里的合成观察", "前言里的合成观察"),
        ("首行无命中\n第二行可以离线检索", "可以离线检索"),
        ("一次实测观察 " * 20 + "末尾也能命中", "末尾也能命中"),
        ("含制表符\t" + "一次实测观察 " * 20 + "📝 转义后也能命中", "📝 转义后"),
    ],
    ids=["single-line", "multiline", "wrapped-plain", "wrapped-quoted"],
)
def test_query_arsenal_searches_yaml_notes_without_markdown(mcp_process, tmp_path, notes, query):
    frontmatter = yaml.safe_dump(
        {"tool_id": "desktop-app", "domain": "ai", "status": "tried", "notes": notes},
        allow_unicode=True,
        sort_keys=False,
    )
    (tmp_path / "desktop-app.md").write_text(f"---\n{frontmatter}---\n", encoding="utf-8")

    (reply,) = _exchange(
        mcp_process(arsenal_dir=tmp_path), [_call(2, "query_arsenal", query=query)]
    )

    result = _result(reply)
    assert result["warnings"] == []
    (card,) = result["cards"]
    assert (card["tool_id"], card["notes"], card["body"]) == ("desktop-app", notes, "")


def test_memory_transport_rejects_nonstandard_json_followed_by_valid_crlf_ping(tmp_path):
    from frontier_pulse.mcp_server.snapshots import Snapshots
    from frontier_pulse.mcp_server.stdio import Session, serve

    stdin = BytesIO(
        b'{"jsonrpc":"2.0","id":1,"id":2,"method":"ping"}\n'
        b'{"jsonrpc":"2.0","id":1e999,"method":"ping"}\n'
        b'{"jsonrpc":"2.0","id":"last","method":"ping"}\r\n'
    )
    stdout = BytesIO()
    serve(Session(Snapshots(tmp_path), tmp_path), stdin, stdout)
    replies = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert [reply["error"]["code"] for reply in replies[:2]] == [-32700, -32700]
    assert replies[2] == {"jsonrpc": "2.0", "id": "last", "result": {}}


def test_snapshot_suite_needs_only_the_standard_library(tmp_path):
    proc = subprocess.run(
        [
            os.sys.executable,
            "-S",
            "-c",
            "from frontier_pulse.mcp_server.snapshots import Snapshots; "
            "from frontier_pulse.mcp_server.stdio import Session; "
            "from pathlib import Path; "
            "print(Session(Snapshots(Path('dashboard/public/data')), Path('.'))"
            ".snapshots.manifest()['default_domain'])",
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True,
        timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == b"ai"


def test_check_reports_all_modules_and_missing_arsenal(data_dir, tmp_path):
    command = [
        "uv",
        "run",
        "frontier-pulse",
        "mcp",
        "check",
        "--arsenal-dir",
        str(tmp_path / "absent"),
    ]
    env = {**os.environ, "FRONTIER_PULSE_DATA_DIR": str(data_dir), "UV_OFFLINE": "1"}
    healthy = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, timeout=20)
    assert healthy.returncode == 0, healthy.stderr
    stdout = healthy.stdout.decode("utf-8")
    assert "Domains: ai" in stdout
    assert all(f"  {name}:" in stdout for name in MODULES)
    assert all(name in stdout for name in TOOL_NAMES)
    assert "Arsenal: 0" in stdout
    _module(data_dir, "extensions").unlink()
    broken = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, timeout=20)
    assert broken.returncode == 1
    assert b"extensions: file_missing" in broken.stdout


def test_mcp_check_skips_top_level_arsenal_docs_and_reports_bad_cards(
    tmp_path, data_dir, monkeypatch, capsys
):
    from frontier_pulse.cli import main

    arsenal = tmp_path / "knowledge" / "arsenal"
    arsenal.mkdir(parents=True)
    for name in ("rEaDmE.Md", "Template.md"):
        (arsenal / name).write_text("# Arsenal documentation\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FRONTIER_PULSE_ARSENAL_DIR", raising=False)
    command = ["mcp", "check", "--data-dir", str(data_dir)]

    assert main(command) == 0
    healthy = capsys.readouterr().out
    assert "Arsenal: 0\n" in healthy
    assert "invalid_card" not in healthy

    (arsenal / "broken.md").write_text("# Missing frontmatter\n", encoding="utf-8")
    assert main(command) == 1
    assert "invalid_card: 1\n" in capsys.readouterr().out


def test_mcp_check_prefers_m5_arsenal_with_top_level_and_domain_cards(
    tmp_path, data_dir, monkeypatch, capsys
):
    from frontier_pulse.cli import main

    public = tmp_path / "knowledge" / "arsenal"
    public.mkdir(parents=True)
    (public / "broken.md").write_text("# Missing frontmatter\n", encoding="utf-8")
    private = tmp_path / ".frontier-pulse" / "arsenal"
    domain = private / "ai"
    domain.mkdir(parents=True)
    _card(private, "flat.md", tool_id="flat")
    _card(domain, "m5-tool.md", tool_id="m5-tool")
    (private / ".lock.sqlite3").touch()
    for ignored in (private / ".hidden", domain / "deeper"):
        ignored.mkdir()
        (ignored / "broken.md").write_text("# Missing frontmatter\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FRONTIER_PULSE_ARSENAL_DIR", raising=False)
    command = ["mcp", "check", "--data-dir", str(data_dir)]

    assert main(command) == 0
    assert "Arsenal: 2\n" in capsys.readouterr().out

    assert main([*command, "--arsenal-dir", str(public)]) == 1
    assert "invalid_card: 1\n" in capsys.readouterr().out


def test_get_pulse_overview_and_mcp_check_surface_stale_after_expiry(
    mcp_process, data_dir, tmp_path, capsys
):
    from frontier_pulse.cli import main

    # Shipped bootstrap fixture has stale_after in 2026-11-29 (expired relative to current UTC).
    (expired_reply,) = _exchange(mcp_process(data_dir), [_call(2, "get_pulse_overview", limit=1)])
    expired = _result(expired_reply)
    assert expired["expired"] is True
    assert expired["status"] == "stale"
    assert expired["published_status"] == "fresh"

    assert (
        main(
            [
                "mcp",
                "check",
                "--data-dir",
                str(data_dir),
                "--arsenal-dir",
                str(tmp_path / "absent"),
            ]
        )
        == 0
    )
    expired_out = capsys.readouterr().out
    assert "digest:" in expired_out
    assert "expired" in expired_out
    assert "2026-11-29T07:45:00Z" in expired_out

    # Future stale_after stays non-expired and preserves published status.
    manifest_path = data_dir / "manifest.json"
    manifest = _load(manifest_path)
    for mod in MODULES:
        manifest["domains"][0]["modules"][mod]["stale_after"] = "2099-01-01T00:00:00Z"
    _write(manifest_path, manifest)

    (fresh_reply,) = _exchange(mcp_process(data_dir), [_call(2, "get_pulse_overview", limit=1)])
    fresh = _result(fresh_reply)
    assert fresh["expired"] is False
    assert fresh["status"] == "fresh"
    assert fresh["published_status"] == "fresh"

    assert (
        main(
            [
                "mcp",
                "check",
                "--data-dir",
                str(data_dir),
                "--arsenal-dir",
                str(tmp_path / "absent"),
            ]
        )
        == 0
    )
    fresh_out = capsys.readouterr().out
    assert "expired" not in fresh_out
