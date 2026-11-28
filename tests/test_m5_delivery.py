import base64
import hmac
import json
import logging
import os
import shutil
import socket
import subprocess
import traceback
from contextlib import contextmanager
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import quote
from uuid import uuid4

import httpx
import pytest
import yaml
from test_m3_publication import NOW, seed_batch
from test_m3_workflow import _bash

from frontier_pulse.cli import main
from frontier_pulse.config import load_config
from frontier_pulse.pipeline.publish import publish

ENV = (
    "FEISHU_WEBHOOK_URL",
    "FEISHU_WEBHOOK_SECRET",
    "WECOM_WEBHOOK_URL",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "HEPTABASE_EXPORT_DIR",
)
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def clean_delivery_environment(monkeypatch):
    for key in ENV:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def publication(tmp_path):
    root, db = tmp_path / "published", tmp_path / "source.sqlite3"
    config = load_config()
    seed_batch(db, config, NOW, ok=True)
    publish([config], db, root)
    return root


@pytest.fixture
def deliver(publication, tmp_path):
    def invoke(*args):
        return main(
            [
                "deliver",
                "--out-dir",
                str(publication),
                "--ledger",
                str(tmp_path / "ledger.sqlite3"),
                *map(str, args),
            ]
        )

    return invoke


def _mount(monkeypatch, transport):
    original = httpx.Client.__init__

    def init(client, *args, **kwargs):
        original(client, *args, **(kwargs | {"transport": transport}))

    monkeypatch.setattr(httpx.Client, "__init__", init)


def _configure(monkeypatch, channel):
    synthetic = uuid4().hex
    if channel == "feishu":
        url = f"https://feishu.example.org/hook/{synthetic}"
        secret = uuid4().hex
        monkeypatch.setenv("FEISHU_WEBHOOK_URL", url)
        monkeypatch.setenv("FEISHU_WEBHOOK_SECRET", secret)
        return url, synthetic, secret
    if channel == "wecom":
        url = f"https://wecom.example.org/hook?key={synthetic}"
        monkeypatch.setenv("WECOM_WEBHOOK_URL", url)
        return url, synthetic
    synthetic = f"123456789:{synthetic}"
    chat = "@fixture_" + uuid4().hex
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", synthetic)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", chat)
    return f"https://api.telegram.org/bot{synthetic}/sendMessage", synthetic, chat


def _long_digest(root, title_prefix="示例😀[A&B] <at user_id=all>", size=500):
    target = root / "digest/latest.json"
    payload = json.loads(target.read_bytes())
    assert payload["items"]
    item = payload["items"][0]
    item["title"] = title_prefix
    item["summary"] = "长篇测试摘要😀" * size
    item["evidence"] = [next(row for row in item["evidence"] if row["kind"] == "primary")]
    item["evidence"][0]["source_url"] = "https://example.org/evidence/" + "p" * 600
    payload["items"] = [
        item | {"rank": rank, "id": f"sample-item-{rank:02d}"} for rank in range(1, 11)
    ]
    payload["daily_limit"] = 10
    payload["alerts"] = []
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return item


def test_unconfigured_delivery_needs_no_archive_or_ledger(tmp_path, capsys):
    ledger = tmp_path / "ledger.sqlite3"
    assert main(["deliver", "--out-dir", str(tmp_path / "missing"), "--ledger", str(ledger)]) == 0
    assert {row["channel"]: row["status"] for row in json.loads(capsys.readouterr().out)} == {
        channel: "skipped_unconfigured" for channel in ("feishu", "wecom", "telegram", "heptabase")
    }
    assert not ledger.exists()


