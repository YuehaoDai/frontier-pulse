"""Public provenance, canonical URLs and deterministic archive bytes."""

import hashlib
import ipaddress
import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from functools import lru_cache
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

_TEXT_URL = re.compile(r"(?i)\b(?:https?|ssh|ftp|file|ws|wss)://[^\s<>()\[\]{}" + "'\"" + r"]+")
_SECRET = re.compile(
    r"(?i)(?:-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\b(?:gh[pousr]_|github_pat_|sk-(?:proj-|ant-|live-)?|xox[baprs]-)[a-z0-9_-]{16,}"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"
    r"|\b(?:api[_ -]?key|password|secret|(?:access|auth|refresh)[_ -]?token)"
    r"""["']?\s*[:=]\s*["']?[A-Za-z0-9._~+/=-]{6,}"""
    r"|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)"
)
_PRIVATE_PATH = re.compile(r"(?i)/(?:pair(?:ing)?|invite|oauth|private)(?:/|$)")
_SENSITIVE_QUERY = re.compile(
    r"(?i)(?:token|secret|credential|password|passwd|session|signature|api.?key|"
    r"private|pair|invite|(?:^|[_-])(?:auth|key|code|sig)(?:$|[_-])|^x-(?:amz|goog)-)"
)
_URL_FORBIDDEN_CHARS = re.compile(r"[\s\x00-\x20\x7f\\]")
_PATH_FORBIDDEN_CHARS = re.compile(r"[\x00-\x1f\x7f\\]")
_UNSAFE_TEXT_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TRACKING_PARAMETERS = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_src"})
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*\Z")
_PRIVATE_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".onion")
_SECRET_ENV = (
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "LLM_API_KEY",
    "PAGES_DISPATCH_TOKEN",
    "TYPESAFE_API_KEY",
    "OPENROUTER_API_KEY",
)
_CACHED_ENV_SECRETS: ContextVar[tuple[str, ...] | None] = ContextVar(
    "frontier_pulse_cached_env_secrets", default=None
)
_EMAIL = re.compile(
    r"(?i)[\w.!#$%&'*+/=?^`{|}~-]+(?:@|%40)"
    r"(?:[^\W_][\w-]*(?:\.|%2e))+(?:xn--[a-z0-9-]{2,59}|[^\W\d_]{2,63})(?![\w-])"
)
_DESCRIPTION_FIELDS = frozenset(
    {
        "category_reasons",
        "delta_note",
        "description",
        "display_name",
        "error",
        "executive_summary",
        "highlights",
        "label",
        "message",
        "name",
        "protocol_description",
        "risk_notes",
        "summary",
        "summary_zh",
        "stage_label",
        "subject_label",
        "verdict",
        "title",
        "title_zh",
        "verification_signals",
        "warnings",
        "why_it_matters",
        "why_trending",
    }
)


def _read_env_secrets() -> tuple[str, ...]:
    return tuple(
        secret
        for key in _SECRET_ENV
        if (secret := os.environ.get(key)) and len(secret) >= 8
    )


@contextmanager
def cached_env_secrets() -> Iterator[tuple[str, ...]]:
    existing = _CACHED_ENV_SECRETS.get()
    if existing is not None:
        yield existing
        return
    secrets = _read_env_secrets()
    token = _CACHED_ENV_SECRETS.set(secrets)
    try:
        yield secrets
    finally:
        _CACHED_ENV_SECRETS.reset(token)


def contains_email(value: str) -> bool:
    return ("@" in value or "%40" in value or "%40" in value.lower()) and (
        _EMAIL.search(value) is not None
    )


def redact_emails(value: str) -> str:
    if "@" in value or "%40" in value or "%40" in value.lower():
        return _EMAIL.sub("[redacted-email]", value)
    return value


