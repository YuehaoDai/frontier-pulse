"""HTTP and metadata normalization shared by the extension adapters."""

import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import unquote, urlsplit

import httpx

from ...config.models import Source
from ...public_data import redact_emails
from .models import AuditSignal, ExtensionItem, SecurityAssessment, SecurityStatus

MAX_RESPONSE_BYTES = 12 * 1024 * 1024
_PART = r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}"
REPO_SLUG = re.compile(rf"[A-Za-z0-9][A-Za-z0-9-]{{0,38}}/{_PART}", re.ASCII)
IDENTIFIER_PART = re.compile(_PART, re.ASCII)
QUALIFIED_NAME = re.compile(rf"{_PART}(?:/{_PART})?", re.ASCII)


class CatalogError(ValueError):
    """Public, payload-free error to include in a source manifest."""


@dataclass
class Catalog:
    source: Source
    endpoint: str
    observed_at: datetime
    client: httpx.Client
    excluded_hosts: frozenset[str]
    http_status: int | None = None
    pages_fetched: int = 0
    upstream_total: int | None = None
    has_more: bool = False
    warnings: list[str] = field(default_factory=list)

    def get(
        self,
        url: str | None = None,
        *,
        params: dict | None = None,
        auxiliary: bool = False,
    ) -> str:
        if not auxiliary:
            self.http_status = None
        with self.client.stream("GET", url or self.endpoint, params=params) as response:
            if not auxiliary:
                self.http_status = response.status_code
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes(chunk_size=65536):
                body.extend(chunk)
                if len(body) > MAX_RESPONSE_BYTES:
                    raise CatalogError("Response exceeds the catalog size limit")
        if not auxiliary:
            self.pages_fetched += 1
        return body.decode("utf-8-sig", errors="replace")

    def item(self, **metadata) -> ExtensionItem:
        return ExtensionItem(
            domain=self.source.domain,
            source_id=self.source.id,
            observed_at=self.observed_at,
            **metadata,
        )


def source_error(error: Exception) -> str:
    if isinstance(error, CatalogError):
        return str(error)
    if isinstance(error, httpx.HTTPStatusError):
        return f"HTTP {error.response.status_code}"
    return f"Catalog request or parsing failed ({type(error).__name__})"


def is_excluded(host: str, excluded_hosts: frozenset[str]) -> bool:
    host = host.rstrip(".").casefold()
    return any(host == suffix or host.endswith("." + suffix) for suffix in excluded_hosts)


def json_catalog(body: str) -> dict:
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise CatalogError("Expected a JSON catalog") from None
    if not isinstance(data, dict):
        raise CatalogError("Expected a JSON catalog object")
    return data


def object_or_empty(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def catalog_rows(data: dict, key: str) -> list:
    rows = data.get(key)
    if not isinstance(rows, list):
        raise CatalogError(f"Missing catalog rows ({key})")
    return rows


def plain_text(value: object, limit: int = 1200) -> str:
    if not isinstance(value, str):
        return ""
    value = redact_emails(value)[: limit * 2]
    value = "".join(
        " " if character.isspace() else character
        for character in value
        if character.isspace() or not unicodedata.category(character).startswith("C")
    )
    return " ".join(value.split())[:limit]


def count(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 2**63 - 1 else None


def qualified_name(value: object) -> str | None:
    return value if isinstance(value, str) and QUALIFIED_NAME.fullmatch(value) else None


@dataclass(frozen=True)
class GitHubRepo:
    slug: str
    skill_folder: str | None = None

    @property
    def url(self) -> str:
        return f"https://github.com/{self.slug.lower()}"


def github_repo(value: object) -> GitHubRepo | None:
    if not isinstance(value, str) or not value or re.search(r"[\s\\\x00-\x1f]", value):
        return None
    try:
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or url.hostname != "github.com"
            or url.username is not None
            or url.port not in (None, 443)
        ):
            return None
    except ValueError:
        return None
    parts = unquote(url.path).strip("/").split("/")
    slug = "/".join(parts[:2]).removesuffix(".git")
    if not REPO_SLUG.fullmatch(slug):
        return None
    if len(parts) == 2:
        return GitHubRepo(slug)
    if parts[2] == "tree" and len(parts) >= 4:
        folder = parts[-1] if len(parts) >= 5 and IDENTIFIER_PART.fullmatch(parts[-1]) else None
        return GitHubRepo(slug, folder)
    return None


def skill_install(repo: GitHubRepo, slug: str) -> str:
    return f"npx skills add {repo.slug} --skill {slug}"


def assess_security(
    repo_url: str | None,
    *,
    verification: str | None = None,
    audits: tuple[AuditSignal, ...] = (),
    warnings: tuple[str, ...] = (),
    withdrawn: bool = False,
) -> SecurityAssessment:
    outcomes = {audit.outcome for audit in audits}
    notes = list(warnings)
    if withdrawn or "fail" in outcomes:
        status: SecurityStatus = "red"
        notes.append("目录已撤回条目" if withdrawn else "上游审计报告高风险或严重问题")
    elif verification and repo_url and len(audits) == 3 and outcomes == {"pass"} and not warnings:
        status = "green"
        notes.append("发布者有来源认证，三个上游扫描均通过")
    elif verification or repo_url or audits or warnings:
        status = "yellow"
    else:
        status = "unreviewed"
    for audit in audits:
        if audit.outcome in {"warn", "fail"}:
            notes.append(f"{audit.provider} 报告 {audit.label}")
        elif audit.outcome == "pending":
            notes.append(f"{audit.provider} 尚无可判断的审计结果")
    if not audits:
        notes.append("本次快照无上游审计结果")
    if repo_url:
        notes.append("目录提供公开代码托管链接，仓库可访问性和版本仍需核对")
    return SecurityAssessment(
        status=status,
        is_verified=verification is not None,
        has_public_repo=repo_url is not None,
        verification_signals=(verification,) if verification else (),
        audit_signals=audits,
        risk_notes=tuple(notes),
    )