def test_dry_run_has_full_redacted_payloads_without_side_effects(
    publication, deliver, tmp_path, monkeypatch, capsys
):
    credentials = [
        value
        for channel in ("feishu", "wecom", "telegram")
        for value in _configure(monkeypatch, channel)
    ]
    item = _long_digest(publication, title_prefix=f"演示 {credentials[2]}")
    export_dir = tmp_path / "heptabase"

    def forbidden(*args, **kwargs):
        pytest.fail("dry run opened a transport or started a process")

    monkeypatch.setattr(httpx.Client, "__init__", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    assert deliver("--dry-run", "--heptabase-dir", export_dir) == 0
    captured = capsys.readouterr()
    assert not any(value in captured.out + captured.err for value in credentials)
    results = {row["channel"]: row for row in json.loads(captured.out)}
    assert set(results) == {"feishu", "wecom", "telegram", "heptabase"}
    for row in results.values():
        assert row["status"] == "dry_run"
        payload = json.dumps(row["preview"], ensure_ascii=False)
        assert "2026-11-28" in payload and "信源健康" in payload
        assert item["evidence"][0]["source_url"] in payload
    assert results["telegram"]["preview"][0]["chat_id"] == "[redacted]"
    assert results["feishu"]["preview"][0]["sign"] == "[redacted]"
    assert not (tmp_path / "ledger.sqlite3").exists()
    assert not export_dir.exists()
    assert deliver("--channel", "heptabase", "--heptabase-cli", "--dry-run") == 0


def test_feishu_signed_rich_text_has_alerts_evidence_and_health(
    publication, deliver, monkeypatch, capsys
):
    url, _, secret = _configure(monkeypatch, "feishu")
    digest_file = publication / "digest/latest.json"
    payload = json.loads(digest_file.read_bytes())
    item = payload["items"][0]
    payload["alerts"] = [
        {
            "id": "sample-alert",
            "kind": "new_leader",
            "digest_item_id": item["id"],
            "title": "测试榜首变化",
            "summary": "测试证据摘要",
            "baseline": "昨日同组",
            "evidence": item["evidence"],
        }
    ]
    digest_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    requests = []

    def vendor(request):
        requests.append(request)
        return httpx.Response(200, json={"code": 0, "msg": "success"})

    _mount(monkeypatch, httpx.MockTransport(vendor))
    assert deliver("--channel", "feishu") == 0
    (request,) = requests
    assert request.method == "POST" and str(request.url) == url
    data = json.loads(request.content)
    assert data["timestamp"].isdigit()
    expected = hmac.digest(f"{data['timestamp']}\n{secret}".encode(), b"", "sha256")
    assert data["sign"] == base64.b64encode(expected).decode()
    assert data["msg_type"] == "post"
    note = data["content"]["post"]["zh_cn"]
    fragments = [value for line in note["content"] for value in line]
    text = "\n".join(fragment["text"] for fragment in fragments)
    assert "测试榜首变化" in text and "昨日同组" in text and "信源健康" in text
    assert any(fragment.get("href") == item["evidence"][0]["source_url"] for fragment in fragments)
    assert json.loads(capsys.readouterr().out)[0]["status"] == "sent"


@pytest.mark.parametrize("channel", ["wecom", "telegram"])
def test_multibyte_digest_segments_preserve_entries_and_links(
    channel, publication, deliver, monkeypatch, capsys
):
    _configure(monkeypatch, channel)
    item = _long_digest(publication)
    requests = []

    def vendor(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"errcode": 0} if channel == "wecom" else {"ok": True})

    _mount(monkeypatch, httpx.MockTransport(vendor))
    assert deliver("--channel", channel) == 0
    assert len(requests) > 1
    if channel == "wecom":
        parts = [msg["markdown"]["content"] for msg in requests if msg["msgtype"] == "markdown"]
        assert all(len(part.encode("utf-8")) <= 4096 for part in parts)
        assert r"\[A&B\]" in parts[0] or r"\[A&amp;B\]" in parts[0]
    else:
        parts = [msg["text"] for msg in requests if msg["parse_mode"] == "HTML"]
        assert all(len(part.encode("utf-16-le")) // 2 <= 4096 for part in parts)
        assert "[A&amp;B] &lt;at user_id=all&gt;" in parts[0]
        assert all(part.count("<a ") == part.count("</a>") for part in parts)
    assert len(parts) == len(requests)
    assert all("<at user_id=all>" not in part for part in parts)
    assert sum(part.count(item["evidence"][0]["source_url"]) for part in parts) == 10
    assert sum(part.count("示例😀") for part in parts) == 10
    assert json.loads(capsys.readouterr().out)[0]["parts"] == len(parts)


def test_ledger_resumes_failed_part_and_force_starts_over(
    publication, deliver, monkeypatch, capsys
):
    _configure(monkeypatch, "wecom")
    _long_digest(publication)
    requests = []

    def vendor(request):
        requests.append(request.content)
        return httpx.Response(500 if len(requests) == 2 else 200, json={"errcode": 0})

    _mount(monkeypatch, httpx.MockTransport(vendor))
    assert deliver("--channel", "wecom") == 1
    assert json.loads(capsys.readouterr().out)[0]["detail"] == "HTTP 500"
    assert deliver("--channel", "wecom") == 0
    count = len(requests)
    assert requests[0] != requests[1] == requests[2]
    assert json.loads(capsys.readouterr().out)[0]["status"] == "sent"
    assert deliver("--channel", "wecom") == 0
    assert len(requests) == count
    assert json.loads(capsys.readouterr().out)[0]["status"] == "skipped_duplicate"
    assert deliver("--channel", "wecom", "--force") == 0
    assert requests[count:] == requests[:2] + requests[3:count]


def test_ledger_does_not_suppress_a_new_snapshot(publication, deliver, tmp_path, capsys):
    export_dir = tmp_path / "notes"
    args = ("--channel", "heptabase", "--heptabase-dir", export_dir)
    assert deliver(*args) == 0
    assert json.loads(capsys.readouterr().out)[0]["status"] == "sent"
    assert deliver(*args) == 0
    assert json.loads(capsys.readouterr().out)[0]["status"] == "skipped_duplicate"
    assert len(list(export_dir.glob("*.md"))) == 1
    config = load_config()
    db = tmp_path / "source.sqlite3"
    seed_batch(db, config, NOW + timedelta(days=1), ok=True)
    publish([config], db, publication)
    assert deliver(*args) == 0
    notes = sorted(export_dir.glob("*.md"))
    assert len(notes) == 2
    front, content = notes[0].read_text(encoding="utf-8").split("\n---\n", 1)
    metadata = yaml.safe_load(front.removeprefix("---\n"))
    assert str(metadata["date"]) == "2026-11-28" and "frontier-pulse" in metadata["tags"]
    assert "今日精选" in content and "信源健康" in content and "https://" in content


def test_heptabase_cli_requires_flag_and_receives_only_the_markdown_body(
    deliver, tmp_path, monkeypatch
):
    export_dir = tmp_path / "notes"
    monkeypatch.setenv("HEPTABASE_EXPORT_DIR", str(export_dir))
    monkeypatch.setattr("shutil.which", lambda arg: arg)
    created = []

    def fake_cli(args, *, cwd, **kwargs):
        assert args[:4] == ["heptabase", "note", "create", "--content-file"]
        created.append((Path(cwd) / args[4]).read_text(encoding="utf-8"))
        return subprocess.CompletedProcess(args, 0, stdout=b'{"id":"fixture","title":"Pulse"}')

    monkeypatch.setattr(subprocess, "run", fake_cli)
    assert deliver("--channel", "heptabase") == 0
    assert not created and len(list(export_dir.glob("*.md"))) == 1
    assert deliver("--channel", "heptabase", "--heptabase-cli", "--force") == 0
    assert len(created) == 1 and created[0].startswith("# Frontier Pulse")


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/hook",
        "https://user@example.org/hook",
        "https://example.org/#key",
    ],
)
def test_webhook_refuses_unsafe_urls_without_connecting(url, deliver, monkeypatch, capsys):
    monkeypatch.setenv("WECOM_WEBHOOK_URL", url)
    _mount(monkeypatch, httpx.MockTransport(lambda _: pytest.fail("unsafe URL was requested")))
    assert deliver("--channel", "wecom") == 1
    output = capsys.readouterr().out
    assert json.loads(output)[0]["detail"] == "invalid webhook URL"
    assert url not in output


