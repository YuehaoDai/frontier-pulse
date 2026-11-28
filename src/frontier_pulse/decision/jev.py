"""TypeSafe and OpenRouter transports for the System One HTTP contract."""

import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from ..public_data import json_bytes, secret_text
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
_TRANSIENT = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)
_MAX_RESPONSE_BYTES = 256_000


def _endpoint(base: str) -> str:
    try:
        url = urlsplit(base)
        if (
            not url.hostname
            or url.query
            or url.fragment
            or url.username is not None
            or re.search(r"[\s\\]", base)
            or secret_text(base)
            or (
                url.scheme != "https"
                and (url.scheme != "http" or url.hostname not in ("localhost", "127.0.0.1", "::1"))
            )
        ):
            raise ValueError
    except ValueError:
        raise DecisionError("invalid_endpoint") from None
    return base.rstrip("/") + "/v1/systemone"


@dataclass(frozen=True, repr=False)
class JevBackend:
    client: httpx.Client
    base_url: str
    api_key: str
    model: str

    def decide(self, state: dict, questions: Questions) -> DecisionResult:
        if not identifier(self.model):
            raise DecisionError("invalid_model")
        endpoint = _endpoint(self.base_url)
        body = json_bytes(
            {
                "model": self.model,
                "state": canonical_state(state),
                "questions": question_data(questions),
            }
        )
        for delay in _BACKOFF:
            try:
                response = self.client.post(
                    endpoint,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    content=body,
                    follow_redirects=False,
                )
            except _TRANSIENT:
                failure = "network"
            except (httpx.HTTPError, httpx.InvalidURL, ValueError):
                raise DecisionError("invalid_request") from None
            else:
                status = response.status_code
                if response.is_success:
                    if len(response.content) > _MAX_RESPONSE_BYTES:
                        raise DecisionError()
                    try:
                        return parse_result(read_json(response.content), questions)
                    except ValueError:
                        raise DecisionError() from None
                if status not in (429, 529):
                    kind = "authorization" if status in (401, 403) else "http_error"
                    raise DecisionError(kind)
                failure = "rate_limited" if status == 429 else "overloaded"
            if delay is None:
                raise DecisionError(failure)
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
        model = os.getenv("JEV_MODEL", "").strip() or "jev-1.13"
    else:
        base_url = "https://openrouter.ai/api"
        model = os.getenv("JEV_OPENROUTER_MODEL", "").strip() or "typesafe/jev-1.13"
    with httpx.Client(timeout=httpx.Timeout(8, connect=3), transport=transport) as client:
        yield JevBackend(client, base_url, native or router, model)
