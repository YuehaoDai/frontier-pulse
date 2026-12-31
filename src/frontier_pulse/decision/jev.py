"""TypeSafe and OpenRouter transports for the System One HTTP contract."""

import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import httpx

from ..inference_http import InferenceHTTPError, inference_endpoint, post_inference
from ..public_data import json_bytes
from ..publication.validate import read_json
from .models import (
    DecisionError,
    DecisionResult,
    Questions,
    canonical_state,
    identifier,
    parse_result,
    question_data,
)

_BACKOFF = (0.25, 0.5, None)
_RETRY_STATUS = {429: "rate_limited", 529: "overloaded"}
_MAX_RESPONSE_BYTES = 256_000


@dataclass(frozen=True, repr=False)
class JevBackend:
    client: httpx.Client
    base_url: str
    api_key: str
    model: str

    def decide(self, state: dict, questions: Questions) -> DecisionResult:
        if not identifier(self.model):
            raise DecisionError("invalid_model")
        try:
            endpoint = inference_endpoint(self.base_url, "/v1/systemone")
        except ValueError:
            raise DecisionError("invalid_endpoint") from None
        body = json_bytes(
            {
                "model": self.model,
                "state": canonical_state(state),
                "questions": question_data(questions),
            }
        )
        for delay in _BACKOFF:
            try:
                response = post_inference(self.client, endpoint, self.api_key, body)
            except InferenceHTTPError as error:
                status = error.status_code
                if error.transient:
                    kind = "network"
                elif status in _RETRY_STATUS:
                    kind = _RETRY_STATUS[status]
                elif status in (401, 403):
                    kind = "authorization"
                else:
                    kind = "invalid_request" if status is None else "http_error"
                retry = error.transient or status in _RETRY_STATUS
            else:
                if len(response.content) <= _MAX_RESPONSE_BYTES:
                    try:
                        return parse_result(read_json(response.content), questions)
                    except ValueError:
                        pass
                raise DecisionError()
            if not retry or delay is None:
                failure = DecisionError(kind, status_code=status)
                failure.status_code = status
                raise failure
            time.sleep(delay)
        raise AssertionError("retry schedule must have a final attempt")


@contextmanager
def configured_jev(*, transport: httpx.BaseTransport | None = None) -> Iterator[JevBackend | None]:
    native = os.getenv("TYPESAFE_API_KEY", "").strip()
    router = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not (native or router):
        yield None
        return
    if native:
        base_url = os.getenv("JEV_BASE_URL", "").strip() or "https://api.typesafe.ai"
        model = os.getenv("JEV_MODEL", "").strip() or "jev-latest"
    else:
        base_url = "https://openrouter.ai/api"
        model = os.getenv("JEV_OPENROUTER_MODEL", "").strip() or "typesafe/jev-1.13"
    with httpx.Client(timeout=httpx.Timeout(8, connect=3), transport=transport) as client:
        yield JevBackend(client, base_url, native or router, model)
