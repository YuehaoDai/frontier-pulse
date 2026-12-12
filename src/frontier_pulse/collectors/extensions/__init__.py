"""Collect public extension metadata without executing upstream content."""

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Lock
from urllib.parse import urljoin, urlsplit

import httpx

from ...config import FrontierConfig, ModuleName
from ...config.models import Source
from .catalogs import official_registry, smithery_catalog
from .common import Catalog, CatalogError, is_excluded, source_error
from .leaderboards import mcp_toplist, skills_leaderboard
from .models import ExtensionSourceResult


def _endpoint(source: Source) -> str:
    url = str(source.url)
    if source.id == "official_mcp_registry" and urlsplit(url).path not in {
        "/v0/servers",
        "/v0.1/servers",
    }:
        return urljoin(url, "/v0.1/servers")
    if source.id == "smithery_servers":
        return "https://registry.smithery.ai/servers"
    return url


def collect_extensions(
    config: FrontierConfig,
    source_ids: Sequence[str] | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
    observed_at: datetime | None = None,
) -> tuple[ExtensionSourceResult, ...]:
    """Read the selected public catalogs and preserve independent source outcomes."""
    available = {
        source.id: source
        for source in config.sources.sources
        if source.module == ModuleName.EXTENSIONS
    }
    selected = tuple(available) if source_ids is None else tuple(dict.fromkeys(source_ids))
    if not selected:
        raise ValueError("No extension sources selected")
    if unknown := set(selected) - available.keys():
        raise ValueError(f"Unknown extension sources: {', '.join(sorted(unknown))}")
    observed_at = observed_at or datetime.now(UTC)
    excluded_hosts = frozenset(
        source.url.host.rstrip(".").casefold()
        for source in config.sources.excluded_sources
        if source.url.host
    )

    def guard_request(request: httpx.Request) -> None:
        if is_excluded(request.url.host, excluded_hosts):
            raise CatalogError("Request targets an excluded host")
        if request.url.scheme not in {"http", "https"} or request.url.userinfo:
            raise CatalogError("Catalog requests require an HTTP(S) URL without credentials")

    audit_cache = {}
    audit_lock = Lock()
    with httpx.Client(
        transport=transport,
        follow_redirects=True,
        timeout=15,
        headers={
            "User-Agent": "FrontierPulse/0.1 (public catalog metadata)",
            "Accept": "application/json,text/html",
        },
        event_hooks={"request": [guard_request]},
    ) as client:
        def collect_one(source_id: str) -> ExtensionSourceResult:
            source = available[source_id]
            catalog = Catalog(source, _endpoint(source), observed_at, client, excluded_hosts)
            try:
                match source_id:
                    case "skills_sh_trending" | "skills_sh_leaderboard":
                        rows = skills_leaderboard(catalog, audit_cache, audit_lock)
                    case "official_mcp_registry":
                        rows = official_registry(catalog)
                    case "smithery_skills" | "smithery_servers":
                        rows = smithery_catalog(catalog)
                    case "mcp_toplist":
                        rows = mcp_toplist(catalog)
                    case _:
                        raise CatalogError("No adapter for this extension source")
            except Exception as error:
                return ExtensionSourceResult(
                    source_id=source_id,
                    source_url=catalog.endpoint,
                    status="failed",
                    observed_at=observed_at,
                    http_status=catalog.http_status,
                    error=source_error(error),
                    pages_fetched=catalog.pages_fetched,
                )
            items = {}
            for row in rows:
                items.setdefault(row.canonical_id, row)
            return ExtensionSourceResult(
                source_id=source_id,
                source_url=catalog.endpoint,
                status="ok",
                observed_at=observed_at,
                http_status=catalog.http_status,
                items=tuple(items.values()),
                pages_fetched=catalog.pages_fetched,
                upstream_total=catalog.upstream_total,
                has_more=catalog.has_more,
                warnings=tuple(catalog.warnings),
            )

        if len(selected) <= 1:
            return tuple(collect_one(source_id) for source_id in selected)
        with ThreadPoolExecutor(max_workers=min(6, len(selected))) as pool:
            return tuple(pool.map(collect_one, selected))