@pytest.mark.parametrize("reply", [307, 200])
def test_redirect_or_provider_error_is_not_acknowledged(reply, deliver, monkeypatch, capsys):
    url, key = _configure(monkeypatch, "wecom")
    requests = []

    def vendor(request):
        requests.append(str(request.url))
        return httpx.Response(
            reply,
            headers={"Location": "https://other.example.org/"},
            json={"errcode": 40101, "errmsg": url},
        )

    _mount(monkeypatch, httpx.MockTransport(vendor))
    assert deliver("--channel", "wecom") == 1
    captured = capsys.readouterr()
    assert requests == [url]
    assert key not in captured.out + captured.err
    assert json.loads(captured.out)[0]["status"] == "failed"


def test_manifest_mismatch_cannot_send_or_create_notes(publication, deliver, tmp_path, capsys):
    path = publication / "digest/latest.json"
    payload = json.loads(path.read_bytes())
    payload["snapshot_id"] = "different-revision"
    path.write_text(json.dumps(payload), encoding="utf-8")
    notes = tmp_path / "notes"
    assert deliver("--heptabase-dir", notes) == 1
    assert "match manifest" in capsys.readouterr().err
    assert not notes.exists()
    assert not (tmp_path / "ledger.sqlite3").exists()


def test_preview_redacts_encoded_credentials_in_public_text(
    publication, deliver, monkeypatch, capsys
):
    _, token, _ = _configure(monkeypatch, "telegram")
    encoded = quote(token, safe="").lower()
    _long_digest(publication, title_prefix=f"示例 {encoded}")
    assert deliver("--channel", "telegram", "--dry-run") == 0
    output = capsys.readouterr().out
    assert token not in output and encoded not in output
    assert "[redacted]" in json.loads(output)[0]["preview"][0]["text"]


