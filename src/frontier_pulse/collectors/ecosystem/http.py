"""Bounded public HTTP with credentials scoped to the GitHub API."""

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import httpx

from ...public_data import excluded_url, public_url
from ...publication.schema import IssueCode

MAX_BODY = 12 * 1024 * 1024


class CollectionError(ValueError):
    def __init__(self, code: IssueCode) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Response:
    body: bytes
    url: str

    def json(self):
        return json.loads(self.body)


def blocked_hosts(config) -> frozenset[str]:
    return frozenset(source.url.host for source in config.sources.excluded_sources)


@contextmanager
def public_client(
    excluded: frozenset[str],
    transport: httpx.BaseTransport | None,
) -> Iterator[httpx.Client]:
    def guard(request: httpx.Request) -> None:
        if public_url(str(request.url)) is None or excluded_url(str(request.url), excluded):
            raise CollectionError("upstream_unavailable")
        if request.url.host != "api.github.com":
            request.headers.pop("Authorization", None)

    with httpx.Client(
        transport=transport,
        timeout=httpx.Timeout(12, connect=7),
        follow_redirects=True,
        max_redirects=5,
        headers={"User-Agent": "FrontierPulse/0.1 (public ecosystem tracker)"},
        event_hooks={"request": [guard]},
    ) as client:
        yield client


def fetch(
    client: httpx.Client,
    url: str,
    *,
    params: dict | None = None,
    timeout: float | None = None,
    limit: int = MAX_BODY,
    truncate: bool = False,
) -> Response:
    headers = {}
    if httpx.URL(url).host == "api.github.com":
        headers["Accept"] = "application/vnd.github+json"
        if token := os.environ.get("GITHUB_TOKEN", "").strip():
            headers["Authorization"] = f"Bearer {token}"
    deadline = httpx.USE_CLIENT_DEFAULT if timeout is None else timeout
    with client.stream("GET", url, params=params, headers=headers, timeout=deadline) as response:
        if response.status_code == 429 or (
            response.status_code == 403
            and (
                response.headers.get("x-ratelimit-remaining") == "0"
                or response.headers.get("retry-after") is not None
            )
        ):
            raise CollectionError("rate_limited")
        if not response.is_success:
            raise CollectionError("upstream_unavailable")
        body = bytearray()
        for chunk in response.iter_bytes(chunk_size=min(limit, 65536)):
            body.extend(chunk)
            if truncate and len(body) >= limit:
                return Response(bytes(body[:limit]), str(response.url))
            if len(body) > limit:
                raise CollectionError("parse_error")
        return Response(bytes(body), str(response.url))
