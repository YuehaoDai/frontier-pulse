"""OpenAI-compatible JSON chat transport with flagship profiles and multi-model failover."""

import json
import os
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from ..inference_http import (
    InferenceHTTPError,
    inference_endpoint,
    post_inference,
    redact_inference_secrets,
)
from ..public_data import json_bytes

DEFAULT_STAGE2_MODEL = "deepseek-v4.1-flash-1017"
_OPENAI_BASE_URL = "https://api.openai.com/v1"
_BACKOFF = (0.15, 0.35)
_DEFAULT_MAX_RETRIES = 2
_RETRY_STATUS = frozenset({408, 429, 500, 502, 503, 504, 529})
_REASONING_EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max"})
_THINK_BLOCK = re.compile(r"<think\b[^>]*>.*?</think>", re.I | re.S)
_UNCLOSED_THINK = re.compile(r"<think\b[^>]*>.*\Z", re.I | re.S)
_CODE_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.I | re.S)
_MAX_RAW_RESPONSE_CHARS = 512_000
_MAX_JSON_CHARS = 64_000


@dataclass(frozen=True)
class ProviderModelProfile:
    stage2_model: str
    filter_model: str
    fallback_models: tuple[str, ...] = ()
    disable_thinking_param: bool = False
    use_max_completion_tokens: bool = False


PROVIDER_PROFILES: dict[str, ProviderModelProfile] = {
    "dashscope.aliyuncs.com": ProviderModelProfile(
        stage2_model="qwen4-max",
        filter_model="qwen3.8-flash",
        fallback_models=(
            "qwen3.8-max",
            "deepseek-v4-pro",
            "glm-5.4",
            "deepseek-v4.1-flash-1017",
        ),
        disable_thinking_param=True,
    ),
    "api.openai.com": ProviderModelProfile(
        stage2_model="gpt-6.3-astra",
        filter_model="gpt-6.1-terra",
        fallback_models=("gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-terra"),
        use_max_completion_tokens=True,
    ),
    "api.anthropic.com": ProviderModelProfile(
        stage2_model="claude-fable-5-2",
        filter_model="claude-haiku-5-5",
        fallback_models=("claude-opus-5-5", "claude-sonnet-5-5"),
    ),
    "generativelanguage.googleapis.com": ProviderModelProfile(
        stage2_model="gemini-4-carbon",
        filter_model="gemini-4-hydrogen",
        fallback_models=("gemini-4-neon", "gemini-4-hydrogen"),
    ),
    "openrouter.ai": ProviderModelProfile(
        stage2_model="anthropic/claude-fable-5.2",
        filter_model="google/gemini-4-hydrogen",
        fallback_models=(
            "openai/gpt-6.3-astra",
            "google/gemini-4-carbon",
            "google/gemini-4-neon",
            "openai/gpt-6.2-astra",
            "qwen/qwen4-max",
        ),
    ),
    "api.deepseek.com": ProviderModelProfile(
        stage2_model="deepseek-v4-pro",
        filter_model="deepseek-v4.1-flash",
        fallback_models=("deepseek-v4.1-flash",),
    ),
    "api.moonshot.cn": ProviderModelProfile(
        stage2_model="kimi-k3.1-pro",
        filter_model="kimi-k2.5",
        fallback_models=("kimi-k3",),
    ),
    "api.moonshot.ai": ProviderModelProfile(
        stage2_model="kimi-k3.1-pro",
        filter_model="kimi-k2.5",
        fallback_models=("kimi-k3",),
    ),
    "open.bigmodel.cn": ProviderModelProfile(
        stage2_model="glm-5.4",
        filter_model="glm-5.3-flash",
        fallback_models=("glm-5.3", "glm-5.3-flash"),
        disable_thinking_param=True,
    ),
    "api.minimax.chat": ProviderModelProfile(
        stage2_model="MiniMax-M4",
        filter_model="MiniMax-M3.1-Flash",
        fallback_models=("MiniMax-M3.1-Flash",),
    ),
    "api.minimaxi.com": ProviderModelProfile(
        stage2_model="MiniMax-M4",
        filter_model="MiniMax-M3.1-Flash",
        fallback_models=("MiniMax-M3.1-Flash",),
    ),
}


def provider_profile(base_url: str) -> ProviderModelProfile | None:
    try:
        host = (urlsplit(base_url).hostname or "").rstrip(".").casefold()
    except ValueError:
        return None
    if not host:
        return None
    if host in PROVIDER_PROFILES:
        return PROVIDER_PROFILES[host]
    if host.endswith((".maas.aliyuncs.com", ".aliyuncs.com")) and (
        "dashscope" in host or ".maas." in host
    ):
        return PROVIDER_PROFILES["dashscope.aliyuncs.com"]
    return None


def _extract_first_json_object(text: str) -> str | None:
    decoder = json.JSONDecoder()
    offset = 0
    while (start := text.find("{", offset)) >= 0:
        try:
            parsed, end = decoder.raw_decode(text, start)
        except ValueError:
            offset = start + 1
            continue
        if isinstance(parsed, dict):
            return text[start:end]
        offset = start + 1
    return None