@pytest.mark.parametrize("secret_length", [7, 8, 32])
def test_dry_run_redacts_telegram_token_components(
    secret_length, publication, deliver, monkeypatch, capsys
):
    bot_id = "123456789"
    secret = uuid4().hex[:secret_length] if secret_length >= 8 else "1234567"
    token = f"{bot_id}:{secret}"
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", token)
    digest_file = publication / "digest/latest.json"
    digest = json.loads(digest_file.read_bytes())
    item = digest["items"][0]
    item["title"] = f"Standalone {secret}"
    item["summary"] = f"Full {token} Wrapped bot{token} Count {bot_id}"
    digest_file.write_text(json.dumps(digest), encoding="utf-8")

    assert deliver("--dry-run") == 0
    results = json.loads(capsys.readouterr().out)
    assert len(results) == 4
    for row in results:
        preview = json.dumps(row["preview"])
        channel = row["channel"]
        assert f"Count {bot_id}" in preview
        token_hidden = token not in preview and "Full " in preview
        wrapped_hidden = "Wrapped bot" not in preview and "Wrapped " in preview
        standalone_preserved = f"Standalone {secret}" in preview
        assert token_hidden, f"{channel} exposed the fixture token"
        assert standalone_preserved == (secret_length < 8), f"{channel} mishandled the suffix"
        assert wrapped_hidden, f"{channel} preserved the bot prefix on a fixture token"


def test_long_domain_cannot_overflow_the_message_header(publication, deliver, capsys):
    domain = "q" * 4100
    manifest_path = publication / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    entry = manifest["domains"][0]
    reference = entry["modules"]["digest"]
    reference["path"] = reference["path"].replace(
        f"snapshots/{entry['domain']}/", f"snapshots/{domain}/"
    )
    manifest["default_domain"] = entry["domain"] = domain
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    digest_path = publication / "digest/latest.json"
    digest = json.loads(digest_path.read_bytes())
    digest["domain"] = domain
    digest_path.write_text(json.dumps(digest), encoding="utf-8")

    assert deliver("--channel", "wecom", "--channel", "telegram", "--dry-run") == 0
    wecom, telegram = json.loads(capsys.readouterr().out)
    assert all(len(body["markdown"]["content"].encode()) <= 4096 for body in wecom["preview"])
    assert all(len(body["text"]) <= 4096 for body in telegram["preview"])


