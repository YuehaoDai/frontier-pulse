import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import httpx
import pytest


@pytest.fixture(autouse=True)
def decision_environment(monkeypatch):
    for name in (
        "TYPESAFE_API_KEY",
        "OPENROUTER_API_KEY",
        "JEV_BASE_URL",
        "JEV_MODEL",
        "JEV_OPENROUTER_MODEL",
        "JEV_INPUT_USD_PER_MILLION",
        "JEV_OUTPUT_USD_PER_MILLION",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def questions():
    from frontier_pulse.decision import Choice, Noul, Score

    return {
        "risk": Noul("Is this risky?"),
        "category": Choice("Choose a category", {"coding": "Engineering", "other": "Other"}),
        "novelty": Score("Novelty", ("Routine", "Material", "Breakthrough")),
    }


def answer_payload():
    return {
        "model": "jev-1.13.0",
        "answers": {
            "risk": {"type": "noul", "noul": 0.6},
            "category": {
                "type": "choice",
                "choice": "coding",
                "confidence": 0.8,
                "probabilities": {"coding": 0.9, "other": 0.1},
            },
            "novelty": {
                "type": "score",
                "score": 1.7,
                "confidence": 0.7,
                "legend": {"0": "Routine", "1": "Material", "2": "Breakthrough"},
                "probabilities": {"0": 0.0, "1": 0.3, "2": 0.7},
            },
        },
        "usage": {"input_tokens": 400, "output_tokens": 20},
    }


@pytest.mark.parametrize(
    ("config", "url", "model", "key_kind"),
    [
        (
            {"TYPESAFE_API_KEY": "fixture-native", "OPENROUTER_API_KEY": "fixture-router"},
            "https://api.typesafe.ai/v1/systemone",
            "jev-latest",
            "TYPESAFE_API_KEY",
        ),
        (
            {"OPENROUTER_API_KEY": "fixture-router"},
            "https://openrouter.ai/api/v1/systemone",
            "typesafe/jev-1.13",
            "OPENROUTER_API_KEY",
        ),
        (
            {
                "TYPESAFE_API_KEY": "fixture-native",
                "JEV_BASE_URL": "https://gateway.example.org/typed/",
                "JEV_MODEL": "jev-1.13.0",
            },
            "https://gateway.example.org/typed/v1/systemone",
            "jev-1.13.0",
            "TYPESAFE_API_KEY",
        ),
        (
            {"OPENROUTER_API_KEY": "fixture-router", "JEV_OPENROUTER_MODEL": "typesafe/jev-1.14"},
            "https://openrouter.ai/api/v1/systemone",
            "typesafe/jev-1.14",
            "OPENROUTER_API_KEY",
        ),
    ],
)
def test_system_one_uses_documented_wire_protocol(
    monkeypatch, questions, config, url, model, key_kind
):
    from frontier_pulse.decision import configured_jev

    for name, value in config.items():
        monkeypatch.setenv(name, value)

    def respond(request):
        assert request.method == "POST"
        assert str(request.url) == url
        assert request.headers["Authorization"] == f"Bearer {config[key_kind]}"
        assert json.loads(request.content) == {
            "model": model,
            "state": {"title": "A release"},
            "questions": {
                "risk": {"type": "noul", "instructions": "Is this risky?"},
                "category": {
                    "type": "choice",
                    "instructions": "Choose a category",
                    "criteria": {"coding": "Engineering", "other": "Other"},
                },
                "novelty": {
                    "type": "score",
                    "instructions": "Novelty",
                    "criteria": ["Routine", "Material", "Breakthrough"],
                },
            },
        }
        return httpx.Response(200, json=answer_payload())

    with configured_jev(transport=httpx.MockTransport(respond)) as backend:
        assert backend is not None
        assert backend.model == model
        assert config[key_kind] not in repr(backend)
        result = backend.decide({"title": "A release"}, questions)
    assert result.answers["risk"].noul == 0.6
    assert result.answers["category"].choice == "coding"
    assert result.answers["novelty"].score == 1.7
    assert (result.input_tokens, result.output_tokens) == (400, 20)


@pytest.mark.parametrize(
    ("path", "invalid"),
    [
        (("risk", "noul"), 1.01),
        (("risk", "noul"), True),
        (("risk", "noul"), "0.6"),
        (("category", "choice"), "invented"),
        (("category", "confidence"), -0.1),
        (("category", "probabilities"), {"coding": 0.9, "invented": 0.1}),
        (("novelty", "score"), 2.01),
        (("novelty", "score"), float("nan")),
        (("novelty", "confidence"), False),
        (("novelty", "probabilities"), {"0": 0.0, "1": 1.1, "2": 0.0}),
        (("risk", "type"), "choice"),
    ],
)
def test_invalid_typed_answers_fall_back_without_caching(
    monkeypatch, tmp_path, questions, path, invalid
):
    from frontier_pulse.decision import DecisionService, configured_jev
    from frontier_pulse.storage.decision_cache import DecisionCache

    monkeypatch.setenv("TYPESAFE_API_KEY", "fixture-native")
    payload = answer_payload()
    payload["answers"][path[0]][path[1]] = invalid
    path = tmp_path / "state.sqlite3"
    cache = DecisionCache(path)
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text=json.dumps(payload)))
    with configured_jev(transport=transport) as backend:
        service = DecisionService(backend, cache)
        assert service.evaluate({"title": "A release"}, questions, "rubric-v1") is None
    assert service.stats.failures == 1
    assert service.stats.calls == 1
    assert not path.exists()


