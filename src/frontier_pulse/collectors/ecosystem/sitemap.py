"""Resolve official sitemap indexes and diff page metadata across clean observations."""

import asyncio
import gzip
import json
import re
from collections import deque
from collections.abc import Callable, Collection
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import unquote, urljoin, urlsplit
from xml.etree import ElementTree

import httpx

from ...config.models import Sitemap
from ...public_data import clean_text, excluded_url, public_url, upstream_time, utc_time
from ...publication.schema import Evidence
from .http import MAX_BODY, CollectionError
from .models import Signal, SourceResult

SITEMAP_WINDOW = timedelta(days=14)
_COLD_LIMIT = 5
_MAX_SITEMAPS = 128
_PAGE_LIMIT = 25
_PAGE_TIMEOUT = 5.0
_PAGE_BYTES = 48 * 1024
_FIRST_SEEN = "官方站点首次观察到该页面（Sitemap）。"
_NEW_PAGE = "官方站点新增该页面（Sitemap）。"
_UPDATED_PAGE = "官方站点更新该页面的修改时间（Sitemap）。"
_UNENRICHED = frozenset({_FIRST_SEEN, _NEW_PAGE, _UPDATED_PAGE})
_PUBLISHED_FIELDS = ("article:published_time", "datepublished", "publication_date")


class _PageHead(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.head_done = False
        self.title_parts: list[str] | None = None
        self.json_ld_parts: list[str] | None = None
        self.json_ld_published_at: str | None = None
        self.fields: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.head_done = True
        if self.head_done:
            return
        if tag == "title":
            self.title_parts = []
        if tag == "script" and self.json_ld_published_at is None:
            media_type = dict(attrs).get("type") or ""
            if media_type.strip().casefold() == "application/ld+json":
                self.json_ld_parts = []
        if tag == "meta":
            values = dict(attrs)
            key = (
                (values.get("property") or values.get("name") or values.get("itemprop") or "")
                .strip()
                .casefold()
            )
            if key in {"description", "og:title", "og:description", *_PUBLISHED_FIELDS}:
                value = clean_text(values.get("content"), 180 if key == "og:title" else 500)
                if value:
                    self.fields.setdefault(key, value)

    def handle_data(self, data):
        if self.head_done:
            return
        if self.title_parts is not None:
            self.title_parts.append(data)
        if self.json_ld_parts is not None:
            self.json_ld_parts.append(data)

    def handle_endtag(self, tag):
        if tag == "title" and self.title_parts is not None and not self.head_done:
            title = clean_text("".join(self.title_parts), 180)
            if title:
                self.fields.setdefault("title", title)
            self.title_parts = None
        if tag == "script" and self.json_ld_parts is not None:
            self.json_ld_published_at = _json_ld_published_at("".join(self.json_ld_parts))
            self.json_ld_parts = None
        if tag == "head":
            self.head_done = True


def _json_ld_published_at(raw: str) -> str | None:
    try:
        nodes = deque([json.loads(raw)])
    except (ValueError, RecursionError):
        return None
    while nodes:
        node = nodes.popleft()
        if isinstance(node, dict):
            if published := upstream_time(node.get("datePublished")):
                return published
            nodes.append(node.get("@graph"))
        elif isinstance(node, list):
            nodes.extend(node)
    return None


async def _page_metadata(
    client: httpx.AsyncClient,
    url: str,
    excluded: frozenset[str],
) -> dict[str, str]:
    host = _host(url)
    try:
        async with asyncio.timeout(_PAGE_TIMEOUT):
            for _ in range(3):
                if not public_url(url) or _host(url) != host or excluded_url(url, excluded):
                    return {}
                async with client.stream("GET", url) as response:
                    if response.is_redirect and (location := response.headers.get("location")):
                        url = urljoin(url, location)
                        continue
                    content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
                    if not response.is_success or content_type.strip() not in {
                        "text/html",
                        "application/xhtml+xml",
                    }:
                        return {}
                    body = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=4096):
                        body.extend(chunk[: _PAGE_BYTES - len(body)])
                        if len(body) >= _PAGE_BYTES:
                            break
                    parser = _PageHead()
                    parser.feed(body.decode(response.encoding or "utf-8", errors="replace"))
                    parser.close()
                    fields = parser.fields
                    published = next(
                        (
                            value
                            for key in _PUBLISHED_FIELDS
                            if (value := upstream_time(fields.get(key)))
                        ),
                        parser.json_ld_published_at,
                    )
                    return {
                        key: value
                        for key, value in (
                            ("title", fields.get("og:title") or fields.get("title")),
                            ("summary", fields.get("og:description") or fields.get("description")),
                            ("published_at", published),
                        )
                        if value
                    }
    except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, ValueError, LookupError, OSError):
        pass
    return {}


