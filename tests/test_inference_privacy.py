"""Exercise real HTTP status and debug traces on an isolated loopback server."""

import io
import json
import logging
import os
import sqlite3
import subprocess
import sys
import traceback
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from secrets import token_hex
from threading import Thread
from unittest.mock import patch

import httpx
from test_m3_publication import NOW, seed_batch

from frontier_pulse.config import load_config
from frontier_pulse.decision import DecisionService, Noul, configured_jev
from frontier_pulse.pipeline import publish as publishing
from frontier_pulse.pipeline.llm import LLM, configured_llm
from frontier_pulse.storage.decision_cache import DecisionCache
from frontier_pulse.storage.state_archive import archive_state, validate_state

_KEY_NAMES = ("TYPESAFE_API_KEY", "OPENROUTER_API_KEY", "LLM_API_KEY")
_REASON = "upstream-reason"
_BODY = "upstream-body"
_URL = "upstream.example.invalid"


class _LoopbackTransport(httpx.BaseTransport):
    def __init__(self, port):
        self.transport = httpx.HTTPTransport(trust_env=False)
        self.origin = httpx.URL(f"http://127.0.0.1:{port}")

    def handle_request(self, request):
        # Preserve the selected vendor path and headers while sending only to the local server.
        local = httpx.Request(
            request.method,
            self.origin.copy_with(path=request.url.path),
            headers=request.headers,
            stream=request.stream,
        )
        return self.transport.handle_request(local)

    def close(self):
        self.transport.close()