@pytest.mark.parametrize(("status", "attempts"), [(429, 3), (529, 3), (401, 1), (422, 1), (503, 1)])
def test_retry_only_transient_statuses_and_hide_provider_body(
    monkeypatch, caplog, questions, status, attempts
):
    from frontier_pulse.decision import DecisionError, configured_jev

    key = "fixture-native-authorization"
    monkeypatch.setenv("TYPESAFE_API_KEY", key)
    sleeps, requests = [], []
    monkeypatch.setattr("frontier_pulse.decision.jev.time.sleep", sleeps.append)

    def respond(request):
        requests.append(request.url.path)
        return httpx.Response(status, json={"error": key})

    with configured_jev(transport=httpx.MockTransport(respond)) as backend:
        with pytest.raises(DecisionError) as failure:
            backend.decide({"title": "A release"}, questions)
        assert key not in str(failure.value) + caplog.text
        assert failure.value.__cause__ is None
    assert len(requests) == attempts
    assert sleeps == [0.25, 0.5][: attempts - 1]


def test_temporary_network_failure_retries_to_success(monkeypatch, questions):
    from frontier_pulse.decision import configured_jev

    monkeypatch.setenv("TYPESAFE_API_KEY", "fixture-native")
    delays = []
    monkeypatch.setattr("frontier_pulse.decision.jev.time.sleep", delays.append)

    def respond(request):
        if not delays:
            raise httpx.ReadTimeout("fixture timeout", request=request)
        return httpx.Response(200, json=answer_payload())

    with configured_jev(transport=httpx.MockTransport(respond)) as backend:
        assert backend.decide({"title": "A release"}, questions).answers["risk"].noul == 0.6
    assert delays == [0.25]


def test_oversized_json_integer_degrades_without_disclosing_upstream_text(
    monkeypatch, tmp_path, questions
):
    from frontier_pulse.decision import DecisionService, configured_jev
    from frontier_pulse.storage.decision_cache import DecisionCache

    monkeypatch.setenv("TYPESAFE_API_KEY", "synthetic")
    body = json.dumps(answer_payload()).replace(
        '"input_tokens": 400', '"input_tokens": ' + "7" * 5000
    )
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text=body))
    with configured_jev(transport=transport) as backend:
        service = DecisionService(backend, DecisionCache(tmp_path / "state.db"))
        assert service.evaluate({}, questions, "rubric-v1") is None
    assert service.stats.failures == 1


def test_zero_keys_and_invalid_endpoint_never_send(monkeypatch, questions):
    from frontier_pulse.decision import DecisionError, configured_jev

    def deny(_):
        pytest.fail("a request left the configured endpoint boundary")

    transport = httpx.MockTransport(deny)
    with configured_jev(transport=transport) as backend:
        assert backend is None
    monkeypatch.setenv("TYPESAFE_API_KEY", "fixture-native")
    monkeypatch.setenv("JEV_BASE_URL", "http://example.org")
    with configured_jev(transport=transport) as backend, pytest.raises(DecisionError):
        backend.decide({"title": "A release"}, questions)


