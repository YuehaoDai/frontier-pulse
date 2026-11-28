"""Resolve official sitemap indexes and diff page metadata across clean observations."""

import gzip
import re
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from io import BytesIO
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

import httpx

from ...config.models import Sitemap
from ...public_data import clean_text, public_url, upstream_time, utc_time
from ...publication.schema import Evidence
from .http import MAX_BODY, CollectionError
from .models import Signal, SourceResult

_COLD_LIMIT = 5
_MAX_SITEMAPS = 128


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


def _diff(
    source: Sitemap,
    observed_at: datetime,
    pages: dict[str, str | None],
    previous: dict[str, str | None] | None,
) -> tuple[Signal, ...]:
    changed = [
        (url, lastmod)
        for url, lastmod in pages.items()
        if previous is None or url not in previous or (lastmod and previous[url] != lastmod)
    ]
    changed.sort(key=lambda row: (row[1] or "", row[0]), reverse=True)
    if previous is None:
        changed = changed[:_COLD_LIMIT]
    output = []
    for url, lastmod in changed:
        segment = unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
        title = clean_text(segment.replace("-", " "), 180) or source.name
        action = (
            "官方站点首次观察到该页面"
            if previous is None
            else "官方站点新增该页面"
            if url not in previous
            else "官方站点更新该页面的修改时间"
        )
        output.append(
            Signal(
                url=url,
                tool_url=f"https://{urlsplit(url).netloc}/",
                name=source.name,
                title=title,
                summary=f"{action}（Sitemap）。",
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
    previous: dict[str, str | None] | None,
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