def redact_description_fields(value: object, field: str = "") -> object:
    """Mask observed free text while retaining identities, URLs and measurements."""
    if isinstance(value, dict):
        return {key: redact_description_fields(child, key) for key, child in value.items()}
    if isinstance(value, list):
        return [redact_description_fields(child, field) for child in value]
    if isinstance(value, str) and field in _DESCRIPTION_FIELDS:
        return redact_emails(value)
    return value


def utc_time(value: datetime) -> str:
    if value.utcoffset() is None:
        raise ValueError("a timezone-aware time is required")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def upstream_time(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return utc_time(datetime.fromisoformat(value))
    except (ValueError, OverflowError):
        return None


def json_bytes(value: object) -> bytes:
    text = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)
    return (text + "\n").encode("utf-8")


def compact_json_bytes(value: object) -> bytes:
    text = json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )
    return (text + "\n").encode("utf-8")


def stable_id(prefix: str, *parts: object) -> str:
    return f"{prefix}-{hashlib.sha256(json_bytes(parts)).hexdigest()[:24]}"


def secret_text(value: str) -> bool:
    if len(value) < 8:
        return False
    decoded = unquote(value) if "%" in value else value
    if len(decoded) < 8:
        return False
    if _SECRET.search(decoded) is not None:
        return True
    secrets = _CACHED_ENV_SECRETS.get()
    if secrets is None:
        secrets = _read_env_secrets()
    return any(secret in decoded for secret in secrets)


@lru_cache(maxsize=4096)
def public_host(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return bool(_HOST.fullmatch(host)) and not host.endswith(_PRIVATE_SUFFIXES)
    return address.is_global and not address.is_multicast


@lru_cache(maxsize=65536)
def _canonical_public_url(value: str) -> str | None:
    if _URL_FORBIDDEN_CHARS.search(value) is not None or contains_email(value):
        return None
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").lower().rstrip(".")
        if (
            parts.scheme.lower() != "https"
            or not public_host(host)
            or parts.username is not None
            or parts.port not in (None, 443)
        ):
            return None
        path = unquote(parts.path) if "%" in parts.path else parts.path
        if (
            _PRIVATE_PATH.search(path) is not None
            or _PATH_FORBIDDEN_CHARS.search(path) is not None
            or ("." in path and bool(set(path.split("/")) & {".", ".."}))
        ):
            return None
        query = (
            parse_qsl(parts.query, keep_blank_values=True, max_num_fields=50)
            if parts.query
            else []
        )
        if any(_SENSITIVE_QUERY.search(key) is not None for key, _ in query):
            return None
        if parts.fragment and "=" in parts.fragment:
            frag = unquote(parts.fragment) if "%" in parts.fragment else parts.fragment
            if _SENSITIVE_QUERY.search(frag) is not None:
                return None
    except ValueError:
        return None
    filtered_query = (
        sorted(
            (key, val)
            for key, val in query
            if not key.lower().startswith("utm_") and key.lower() not in _TRACKING_PARAMETERS
        )
        if query
        else []
    )
    netloc = f"[{host}]" if ":" in host else host
    return urlunsplit(
        ("https", netloc, parts.path.rstrip("/") or "/", urlencode(filtered_query), "")
    )


def public_url(value: object) -> str | None:
    """Canonicalize public addresses and preserve meaningful query parameters."""
    if not isinstance(value, str) or len(value) > 2048 or secret_text(value):
        return None
    return _canonical_public_url(value)


def safe_text(value: str) -> bool:
    if _UNSAFE_TEXT_CHARS.search(value) is not None or secret_text(value):
        return False
    if "://" not in value:
        return True
    return all(public_url(match.rstrip(".,;:!?>")) for match in _TEXT_URL.findall(value))


def clean_text(value: object, limit: int = 500) -> str:
    if not isinstance(value, str):
        return ""
    value = redact_emails(value)
    if not safe_text(value):
        return ""
    return " ".join(value.split())[:limit].strip()


def excluded_url(value: str, hosts: frozenset[str]) -> bool:
    host = (urlsplit(value).hostname or "").rstrip(".").casefold()
    return any(host == blocked or host.endswith("." + blocked) for blocked in hosts)
