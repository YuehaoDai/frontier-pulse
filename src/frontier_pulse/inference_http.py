"""HTTP boundary for credentialed inference requests."""

import logging
import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from urllib.parse import urlsplit

import httpx

from .public_data import secret_text

_SECRET_NAMES = ("TYPESAFE_API_KEY", "OPENROUTER_API_KEY", "LLM_API_KEY")
_BEARER = r"(?i:\bBearer\s+[A-Za-z0-9._~+/=-]+)"
_TRANSIENT = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)
_PROTECTED_REQUEST = ContextVar("protected_inference_request", default=False)
_FACTORY_LOCK = Lock()


def redact_inference_secrets(text: str, api_key: str = "") -> str:
    configured = (api_key, *(os.getenv(name, "") for name in _SECRET_NAMES))
    values = dict.fromkeys(value.strip() for value in configured if value.strip())
    literals = (re.escape(value) for value in sorted(values, key=len, reverse=True))
    return re.sub("|".join((_BEARER, *literals)), "[redacted]", text)


class _InferenceLogFactory:
    def __init__(self, previous: Callable[..., logging.LogRecord]) -> None:
        self.previous = previous

    def __call__(
        self, name, level, fn, lno, msg, args, exc_info, func=None, sinfo=None, **kwargs
    ) -> logging.LogRecord:
        if _PROTECTED_REQUEST.get() and name.partition(".")[0] in ("httpx", "httpcore"):
            # Strip vendor payloads before direct or propagated handlers can see the record.
            msg, args, exc_info, sinfo = "Inference HTTP transport event", (), None, None
        return self.previous(name, level, fn, lno, msg, args, exc_info, func, sinfo, **kwargs)


@contextmanager
def _protected_logs() -> Iterator[None]:
    with _FACTORY_LOCK:
        previous = logging.getLogRecordFactory()
        if not isinstance(previous, _InferenceLogFactory):
            logging.setLogRecordFactory(_InferenceLogFactory(previous))
    active = _PROTECTED_REQUEST.set(True)
    try:
        yield
    finally:
        _PROTECTED_REQUEST.reset(active)


class InferenceHTTPError(ValueError):
    """An inference failure with only a numeric status and retry information."""

    def __init__(self, *, status_code: int | None = None, transient: bool = False) -> None:
        self.status_code = status_code
        self.transient = transient
        message = "Upstream network error" if transient else "Upstream transport error"
        super().__init__(f"Upstream HTTP {status_code}" if status_code is not None else message)


def inference_endpoint(base: str, path: str) -> str:
    try:
        url = urlsplit(base)
        valid = (
            url.hostname
            and url.username is None
            and not (url.query or url.fragment or re.search(r"[\s\\]", base) or secret_text(base))
            and (url.port is None or url.port > 0)
            and (
                url.scheme == "https"
                or (url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1"))
            )
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("invalid inference endpoint")
    return base.rstrip("/") + path


def post_inference(
    client: httpx.Client, endpoint: str, api_key: str, body: bytes
) -> httpx.Response:
    try:
        with (
            _protected_logs(),
            client.stream(
                "POST",
                endpoint,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                content=body,
                follow_redirects=False,
            ) as response,
        ):
            if response.is_success:
                response.read()
                return response
            failure = InferenceHTTPError(status_code=response.status_code)
    except httpx.HTTPStatusError as error:
        failure = InferenceHTTPError(status_code=error.response.status_code)
    except _TRANSIENT:
        failure = InferenceHTTPError(transient=True)
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
        failure = InferenceHTTPError()

    # Raise after the HTTPX exception handler has exited, leaving no raw exception context.
    raise failure