async def _read_pages(urls, excluded, transport) -> dict[str, dict[str, str]]:
    slots = asyncio.Semaphore(6)
    async with httpx.AsyncClient(
        transport=transport,
        timeout=_PAGE_TIMEOUT,
        follow_redirects=False,
        headers={
            "User-Agent": "FrontierPulse/0.1 (public ecosystem tracker)",
            "Accept": "text/html, application/xhtml+xml",
            "Accept-Encoding": "identity",
            "Range": f"bytes=0-{_PAGE_BYTES - 1}",
        },
    ) as client:

        async def read(url):
            async with slots:
                return await _page_metadata(client, url, excluded)

        metadata = await asyncio.gather(*(read(url) for url in urls))
    return dict(zip(urls, metadata, strict=True))


def enrich_sitemap_pages(
    results: tuple[SourceResult, ...],
    sitemaps: list[Sitemap],
    excluded: frozenset[str],
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    retries: dict[str, list[Signal]] | None = None,
) -> tuple[SourceResult, ...]:
    hosts = {source.id: _host(str(source.url)) for source in sitemaps}
    pending = {}
    if retries:
        for result in results:
            if result.status == "failed" or result.source_id not in retries:
                continue
            current_urls = {public_url(row.url) for row in result.signals}
            pending[result.source_id] = tuple(
                row for row in retries[result.source_id] if public_url(row.url) not in current_urls
            )
    eligible = sorted(
        (
            (row.revision or "", row.url)
            for result in results
            for row in (*result.signals, *pending.get(result.source_id, ()))
            if row.summary in _UNENRICHED and hosts.get(result.source_id) == _host(row.url)
        ),
        reverse=True,
    )
    urls = list(dict.fromkeys(url for _, url in eligible))[:_PAGE_LIMIT]
    if not urls:
        return results
    metadata = asyncio.run(_read_pages(urls, excluded, transport))

    def enrich(row: Signal) -> Signal:
        if not (values := metadata.get(row.url)) or row.summary not in _UNENRICHED:
            return row
        fields = {key: value for key, value in values.items() if key != "published_at"}
        if "published_at" in values:
            fields["evidence"] = row.evidence.model_copy(
                update={"published_at": values["published_at"]},
            )
        return row.model_copy(update=fields)

    return tuple(
        result.model_copy(
            update={
                "signals": (
                    *(enrich(row) for row in result.signals),
                    *(
                        recovered
                        for row in pending.get(result.source_id, ())
                        if (recovered := enrich(row)).summary not in _UNENRICHED
                    ),
                )
            }
        )
        if result.source_id in hosts
        else result
        for result in results
    )


def _xml(body: bytes) -> ElementTree.Element:
    if body.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=BytesIO(body)) as stream:
            body = stream.read(MAX_BODY + 1)
    if len(body) > MAX_BODY:
        raise CollectionError("parse_error")
    text = body.decode("utf-8-sig")
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.I):
        raise CollectionError("parse_error")
    return ElementTree.fromstring(text)


def _lastmod(value: str | None) -> str | None:
    if value:
        value = value.strip()
        try:
            return (
                date.fromisoformat(value).isoformat() if len(value) == 10 else upstream_time(value)
            )
        except ValueError:
            pass
    return None


def _host(value: str) -> str:
    return (urlsplit(value).hostname or "").removeprefix("www.")


def _stale_lastmod(lastmod: str | None, cutoff: datetime) -> bool:
    if lastmod is None:
        return False
    if len(lastmod) == 10:
        return date.fromisoformat(lastmod) < cutoff.date()
    return datetime.fromisoformat(lastmod) < cutoff