def test_cache_uses_canonical_keys_and_keeps_only_typed_results(monkeypatch, tmp_path, questions):
    from frontier_pulse.decision import DecisionService, configured_jev, decision_key
    from frontier_pulse.storage.decision_cache import DecisionCache
    from frontier_pulse.storage.state_archive import archive_state, validate_state

    monkeypatch.setenv("TYPESAFE_API_KEY", "fixture-native")
    monkeypatch.setenv("JEV_OUTPUT_USD_PER_MILLION", "1")
    database = tmp_path / "state.sqlite3"
    cache = DecisionCache(database)
    requests = []

    def respond(request):
        state = json.loads(request.content)["state"]
        assert "author@example.org" not in json.dumps(state)
        requests.append(state)
        payload = answer_payload()
        payload["untrusted"] = "ignored@example.org"
        payload["answers"]["category"]["untrusted"] = "live input must not be stored"
        return httpx.Response(200, json=payload)

    state = {"title": "A release", "summary": "Report to author@example.org"}
    reordered = dict(reversed(list(state.items())))
    reordered_questions = dict(reversed(list(questions.items())))
    with configured_jev(transport=httpx.MockTransport(respond)) as backend:
        cold = DecisionService(backend, cache)
        warm = DecisionService(backend, DecisionCache(database), max_items=0)
        first = cold.evaluate(state, questions, "rubric-v1")
        assert warm.evaluate(reordered, reordered_questions, "rubric-v1").answers == first.answers
        assert warm.evaluate(state, questions, "rubric-v2") is None
    assert len(requests) == 1
    assert (warm.stats.hits, warm.stats.calls, warm.stats.budget_skips) == (1, 0, 1)
    assert requests[0]["summary"] == "Report to [redacted-email]"
    assert decision_key(state, questions, "jev-1.13", "rubric-v1") != decision_key(
        state, questions, "jev-1.14", "rubric-v1"
    )
    with closing(sqlite3.connect(database)) as db:
        key, result, model, rubric, tokens, cost = db.execute(
            "SELECT * FROM decision_cache"
        ).fetchone()
    assert len(key) == 64 and model == "jev-latest" and rubric == "rubric-v1"
    assert tokens == 400 and cost == pytest.approx((400 * 0.042 + 20) / 1_000_000)
    assert json.loads(result)["category"] == {
        "type": "choice",
        "choice": "coding",
        "confidence": 0.8,
    }
    archive, restored = tmp_path / "archive.sqlite3", tmp_path / "restored.sqlite3"
    archive_state(database, archive)
    validate_state(archive)
    archive_state(archive, restored)
    assert archive.read_bytes() == restored.read_bytes()
    for untrusted in (b"A release", b"author@example.org", b"ignored@example.org", b"live input"):
        assert untrusted not in archive.read_bytes()


def test_cache_rejects_pii_and_unstructured_database_rows(monkeypatch, tmp_path, questions):
    from frontier_pulse.decision import DecisionService, configured_jev
    from frontier_pulse.publication.validate import PublishError
    from frontier_pulse.storage.decision_cache import DecisionCache
    from frontier_pulse.storage.state_archive import archive_state

    monkeypatch.setenv("TYPESAFE_API_KEY", "fixture-native")
    database, archive = tmp_path / "state.sqlite3", tmp_path / "archive.sqlite3"
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=answer_payload()))
    with configured_jev(transport=transport) as backend:
        DecisionService(backend, DecisionCache(database)).evaluate({}, questions, "rubric-v1")
    archive_state(database, archive)
    valid = archive.read_bytes()
    for extra in ("private document", "author@example.org"):
        with closing(sqlite3.connect(database)) as db, db:
            db.execute(
                "UPDATE decision_cache SET result_json = json_set(result_json, '$.raw', ?)",
                (extra,),
            )
        with pytest.raises(PublishError):
            archive_state(database, archive)
        assert archive.read_bytes() == valid