def test_failed_channel_does_not_block_other_channel(deliver, monkeypatch, capsys):
    feishu_url, _, _ = _configure(monkeypatch, "feishu")
    wecom_url, _ = _configure(monkeypatch, "wecom")
    requests = []

    def vendor(request):
        requests.append(str(request.url))
        if str(request.url) == feishu_url:
            raise httpx.ConnectError(feishu_url, request=request)
        return httpx.Response(200, json={"errcode": 0})

    _mount(monkeypatch, httpx.MockTransport(vendor))
    assert deliver("--channel", "feishu", "--channel", "wecom") == 1
    output = capsys.readouterr().out
    assert feishu_url not in output and wecom_url not in output
    assert [item["status"] for item in json.loads(output)] == ["failed", "sent"]
    assert requests == [feishu_url, wecom_url]


@contextmanager
def _echo_vendor(status, echo):
    class Vendor(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            body = json.dumps({"error": echo}).encode()
            self.send_response_only(status, echo)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Vendor) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join()


@pytest.fixture
def allow_test_loopback(request, monkeypatch):
    if request.config.getoption("--disable-socket", default=False):
        import pytest_socket

        pytest_socket.enable_socket()
    connect = socket.socket.connect

    def loopback_only(sock, address):
        assert address[0] == "127.0.0.1", "only the test loopback server may be reached"
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", loopback_only)


@pytest.mark.parametrize("channel", ["feishu", "wecom", "telegram"])
@pytest.mark.parametrize("status", [401, 500])
def test_echoed_credentials_never_reach_logs_output_exceptions_or_ledger(
    channel, status, deliver, tmp_path, monkeypatch, caplog, capsys, allow_test_loopback
):
    credentials = _configure(monkeypatch, channel)
    if channel == "telegram":
        token = credentials[1]
        credentials += (f"bot{token}", token.partition(":")[2])
    caplog.set_level(logging.DEBUG)
    seen = []

    class Capture(logging.Handler):
        def emit(self, record):
            seen.extend([self.format(record), repr(record.__dict__)])

    handler = Capture()
    loggers = [logging.getLogger(name) for name in ("httpx", "httpcore.http11")]
    for logger in loggers:
        logger.addHandler(handler)
    try:
        with _echo_vendor(status, " ".join(credentials)) as port:

            class LoopbackTransport(httpx.HTTPTransport):
                def handle_request(self, request):
                    request.url = request.url.copy_with(scheme="http", host="127.0.0.1", port=port)
                    return super().handle_request(request)

            real_client = httpx.Client
            _mount(monkeypatch, LoopbackTransport(trust_env=False))
            assert deliver("--channel", channel) == 1
            from frontier_pulse.delivery.transport import DeliveryError, post_json

            # Exercise the exception boundary directly as well as through the public command.
            with real_client(trust_env=False) as client, pytest.raises(DeliveryError) as error:
                post_json(client, credentials[0], {"text": "fixture"}, lambda _: True)
    finally:
        for logger in loggers:
            logger.removeHandler(handler)

    captured = capsys.readouterr()
    assert json.loads(captured.out)[0]["detail"] == f"HTTP {status}"
    assert error.value.__context__ is None and error.value.__cause__ is None
    assert {record.levelno for record in caplog.records if record.name.startswith("http")} >= {
        logging.DEBUG,
        logging.INFO,
    }
    assert seen
    outputs = captured.out + captured.err + caplog.text + "\n".join(seen)
    outputs += "".join(traceback.format_exception(error.value))
    outputs += (tmp_path / "ledger.sqlite3").read_bytes().decode("utf-8", errors="replace")
    leaked = [index for index, value in enumerate(credentials) if value in outputs]
    assert not leaked, "fixture credentials escaped the boundary"