def extract_json_text(raw: str) -> str:
    text = raw.strip()
    if not text:
        return text
    if text.startswith("{"):
        try:
            if isinstance(json.loads(text), dict):
                return text
        except ValueError:
            pass
    cleaned = _THINK_BLOCK.sub("", text)
    cleaned = _UNCLOSED_THINK.sub("", cleaned).strip()
    if not cleaned:
        return ""
    for fence in _CODE_FENCE.finditer(cleaned):
        fenced = fence[1].strip()
        if found := _extract_first_json_object(fenced):
            return found
    if found := _extract_first_json_object(cleaned):
        return found
    return cleaned


def _message_text(message: object) -> str | None:
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            part["text"]
            for part in content
            if isinstance(part, dict)
            and part.get("type") in (None, "text")
            and isinstance(part.get("text"), str)
        ]
        if parts:
            return "".join(parts)
    return None


@dataclass(frozen=True)
class LLMCompletion[T]:
    content: str
    usage: object
    model: str
    parsed: T


@dataclass(frozen=True, repr=False)
class LLM:
    client: httpx.Client
    base_url: str
    api_key: str
    model: str
    filter_model: str | None = None
    fallback_models: tuple[str, ...] = ()
    reasoning_effort: str | None = None
    max_retries: int = 0

    def models_for(self, *, filter_stage: bool) -> tuple[str, ...]:
        primary = (self.filter_model or self.model) if filter_stage else self.model
        if filter_stage and not self.fallback_models:
            return (primary,)
        extras = (self.model, *self.fallback_models) if filter_stage else self.fallback_models
        return (primary, *dict.fromkeys(item for item in extras if item and item != primary))

    def _build_payload(
        self,
        model_name: str,
        instruction: str,
        data: dict,
        *,
        max_tokens: int | None,
        json_mode: bool = True,
        disable_thinking: bool = False,
        include_effort: bool = True,
        use_max_completion_tokens: bool = False,
    ) -> bytes:
        body: dict[str, object] = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": instruction},
                {"role": "user", "content": json_bytes(data).decode("utf-8")},
            ],
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if max_tokens is not None:
            token_key = "max_completion_tokens" if use_max_completion_tokens else "max_tokens"
            body[token_key] = max_tokens
        if include_effort and self.reasoning_effort in _REASONING_EFFORTS:
            body["reasoning_effort"] = self.reasoning_effort
        if disable_thinking:
            body["enable_thinking"] = False
        return json_bytes(body)

    def _send_with_retry(self, endpoint: str, payload: bytes) -> httpx.Response:
        retries = max(0, self.max_retries)
        for attempt in range(retries + 1):
            try:
                return post_inference(self.client, endpoint, self.api_key, payload)
            except InferenceHTTPError as error:
                retry = error.transient or error.status_code in _RETRY_STATUS
                if not retry or attempt >= retries:
                    raise
            delay = _BACKOFF[min(attempt, len(_BACKOFF) - 1)]
            time.sleep(delay)
        raise AssertionError("retry schedule must have a final attempt")

    def _compat_variants(
        self,
        profile: ProviderModelProfile | None,
        *,
        max_tokens: int | None,
    ) -> list[tuple[bool, bool, bool, bool]]:
        completion_tokens = bool(profile and profile.use_max_completion_tokens)
        wants_disable_thinking = bool(profile and profile.disable_thinking_param)
        has_effort = self.reasoning_effort in _REASONING_EFFORTS
        initial_disable = wants_disable_thinking and not has_effort
        variants: list[tuple[bool, bool, bool, bool]] = [
            (True, initial_disable, has_effort, completion_tokens)
        ]

        def add(
            json_mode: bool,
            disable_thinking: bool,
            include_effort: bool,
            use_completion_tokens: bool,
        ) -> None:
            candidate = (json_mode, disable_thinking, include_effort, use_completion_tokens)
            if candidate not in variants:
                variants.append(candidate)

        if has_effort:
            add(True, wants_disable_thinking, False, completion_tokens)
        if wants_disable_thinking:
            add(True, not initial_disable, False, completion_tokens)
        if max_tokens is not None:
            add(True, wants_disable_thinking, False, not completion_tokens)
        add(False, wants_disable_thinking, False, completion_tokens)
        if max_tokens is not None:
            add(False, wants_disable_thinking, False, not completion_tokens)
        return variants

    def _request_one(
        self,
        endpoint: str,
        model_name: str,
        instruction: str,
        data: dict,
        *,
        max_tokens: int | None,
    ) -> tuple[str, object]:
        profile = provider_profile(self.base_url)
        variants = self._compat_variants(profile, max_tokens=max_tokens)
        response: httpx.Response | None = None
        for idx, (
            json_mode,
            disable_thinking,
            include_effort,
            use_completion_tokens,
        ) in enumerate(variants):
            payload = self._build_payload(
                model_name,
                instruction,
                data,
                max_tokens=max_tokens,
                json_mode=json_mode,
                disable_thinking=disable_thinking,
                include_effort=include_effort,
                use_max_completion_tokens=use_completion_tokens,
            )
            try:
                response = self._send_with_retry(endpoint, payload)
                break
            except InferenceHTTPError as error:
                if error.status_code not in {400, 422} or idx >= len(variants) - 1:
                    raise
        assert response is not None
        try:
            body = response.json()
            content = _message_text(body["choices"][0]["message"])
            if isinstance(content, str) and len(content) <= _MAX_RAW_RESPONSE_CHARS:
                extracted = extract_json_text(content)
                if extracted and len(extracted) <= _MAX_JSON_CHARS:
                    cleaned = redact_inference_secrets(extracted, self.api_key)
                    return cleaned, body.get("usage")
        except (ValueError, KeyError, IndexError, TypeError, RecursionError):
            pass
        raise ValueError("invalid LLM JSON response")

    def complete_detailed[T](
        self,
        instruction: str,
        data: dict,
        *,
        filter_stage: bool,
        max_tokens: int | None = None,
        validator: Callable[[str], T] | None = None,
    ) -> LLMCompletion[T | str]:
        endpoint = inference_endpoint(self.base_url, "/chat/completions")
        candidates = self.models_for(filter_stage=filter_stage)
        first_error: Exception | None = None
        for model_name in candidates:
            try:
                content, usage = self._request_one(
                    endpoint, model_name, instruction, data, max_tokens=max_tokens
                )
                parsed: T | str = validator(content) if validator is not None else content
                return LLMCompletion(content=content, usage=usage, model=model_name, parsed=parsed)
            except InferenceHTTPError as error:
                if first_error is None:
                    first_error = error
                if error.status_code == 401:
                    raise
            except (
                ValueError,
                KeyError,
                IndexError,
                TypeError,
                OverflowError,
                RecursionError,
            ) as error:
                if first_error is None:
                    first_error = error
        assert first_error is not None
        raise first_error

    def complete(
        self, instruction: str, data: dict, *, filter_stage: bool, max_tokens: int | None = None,
    ) -> str:
        return self.complete_with_usage(
            instruction, data, filter_stage=filter_stage, max_tokens=max_tokens,
        )[0]

    def complete_with_usage(
        self, instruction: str, data: dict, *, filter_stage: bool, max_tokens: int | None = None,
    ) -> tuple[str, object]:
        result = self.complete_detailed(
            instruction, data, filter_stage=filter_stage, max_tokens=max_tokens
        )
        return result.content, result.usage