def test_decision_archive_is_byte_identical_across_process_hash_seeds(tmp_path):
    script = tmp_path / "canonical.py"
    script.write_text(
        """
import sys
from pathlib import Path

from frontier_pulse.decision import Choice, DecisionResult, DecisionService
from frontier_pulse.decision.models import ChoiceAnswer
from frontier_pulse.storage.decision_cache import DecisionCache
from frontier_pulse.storage.state_archive import archive_state

class FixedBackend:
    model = "fixture-jev"

    def decide(self, state, questions):
        return DecisionResult({"category": ChoiceAnswer("alpha", 0.7)}, 200)

directory = Path(sys.argv[1])
database = directory / "state.sqlite"
service = DecisionService(FixedBackend(), DecisionCache(database))
labels = ("alpha", "beta", "gamma")
for label in sorted(labels, key=hash):
    choices = {option: option.upper() for option in sorted(labels, key=hash)}
    state = {field: label for field in sorted(("title", "summary", "domain"), key=hash)}
    service.evaluate(state, {"category": Choice("Classify", choices)}, "rubric-v1")
archive_state(database, directory / "archive.sqlite")
""",
        encoding="utf-8",
    )
    for seed in ("1", "77", "341"):
        directory = tmp_path / seed
        directory.mkdir()
        subprocess.run(
            [sys.executable, str(script), str(directory)],
            check=True,
            capture_output=True,
            cwd=Path.cwd(),
            env={**os.environ, "PYTHONHASHSEED": seed},
        )
    assert (
        (tmp_path / "1/archive.sqlite").read_bytes()
        == (tmp_path / "77/archive.sqlite").read_bytes()
        == (tmp_path / "341/archive.sqlite").read_bytes()
    )


@pytest.mark.parametrize("status_code", [402, 404])
def test_provider_wide_http_errors_expose_status_and_trip_circuit_breaker_immediately(
    monkeypatch, tmp_path, questions, status_code
):
    from frontier_pulse.decision import DecisionError, DecisionService, configured_jev
    from frontier_pulse.storage.decision_cache import DecisionCache

    secret = "fixture-secret-typesafe-key"
    monkeypatch.setenv("TYPESAFE_API_KEY", secret)
    calls = []

    def respond(request):
        calls.append(str(request.url))
        return httpx.Response(status_code, json={"error": f"billing/model error {secret}"})

    with configured_jev(transport=httpx.MockTransport(respond)) as backend:
        with pytest.raises(DecisionError) as exc_info:
            backend.decide({"title": "Probe"}, questions)
        assert exc_info.value.status_code == status_code
        assert str(exc_info.value) == f"Upstream HTTP {status_code}"
        assert secret not in str(exc_info.value)

        calls.clear()
        service = DecisionService(backend, DecisionCache(tmp_path / "state.db"))
        for idx in range(4):
            assert service.evaluate({"title": f"Item {idx}"}, questions, "rubric-v1") is None

    assert len(calls) == 1
    assert (service.stats.calls, service.stats.failures, service.stats.unavailable_skips) == (
        1,
        1,
        3,
    )
    assert f"last_http_status={status_code}" in service.stats.summary()
    assert secret not in service.stats.summary()


def test_consecutive_http_errors_trip_circuit_breaker_while_single_422_recovers(
    monkeypatch, tmp_path, questions
):
    from frontier_pulse.decision import DecisionService, configured_jev
    from frontier_pulse.storage.decision_cache import DecisionCache

    monkeypatch.setenv("TYPESAFE_API_KEY", "fixture-native")

    def always_400(_request):
        return httpx.Response(400, json={"error": "invalid model parameter"})

    with configured_jev(transport=httpx.MockTransport(always_400)) as backend:
        service = DecisionService(backend, DecisionCache(tmp_path / "broken.db"))
        for idx in range(6):
            assert service.evaluate({"title": f"Item {idx}"}, questions, "rubric-v1") is None
    assert (service.stats.calls, service.stats.failures, service.stats.unavailable_skips) == (
        3,
        3,
        3,
    )
    assert "last_http_status=400" in service.stats.summary()

    seen = []

    def single_422_then_ok(request):
        title = json.loads(request.content)["state"]["title"]
        seen.append(title)
        if title == "Bad item":
            return httpx.Response(422, json={"error": "unprocessable"})
        return httpx.Response(200, json=answer_payload())

    with configured_jev(transport=httpx.MockTransport(single_422_then_ok)) as backend:
        recovered = DecisionService(backend, DecisionCache(tmp_path / "ok.db"))
        assert recovered.evaluate({"title": "Bad item"}, questions, "rubric-v1") is None
        assert recovered.evaluate({"title": "Good item"}, questions, "rubric-v1") is not None
    assert seen == ["Bad item", "Good item"]
    assert (
        recovered.stats.calls,
        recovered.stats.failures,
        recovered.stats.unavailable_skips,
    ) == (2, 1, 0)