def test_notify_workflow_uses_validated_artifact_and_has_no_repository_permissions():
    workflows = ROOT / ".github/workflows"
    daily, weekly = (
        yaml.safe_load((workflows / f"{cadence}-pulse.yml").read_bytes())
        for cadence in ("daily", "weekly")
    )
    notification = daily["jobs"].get("notify_digest")
    assert notification is not None, "a publication must have an independent notification job"
    assert notification["needs"] == ["collect_and_stage", "publish_data"]
    assert notification["permissions"] == {}
    assert "needs.publish_data.outputs.commit_sha != ''" in notification["if"]
    assert "inputs.dry_run != true" in notification["if"]
    assert "needs.collect_and_stage.outputs.notify_artifact_name" in str(notification)
    assert all("actions/checkout" not in step.get("uses", "") for step in notification["steps"])
    assert "PAGES_DISPATCH_TOKEN" not in str(notification)
    assert "LLM_API_KEY" not in str(notification)
    assert weekly["jobs"]["archive"]["uses"].endswith("/daily-pulse.yml")
    for name in ENV[:-1]:
        assert daily["on"]["workflow_call"]["secrets"][name] == {"required": False}
        assert weekly["jobs"]["archive"]["secrets"][name] == "${{ secrets." + name + " }}"
        assert name not in str(daily["jobs"]["collect_and_stage"])
        assert name not in str(daily["jobs"]["publish_data"])


@pytest.mark.parametrize("digest_changed", [False, True])
def test_notify_snapshot_bundle_contains_only_public_digest_files(
    tmp_path, publication, digest_changed
):
    bash, git = _bash(), shutil.which("git")
    if not bash or not git:
        pytest.skip("Bash and Git are required to exercise the workflow")
    code, archive = tmp_path / "code", tmp_path / "archive"
    code.mkdir()
    publication.rename(archive)
    private = archive / "knowledge/arsenal/card.md"
    private.parent.mkdir(parents=True)
    private.write_text("Synthetic private card", encoding="utf-8")
    subprocess.run([git, "init", "--quiet", str(archive)], check=True, capture_output=True)
    paths = ["manifest.json", "knowledge/arsenal/card.md"]
    if digest_changed:
        paths.append("digest/latest.json")
    subprocess.run([git, "-C", str(archive), "add", "--", *paths], check=True, capture_output=True)

    daily = yaml.safe_load((ROOT / ".github/workflows/daily-pulse.yml").read_bytes())
    steps = daily["jobs"]["collect_and_stage"]["steps"]
    script = tmp_path / "bundle.sh"
    script.write_text(
        next(step["run"] for step in steps if step.get("id") == "notify_bundle"),
        encoding="utf-8",
        newline="\n",
    )
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    uv = mock_bin / "uv"
    uv.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        'if [[ "$1" == build ]]; then touch "${@: -1}/fixture.whl";\n'
        'elif [[ "$1" == export ]]; then touch "${@: -1}"; else exit 1; fi\n',
        encoding="utf-8",
        newline="\n",
    )
    uv.chmod(0o755)
    output = tmp_path / "outputs.txt"
    env = os.environ | {
        "PATH": os.pathsep.join((str(mock_bin), os.environ["PATH"])),
        "RUNNER_TEMP": tmp_path.as_posix(),
        "GITHUB_OUTPUT": output.as_posix(),
        "GITHUB_RUN_ID": "42",
        "GITHUB_RUN_ATTEMPT": "1",
    }
    subprocess.run([bash, str(script)], cwd=code, env=env, check=True, capture_output=True)
    snapshot = tmp_path / "pulse-notify/snapshot"
    if digest_changed:
        assert output.read_text(encoding="utf-8") == "artifact_name=pulse-notify-42-1\n"
        assert {
            path.relative_to(snapshot).as_posix() for path in snapshot.rglob("*") if path.is_file()
        } == {
            "manifest.json",
            "digest/latest.json",
        }
        assert (snapshot / "digest/latest.json").read_bytes() == (
            archive / "digest/latest.json"
        ).read_bytes()
    else:
        assert not output.exists() and not snapshot.exists()