def _parse_fallbacks(
    raw: str, primary: str, profile: ProviderModelProfile | None
) -> tuple[str, ...]:
    cleaned = raw.strip()
    if cleaned.casefold() in {"none", "off", "false", "0"}:
        return ()
    if cleaned:
        items = (part.strip() for part in cleaned.split(","))
        return tuple(dict.fromkeys(item for item in items if item and item != primary))
    if profile is not None:
        pool = (*profile.fallback_models, profile.stage2_model, profile.filter_model)
        return tuple(dict.fromkeys(item for item in pool if item and item != primary))
    return ()


def _configured_retries() -> int:
    raw = os.getenv("LLM_MAX_RETRIES", "").strip()
    if not raw:
        return _DEFAULT_MAX_RETRIES
    try:
        value = int(raw)
    except ValueError:
        return _DEFAULT_MAX_RETRIES
    return min(4, max(0, value))


@contextmanager
def configured_llm(enabled: bool) -> Iterator[LLM | None]:
    key = os.getenv("LLM_API_KEY", "").strip()
    if not enabled or not key:
        yield None
        return
    base_url = os.getenv("LLM_BASE_URL", "").strip().rstrip("/") or _OPENAI_BASE_URL
    profile = provider_profile(base_url)
    explicit_model = os.getenv("LLM_MODEL", "").strip()
    preset = os.getenv("LLM_PRESET", "").strip().casefold()
    if explicit_model:
        chosen_model = explicit_model
    elif preset == "fast" and profile is not None:
        chosen_model = profile.filter_model
    elif profile is not None:
        chosen_model = profile.stage2_model
    else:
        chosen_model = DEFAULT_STAGE2_MODEL
    explicit_filter = os.getenv("LLM_FILTER_MODEL", "").strip()
    chosen_filter = explicit_filter or (profile.filter_model if profile is not None else None)
    fallbacks = _parse_fallbacks(os.getenv("LLM_FALLBACK_MODELS", ""), chosen_model, profile)
    effort = os.getenv("LLM_REASONING_EFFORT", "").strip().casefold() or None
    if effort not in _REASONING_EFFORTS:
        effort = None
    retries = _configured_retries()
    with httpx.Client(timeout=httpx.Timeout(90, connect=10), follow_redirects=False) as client:
        yield LLM(
            client,
            base_url,
            key,
            chosen_model,
            chosen_filter,
            fallback_models=fallbacks,
            reasoning_effort=effort,
            max_retries=retries,
        )