def is_sitemap_article(source: Sitemap, url: str) -> bool:
    path = urlsplit(url).path.rstrip("/")
    for prefix in source.path_prefixes:
        base = prefix.rstrip("/")
        if path == base:
            return False
        if path.startswith(base + "/"):
            section = path.removeprefix(base + "/").split("/", 1)[0]
            return section not in {
                "team",
                "topic",
                "topics",
                "authors",
                "category",
                "tag",
                "tags",
                "page",
            }
    return True


def _diff(
    source: Sitemap,
    observed_at: datetime,
    pages: dict[str, str | None],
    previous: Collection[str] | None,
) -> tuple[Signal, ...]:
    cutoff = observed_at.astimezone(UTC) - SITEMAP_WINDOW
    additions = [
        (url, lastmod)
        for url, lastmod in pages.items()
        if is_sitemap_article(source, url)
        and (previous is None or (url not in previous and not _stale_lastmod(lastmod, cutoff)))
    ]
    additions.sort(key=lambda row: (row[1] or "", row[0]), reverse=True)
    if previous is None:
        additions = additions[:_COLD_LIMIT]
    summary = _FIRST_SEEN if previous is None else _NEW_PAGE
    output = []
    for url, lastmod in additions:
        segment = unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
        title = clean_text(segment.replace("-", " "), 180) or source.name
        output.append(
            Signal(
                url=url,
                tool_url=f"https://{urlsplit(url).netloc}/",
                name=source.name,
                title=title,
                summary=summary,
                event_kind="capability",
                revision=lastmod,
                version=None,
                evidence=Evidence(
                    source_id=source.id,
                    source_url=url,
                    observed_at=utc_time(observed_at),
                    published_at=None,
                    external_id=url,
                    kind="primary",
                ),
            )
        )
    return tuple(output)


def collect_sitemap(
    source: Sitemap,
    observed_at: datetime,
    get: Callable[[str], bytes],
    previous: Collection[str] | None,
) -> SourceResult:
    root_url = str(source.url)
    visited = {public_url(root_url)}
    host = _host(root_url)
    pending = deque([root_url])
    pages = {}
    bad_shard = False
    completed = 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        while pending:
            urls = tuple(pending.popleft() for _ in range(min(len(pending), 6)))
            reads = [pool.submit(lambda url: _xml(get(url)), url) for url in urls]
            for url, read in zip(urls, reads, strict=True):
                try:
                    root = read.result()
                    kind = root.tag.rsplit("}", 1)[-1]
                    if kind not in {"sitemapindex", "urlset"}:
                        raise CollectionError("parse_error")
                except (
                    CollectionError,
                    ElementTree.ParseError,
                    ValueError,
                    OSError,
                    EOFError,
                    httpx.HTTPError,
                ) as error:
                    if url == root_url:
                        if isinstance(error, CollectionError):
                            raise
                        if isinstance(error, httpx.HTTPError):
                            raise CollectionError("upstream_unavailable") from None
                        raise CollectionError("parse_error") from None
                    bad_shard = True
                    continue
                for node in root.findall("{*}sitemap" if kind == "sitemapindex" else "{*}url"):
                    raw = (node.findtext("{*}loc") or "").strip()
                    loc = public_url(raw)
                    if not loc or _host(loc) != host:
                        continue
                    if kind == "sitemapindex":
                        if loc in visited:
                            continue
                        if len(visited) >= _MAX_SITEMAPS:
                            bad_shard = True
                            continue
                        pending.append(raw)
                        visited.add(loc)
                    elif not source.path_prefixes or any(
                        urlsplit(loc).path.startswith(prefix)
                        or urlsplit(loc).path == prefix.rstrip("/")
                        for prefix in source.path_prefixes
                    ):
                        lastmod = _lastmod(node.findtext("{*}lastmod"))
                        pages[loc] = max(pages.get(loc) or "", lastmod or "") or None
                completed += kind == "urlset"
    if not completed and bad_shard:
        raise CollectionError("upstream_unavailable")
    if not completed:
        raise CollectionError("parse_error")
    signals = _diff(source, observed_at, pages, previous)
    return SourceResult(
        source_id=source.id,
        observed_at=observed_at,
        signals=signals,
        status="degraded" if bad_shard else "ok",
        issue_code="incomplete" if bad_shard else None,
        sitemap=None if bad_shard else pages,
    )
