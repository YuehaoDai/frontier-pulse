"""Source-isolated ecosystem collection."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import httpx

from ...config import Cadence, FrontierConfig, ModuleName
from ...config.models import Repository, Sitemap, Source
from .discovery import collect_discovery, verify_discovery_links
from .github import collect_repository
from .http import CollectionError, fetch
from .models import Signal, SourceResult
from .sitemap import collect_sitemap, enrich_sitemap_pages


def source_entries(config: FrontierConfig) -> list[Source | Sitemap | Repository]:
    return [
        *(source for source in config.sources.sources if source.module == ModuleName.ECOSYSTEM),
        *config.watchlist.sitemaps,
        *config.watchlist.repositories,
    ]


def collect_sources(
    config: FrontierConfig,
    at: datetime,
    client: httpx.Client,
    baselines: dict[str, set[str]],
    excluded: frozenset[str],
    cadence: Cadence,
    *,
    transport: httpx.BaseTransport | None = None,
    sitemap_retries: dict[str, list[Signal]] | None = None,
) -> tuple[SourceResult, ...]:
    keywords = [word for cat in config.taxonomy.ecosystem_categories for word in cat.keywords]

    def collect(source) -> SourceResult:
        try:
            if isinstance(source, Sitemap):
                return collect_sitemap(
                    source,
                    at,
                    lambda url: fetch(client, url).body,
                    baselines.get(source.id),
                )
            if isinstance(source, Repository):
                rows = collect_repository(source, at, client)
            else:
                rows = collect_discovery(source, at, client, keywords, excluded)
            return SourceResult(source_id=source.id, observed_at=at, signals=rows)
        except CollectionError as error:
            code = error.code
        except httpx.HTTPError:
            code = "upstream_unavailable"
        except (ValueError, TypeError, AttributeError, KeyError, IndexError, RecursionError):
            code = "parse_error"
        return SourceResult(source_id=source.id, observed_at=at, status="failed", issue_code=code)

    scheduled = [
        source
        for source in source_entries(config)
        if cadence == Cadence.WEEKLY or not isinstance(source, Source) or source.cadence == cadence
    ]
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = tuple(pool.map(collect, scheduled))
        # Keep a caller's synchronous-only test transport isolated from the network.
        if transport is None or isinstance(transport, httpx.AsyncBaseTransport):
            results = pool.submit(
                enrich_sitemap_pages,
                results,
                config.watchlist.sitemaps,
                excluded,
                transport,
                retries=sitemap_retries,
            ).result()
            results = pool.submit(verify_discovery_links, results, excluded, at, transport).result()
        return results
