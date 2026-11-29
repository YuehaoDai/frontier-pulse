"""OpenAI-compatible JSON chat transport. Request data is never logged or stored."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import httpx

from ..inference_http import inference_endpoint, post_inference, redact_inference_secrets
from ..public_data import json_bytes

DEFAULT_STAGE2_MODEL = "deepseek-v4.1-flash-1017"
_OPENAI_BASE_URL = "https://api.openai.com/v1"


@dataclass(frozen=True, repr=False)
class LLM:
    client: httpx.Client
    base_url: str
    api_key: str
    model: str
    filter_model: str | None = None

    def complete(
        self, instruction: str, data: dict, *, filter_stage: bool, max_tokens: int | None = None,
    ) -> str:
        return self.complete_with_usage(
            instruction, data, filter_stage=filter_stage, max_tokens=max_tokens,
        )[0]

    def complete_with_usage(
        self, instruction: str, data: dict, *, filter_stage: bool, max_tokens: int | None = None,
    ) -> tuple[str, object]:
        endpoint = inference_endpoint(self.base_url, "/chat/completions")
        payload = json_bytes(
            {
                "model": (self.filter_model or self.model) if filter_stage else self.model,
                "response_format": {"type": "json_object"},
                **({"max_tokens": max_tokens} if max_tokens is not None else {}),
                "messages": [
                    {"role": "system", "content": instruction},
                    {"role": "user", "content": json_bytes(data).decode("utf-8")},
                ],
            }
        )
        response = post_inference(self.client, endpoint, self.api_key, payload)
        try:
            body = response.json()
            content = body["choices"][0]["message"]["content"]
            if isinstance(content, str) and len(content) <= 64000:
                return redact_inference_secrets(content, self.api_key), body.get("usage")
        except (ValueError, KeyError, IndexError, TypeError, RecursionError):
            pass
        raise ValueError("invalid LLM JSON response")


@contextmanager
def configured_llm(enabled: bool) -> Iterator[LLM | None]:
    key = os.getenv("LLM_API_KEY", "").strip()
    model = os.getenv("LLM_MODEL", "").strip()
    base_url = os.getenv("LLM_BASE_URL", "").strip().rstrip("/") or _OPENAI_BASE_URL
    if not enabled or not key or (not model and base_url == _OPENAI_BASE_URL):
        yield None
        return
    with httpx.Client(timeout=httpx.Timeout(75, connect=10), follow_redirects=False) as client:
        yield LLM(
            client,
            base_url,
            key,
            model or DEFAULT_STAGE2_MODEL,
            os.getenv("LLM_FILTER_MODEL", "").strip() or None,
        )
