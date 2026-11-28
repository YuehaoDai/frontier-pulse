"""OpenAI-compatible JSON chat transport. Request data is never logged or stored."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from ..public_data import json_bytes


@dataclass(frozen=True, repr=False)
class LLM:
    client: httpx.Client
    base_url: str
    api_key: str
    model: str
    filter_model: str | None = None

    def complete(self, instruction: str, data: dict, *, filter_stage: bool) -> str:
        return self.complete_with_usage(instruction, data, filter_stage=filter_stage)[0]

    def complete_with_usage(
        self, instruction: str, data: dict, *, filter_stage: bool
    ) -> tuple[str, object]:
        url = urlsplit(self.base_url)
        if (
            not url.hostname
            or url.query
            or url.fragment
            or url.username is not None
            or (
                url.scheme != "https"
                and (url.scheme != "http" or url.hostname not in {"localhost", "127.0.0.1", "::1"})
            )
        ):
            raise ValueError("invalid LLM endpoint")
        response = self.client.post(
            self.base_url.rstrip("/") + "/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": (self.filter_model or self.model) if filter_stage else self.model,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": instruction},
                    {"role": "user", "content": json_bytes(data).decode("utf-8")},
                ],
            },
        )
        response.raise_for_status()
        body = response.json()
        content = body["choices"][0]["message"]["content"]
        if not isinstance(content, str) or len(content) > 64000:
            raise ValueError("invalid LLM JSON response")
        return content, body.get("usage")


@contextmanager
def configured_llm(enabled: bool) -> Iterator[LLM | None]:
    key = os.getenv("LLM_API_KEY", "").strip()
    model = os.getenv("LLM_MODEL", "").strip()
    if not enabled or not key or not model:
        yield None
        return
    with httpx.Client(timeout=httpx.Timeout(35, connect=8), follow_redirects=False) as client:
        yield LLM(
            client,
            os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").strip(),
            key,
            model,
            os.getenv("LLM_FILTER_MODEL", "").strip() or None,
        )