class _Records(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append((record.name, record.getMessage(), repr(vars(record))))


def _loopback_probe(root):
    secrets = {name: token_hex(20) for name in _KEY_NAMES}
    requests = []
    status = 200

    class Respond(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            requests.append((self.path, status, self.headers["Authorization"]))
            echo = " ".join(secrets.values())
            payload = (
                {"answers": {"risk": {"type": "noul", "noul": 0.2}}, "usage": {"input_tokens": 5}}
                if status == 200
                else {"error": f"{_BODY} Bearer {echo}"}
            )
            body = json.dumps(payload).encode()
            self.send_response(status, None if status == 200 else f"{_REASON} {echo}")
            if status != 200:
                self.send_header("X-Upstream-Error", f"Bearer {echo}")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    console = io.StringIO()
    logging.basicConfig(level=logging.INFO, stream=console)
    logging.getLogger("httpcore").setLevel(logging.DEBUG)
    capture = _Records()
    for logger in ("", "httpx", "httpcore.http11"):
        logging.getLogger(logger).addHandler(capture)

    exceptions = []
    unexpected_errors = 0
    public = []
    database = root / "state.sqlite3"
    cache = DecisionCache(database)
    config = load_config()
    seed_batch(database, config, NOW, ok=True)
    rubric = {"risk": Noul("Is this risky?")}

    with HTTPServer(("127.0.0.1", 0), Respond) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        port = server.server_address[1]
        try:
            os.environ.update(JEV_BASE_URL=f"https://{_URL}/native", LLM_MODEL="fixture")
            os.environ["LLM_BASE_URL"] = f"http://127.0.0.1:{port}/chat"
            os.environ.pop("no_proxy", None)
            os.environ["NO_PROXY"] = "*"
            os.environ.pop("OPENROUTER_API_KEY", None)
            os.environ["TYPESAFE_API_KEY"] = secrets["TYPESAFE_API_KEY"]
            with configured_jev(transport=_LoopbackTransport(port)) as backend:
                seeded = DecisionService(backend, cache).evaluate({}, rubric, "privacy-probe")
                assert seeded is not None

            for status in (401, 500):
                for name in _KEY_NAMES:
                    for variable in _KEY_NAMES:
                        os.environ.pop(variable, None)
                    os.environ[name] = secrets[name]
                    use_llm = name == "LLM_API_KEY"

                    def jev_context(*, enabled=not use_llm):
                        return configured_jev(
                            transport=_LoopbackTransport(port) if enabled else None
                        )

                    try:
                        if use_llm:
                            with configured_llm(True) as llm:
                                llm.complete("Fixture", {}, filter_stage=False)
                        else:
                            with jev_context() as backend:
                                backend.decide({"title": "Synthetic candidate"}, rubric)
                    except (httpx.HTTPError, ValueError) as error:
                        exceptions.extend((repr(error), "".join(traceback.format_exception(error))))
                        unexpected_errors += str(error) != f"Upstream HTTP {status}"
                        unexpected_errors += (
                            error.__cause__ is not None or error.__context__ is not None
                        )
                    else:
                        unexpected_errors += 1

                    # The same error must let the normal pipeline fall back and publish.
                    target = root / f"{name}-{status}"
                    with patch.object(publishing, "configured_jev", jev_context):
                        publishing.publish([config], database, target, use_llm=use_llm)
                    latest = target / "digest" / "latest.json"
                    public.append(json.loads(latest.read_bytes())["analysis_mode"])
        finally:
            server.shutdown()
            thread.join()

    # Ordinary vendor logging outside a protected request must still be available.
    logging.getLogger("httpx").info("outside inference control")
    archive = root / "archive.sqlite3"
    archive_state(database, archive)
    validate_state(archive)
    with closing(sqlite3.connect(database)) as db:
        cache_rows = db.execute("SELECT * FROM decision_cache").fetchall()

    needles = (*secrets.values(), _BODY, _REASON, _URL, "/v1/systemone", "/chat/completions")

    def hits(text):
        return sum(text.count(needle) for needle in needles)

    report = {
        "record_hits": hits(repr(capture.records)),
        "console_hits": hits(console.getvalue()),
        "exception_hits": hits("".join(exceptions)),
        "cache_hits": hits(repr(cache_rows)),
        "export_hits": sum(
            hits(path.read_bytes().decode("utf-8", errors="replace"))
            for path in root.rglob("*")
            if path.is_file() and path != database
        ),
        "safe_errors": unexpected_errors == 0,
        "published_rule_fallbacks": public.count("rules_only"),
        "cache_rows": len(cache_rows),
        "exercised_routes": len(
            {
                (path, code)
                for path, code, auth in requests
                if auth in tuple(f"Bearer {key}" for key in secrets.values()) and code != 200
            }
        ),
        "outside_log_retained": "outside inference control" in console.getvalue(),
    }
    print(json.dumps(report))


def test_inference_401_and_500_echoes_are_private_in_every_channel(tmp_path):
    # The pytest process runs with sockets disabled. The child exercises only loopback HTTP.
    result = subprocess.run(
        [sys.executable, __file__, str(tmp_path)],
        capture_output=True,
        timeout=30,
        check=False,
    )
    # Only these counts come back to pytest, including on a failing reproduction.
    assert result.returncode == 0, "loopback probe failed"
    stderr_written = bool(result.stderr)
    assert not stderr_written
    report = json.loads(result.stdout)
    assert report == {
        "record_hits": 0,
        "console_hits": 0,
        "exception_hits": 0,
        "cache_hits": 0,
        "export_hits": 0,
        "safe_errors": True,
        "published_rule_fallbacks": 6,
        "cache_rows": 1,
        "exercised_routes": 6,
        "outside_log_retained": True,
    }


def test_llm_transport_errors_are_detached_from_original_httpx_error():
    marker = token_hex(20)

    def fail(request):
        raise httpx.ReadTimeout(f"private transport diagnostic {marker}", request=request)

    with httpx.Client(transport=httpx.MockTransport(fail)) as client:
        llm = LLM(client, "https://llm.example.org/private-location", marker, "fixture")
        try:
            llm.complete("Fixture", {}, filter_stage=False)
        except (httpx.HTTPError, ValueError) as error:
            exposed = marker in str(error) or "private-location" in str(error)
            attached = error.__context__ is not None or error.__cause__ is not None
        else:
            raise AssertionError("expected an upstream failure")
    assert not exposed
    assert not attached


def test_llm_intercepts_http_status_errors_from_client_hooks():
    marker = token_hex(20)

    def respond(_request):
        return httpx.Response(500, extensions={"reason_phrase": marker.encode()}, text=marker)

    def require_success(response):
        response.raise_for_status()

    with httpx.Client(
        transport=httpx.MockTransport(respond), event_hooks={"response": [require_success]}
    ) as client:
        llm = LLM(client, "https://llm.example.org/private-location", marker, "fixture")
        try:
            llm.complete("Fixture", {}, filter_stage=False)
        except (httpx.HTTPError, ValueError) as error:
            safe = str(error) == "Upstream HTTP 500"
            attached = error.__context__ is not None or error.__cause__ is not None
        else:
            raise AssertionError("expected an upstream failure")
    assert safe
    assert not attached


def test_inference_secret_eraser_covers_env_and_unrecognized_bearer_values(monkeypatch):
    from frontier_pulse.inference_http import redact_inference_secrets

    secrets = [token_hex(20) for _ in range(len(_KEY_NAMES) + 2)]
    for name, secret in zip(_KEY_NAMES, secrets[:3], strict=True):
        monkeypatch.setenv(name, secret)
    configured, unknown = secrets[-2:]
    text = f"inline {' '.join(secrets[:3])} injected {configured} auth bEaReR {unknown} end"
    cleaned = redact_inference_secrets(text, configured)
    assert not any(secret in cleaned for secret in secrets)
    assert cleaned == (
        "inline [redacted] [redacted] [redacted] injected [redacted] auth [redacted] end"
    )


if __name__ == "__main__":
    _loopback_probe(Path(sys.argv[1]))
