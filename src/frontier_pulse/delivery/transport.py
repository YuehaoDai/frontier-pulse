"""Keep credential-bearing HTTP diagnostics inside the transport boundary."""

import json
import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from urllib.parse import urlsplit

import httpx

_ACTIVE = ContextVar("protected_delivery_request", default=False)
_LOG_LOCK = Lock()
_RESPONSE_LIMIT = 64 * 1024


class DeliveryError(ValueError):
    """A delivery failure safe to report without vendor diagnostics."""


class _TransportLogFilter:
    """Filter transport events at record creation, before direct and ancestor handlers."""

    def __init__(self, previous: Callable[..., logging.LogRecord]) -> None:
        self.previous = previous
        self.users = 0

    def __call__(self, name, level, fn, lno, msg, args, exc_info, func=None, sinfo=None, **kwargs):
        if _ACTIVE.get() and name.partition(".")[0] in {"httpx", "httpcore"}:
            # The URL, reason phrase and even protocol errors can contain credentials.
            msg, args, exc_info, sinfo = "Delivery HTTP transport event", (), None, None
        return self.previous(name, level, fn, lno, msg, args, exc_info, func, sinfo, **kwargs)


@contextmanager
def _protected_logs() -> Iterator[None]:
    with _LOG_LOCK:
        factory = logging.getLogRecordFactory()
        if not isinstance(factory, _TransportLogFilter):
            factory = _TransportLogFilter(factory)
            logging.setLogRecordFactory(factory)
        factory.users += 1
    token = _ACTIVE.set(True)
    try:
        yield
    finally:
        _ACTIVE.reset(token)
        with _LOG_LOCK:
            factory.users -= 1
            if not factory.users and logging.getLogRecordFactory() is factory:
                logging.setLogRecordFactory(factory.previous)


def webhook_endpoint(value: str) -> str:
    try:
        url = urlsplit(value)
        if (
            url.scheme == "https"
            and url.hostname
            and url.username is None
            and "#" not in value
            and not re.search(r"[\s\x00-\x1f\x7f\\]", value)
            and (url.port is None or url.port > 0)
        ):
            return value
    except ValueError:
        pass
    raise DeliveryError("invalid webhook URL")


def post_json(
    client: httpx.Client,
    endpoint: str,
    payload: dict,
    accepted: Callable[[dict], bool],
) -> None:
    try:
        with (
            _protected_logs(),
            client.stream(
                "POST",
                endpoint,
                json=payload,
                follow_redirects=False,
                headers={"Accept-Encoding": "identity"},
            ) as response,
        ):
            if not response.is_success:
                raise DeliveryError(f"HTTP {response.status_code}")
            body = bytearray()
            chunks = (response.content,) if response.is_stream_consumed else response.iter_raw(8192)
            for chunk in chunks:
                body.extend(chunk)
                if len(body) > _RESPONSE_LIMIT:
                    raise DeliveryError("provider response exceeds size limit")
            try:
                result = json.loads(body)
            except (ValueError, RecursionError):
                result = None
            if not isinstance(result, dict) or not accepted(result):
                raise DeliveryError("provider did not acknowledge delivery")
            return
    except DeliveryError:
        raise
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError, RuntimeError):
        pass

    # An HTTPX exception may retain the original request URL and upstream bytes.
    raise DeliveryError("HTTP transport failed")
