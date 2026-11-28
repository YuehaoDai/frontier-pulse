"""Shared public HTTP transport and bounded retries for benchmark sources."""

import time
from urllib.parse import urlsplit, urlunsplit

import httpx


class FetchError(RuntimeError):
    pass


def public_url(url: str | httpx.URL) -> str:
    parts = urlsplit(str(url))
    return urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[-1], parts.path, "", ""))


def create_client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": "FrontierPulse/0.1 (public benchmark tracker)"},
        timeout=httpx.Timeout(18, connect=8),
        follow_redirects=True,
        max_redirects=5,
        trust_env=True,
    )


class Fetch:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.status: int | None = None
        self.url: str | None = None

    def get(self, url: str) -> httpx.Response:
        self.url = public_url(url)
        for attempt in range(3):
            self.status = None
            try:
                response = self.client.get(url)
            except httpx.RequestError as error:
                message = type(error).__name__
                retry = isinstance(error, httpx.TransportError)
            else:
                self.status = response.status_code
                self.url = public_url(response.url)
                if response.is_success:
                    return response
                message = f"HTTP {self.status}"
                retry = self.status in {408, 429, 500, 502, 503, 504}
            if not retry or attempt == 2:
                raise FetchError(f"{message} from {self.url}")
            time.sleep(0.4 * 2**attempt)
        raise AssertionError("retry loop exhausted")

    def optional(self, url: str) -> httpx.Response | None:
        status, last_url = self.status, self.url
        try:
            return self.get(url)
        except FetchError:
            return None
        finally:
            self.status, self.url = status, last_url
