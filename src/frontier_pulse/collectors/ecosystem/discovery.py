"""Collect discovery leads and verify public upstream release pages."""

import asyncio
import json
import re
import socket
from collections import defaultdict
from collections.abc import Iterable, Iterator
from contextlib import aclosing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from ...config.models import Source
from ...decision.rubrics import rule_injection_risk
from ...public_data import (
    clean_text,
    excluded_url,
    public_host,
    public_url,
    upstream_time,
    utc_time,
)
from ...publication.schema import Evidence
from ..extensions.common import REPO_SLUG, count
from .http import CollectionError, Response, fetch
from .models import Signal, SourceResult

_ARTICLES = re.compile(r"<article\b([^>]*)>(.*?)</article\s*>", re.S | re.I)
_STAR_GAIN = re.compile(r"(?<![\d,])(\d[\d,]{0,14})\s+stars?\s+(today|this week)\b", re.I)
_REPOSITORY_TOPIC = re.compile(
    r"\b(?:ai|llms?|agents?|agentic|mcp|rag|inference|evals?|embeddings?|multimodal|"
    r"skills|model serving|language models?|machine learning|deep learning|"
    r"neural networks?|developer tools?|devtools|cli|sdk|coding assistants?|"
    r"cursor (?:plugins?|rules|ide|agent)|"
    r"codex|claude|gemini|openai|anthropic|ollama|pytorch|vllm)\b"
    r"|人工智能|智能体|大模型|推理|多模态|开发工具",
    re.I,
)
_NON_SOFTWARE = re.compile(
    r"\b(?:awesome|curated (?:list|collection)|(?:a |the )?list of .*?(?:tools|agents|resources)|"
    r"interview (?:questions?|prep)|(?:study|lecture|course) notes|cheat sheets?|"
    r"step by step tutorial|(?:course|tutorial) (?:notes|slides|solutions)|"
    r"game launcher|food recipes?|meal planner|cooking recipes?|"
    r"landing page(?: template)?|marketing (?:site|website))\b"
    r"|面试题|学习笔记|资料合集|游戏启动器|菜谱",
    re.I,
)
_NON_REPO_PATHS = {
    "topics",
    "orgs",
    "users",
    "sponsors",
    "features",
    "marketplace",
    "collections",
    "settings",
    "search",
    "login",
    "about",
    "events",
}
_AI_TERMS = (
    "ai",
    "llm",
    "agent",
    "agents",
    "machine learning",
    "inference",
    "model",
    "chatgpt",
    "claude",
    "gemini",
    "codex",
    "ollama",
    "harness",
    "mcp",
    "openai",
    "anthropic",
)
DISCOVERY_LINK_SOURCES = frozenset({"hacker_news_algolia", "smol_ai_news"})
_NON_UPSTREAM_HOSTS = frozenset(
    {
        "github.com",
        "x.com",
        "twitter.com",
        "youtube.com",
        "youtu.be",
        "reddit.com",
        "news.ycombinator.com",
        "hn.algolia.com",
        "smol.ai",
        "latent.space",
        "substack.com",
        "medium.com",
        "linkedin.com",
        "t.co",
        "bit.ly",
        "discord.gg",
        "discord.com",
        "bsky.app",
        "facebook.com",
        "instagram.com",
        "threads.net",
        "tiktok.com",
        "vimeo.com",
        "lnkd.in",
        "tinyurl.com",
        "ow.ly",
        "buff.ly",
        "linktr.ee",
    }
)
_NEWS_LINK_LIMIT = 8
_VERIFICATION_LIMIT = 12
_PAGE_TIMEOUT = 5.0
_PAGE_BYTES = 96 * 1024
_REDIRECT_LIMIT = 3
_FRESH_WINDOW = timedelta(days=7)
_PUBLISHED_FIELDS = {"article:published_time", "datepublished", "publication_date"}


class Card(HTMLParser):
    def __init__(self, text: str) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self.heading_links: list[str] = []
        self.description = ""
        self.language: str | None = None
        self.published_at = None
        self.text_parts: list[str] = []
        self._link: list[str] | None = None
        self._paragraph: list[str] | None = None
        self._href = ""
        self._heading: str | None = None
        self._in_language = False
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs) -> None:
        attributes = dict(attrs)
        if tag == "time":
            self.published_at = upstream_time(attributes.get("datetime"))
        if tag in {"h1", "h2", "h3"}:
            self._heading = tag
        if tag == "span" and attributes.get("itemprop") == "programmingLanguage":
            self._in_language = True
        if tag == "a":
            self._link, self._href = [], attributes.get("href") or ""
        if tag == "p" and not self.description:
            self._paragraph = []
        elif tag == "br" and self._paragraph is not None:
            self._paragraph.append(" ")

    def handle_data(self, data: str) -> None:
        self.text_parts.append(data)
        if self._in_language:
            self.language = clean_text(data, 55) or self.language
        if self._link is not None:
            self._link.append(data)
        if self._paragraph is not None:
            self._paragraph.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "span":
            self._in_language = False
        if tag == self._heading:
            self._heading = None
        if tag == "a" and self._link is not None:
            self.links.append((self._href, clean_text("".join(self._link))))
            if self._heading:
                self.heading_links.append(self._href)
            self._link = None
        if tag == "p" and self._paragraph is not None:
            self.description = clean_text("".join(self._paragraph))
            self._paragraph = None


def repository_slug(value: str) -> str | None:
    parts = urlsplit(value)
    if parts.hostname != "github.com":
        return None
    slug = "/".join(parts.path.strip("/").split("/")[:2]).removesuffix(".git")
    if REPO_SLUG.fullmatch(slug) and slug.casefold().split("/")[0] not in _NON_REPO_PATHS:
        return slug.casefold()
    return None


def software_repository(slug: str, summary: str, topics: list[str] | None = None) -> bool:
    name = slug.split("/")[-1].replace("-", " ").replace("_", " ")
    description = summary.replace("-", " ").replace("_", " ")
    return (
        name not in {"food", "recipes", "cookbook", "notes", "interview"}
        and not _NON_SOFTWARE.search(f"{name} {description}")
        and bool(_REPOSITORY_TOPIC.search(f"{name} {description} {' '.join(topics or [])}"))
    )


def _signal(
    source: Source,
    at,
    *,
    url: str,
    evidence_url: str,
    title: str,
    summary: str,
    external_id: str | None,
    published: str | None = None,
    counter: int | None = None,
    **details,
) -> Signal:
    slug = repository_slug(url)
    return Signal(
        url=url,
        name=slug or title,
        title=title,
        summary=summary,
        repository=slug,
        tool_url=f"https://github.com/{slug}" if slug else None,
        counter=counter,
        evidence=Evidence(
            source_id=source.id,
            source_url=evidence_url,
            observed_at=utc_time(at),
            published_at=published,
            external_id=external_id,
            kind="discovery",
        ),
        **details,
    )


def _trending(source: Source, at, response: Response) -> tuple[Signal, ...]:
    rows = []
    found = False
    for attrs, text in _ARTICLES.findall(response.body.decode("utf-8", errors="replace")):
        if "Box-row" not in attrs:
            continue
        found = True
        card = Card(text)
        links = [
            (url, repository_slug(url))
            for href in card.heading_links
            if (url := public_url(urljoin(response.url, href)))
            and len(urlsplit(url).path.strip("/").split("/")) == 2
        ]
        if not (repo := next(((url, slug) for url, slug in links if slug), None)):
            continue
        url, slug = repo
        if source.domain == "ai" and not software_repository(slug, card.description):
            continue
        counts = {
            urlsplit(href).path.rsplit("/", 1)[-1]: int(value.replace(",", ""))
            for href, value in card.links
            if re.fullmatch(r"\d{1,3}(?:,\d{3})+|\d{1,15}", value)
        }
        gain = _STAR_GAIN.search(" ".join(card.text_parts))
        stars = counts.get("stargazers")
        rows.append(
            _signal(
                source,
                at,
                url=url,
                evidence_url=public_url(response.url),
                title=slug,
                summary=card.description,
                external_id=slug,
                counter=stars,
                stars=stars,
                forks=counts.get("forks"),
                language=card.language,
                stars_delta=int(gain[1].replace(",", "")) if gain else None,
                delta_window=("day" if gain[2].casefold() == "today" else "week") if gain else None,
                rescan=stars is not None,
            )
        )
    if not found:
        raise CollectionError("parse_error")
    return tuple(rows)


def _recent_repositories(source: Source, at: datetime, client) -> tuple[Signal, ...]:
    cutoff = at.astimezone(UTC).date() - timedelta(days=21)
    response = fetch(
        client,
        "https://api.github.com/search/repositories",
        params={
            "q": f"topic:ai created:>={cutoff} stars:>=80 archived:false fork:false",
            "sort": "stars",
            "order": "desc",
            "per_page": 12,
        },
        timeout=6,
    )
    data = response.json()
    if not isinstance(data, dict) or not isinstance(items := data.get("items"), list):
        raise CollectionError("parse_error")
    rows = []
    for item in items[:12]:
        if not isinstance(item, dict) or not (url := public_url(item.get("html_url"))):
            continue
        slug = repository_slug(url)
        description = clean_text(item.get("description"))
        topics = repo_topics(item.get("topics"))
        stars = count(item.get("stargazers_count"))
        if (
            not slug
            or stars is None
            or item.get("archived")
            or item.get("fork")
            or not software_repository(slug, description, topics)
        ):
            continue
        rows.append(
            _signal(
                source,
                at,
                url=url,
                evidence_url=public_url(response.url),
                title=slug,
                summary=description,
                external_id=slug,
                stars=stars,
                counter=stars,
                forks=count(item.get("forks_count")),
                language=clean_text(item.get("language"), 55) or None,
                topics=topics,
                rescan=True,
            )
        )
    return tuple(rows)


def repo_topics(value: object) -> list[str] | None:
    if isinstance(value, list):
        return [text for item in value[:20] if (text := clean_text(item, 55))]
    return None


def _github_discovery(source: Source, at: datetime, client) -> tuple[Signal, ...]:
    rows = []
    seen = set()
    successful = False
    failure = CollectionError("upstream_unavailable")
    for window in ("daily", "weekly"):
        try:
            response = fetch(client, str(source.url), params={"since": window}, timeout=10)
            for row in _trending(source, at, response):
                key = (row.repository, row.delta_window)
                if key not in seen:
                    rows.append(row)
                    seen.add(key)
            successful = True
        except CollectionError as error:
            if window == "daily":
                failure = error
        except httpx.HTTPError:
            continue
    if source.domain == "ai":
        try:
            rows.extend(_recent_repositories(source, at, client))
            successful = True
        except (httpx.HTTPError, ValueError, RecursionError):
            # The optional Search endpoint has independent, tighter rate limits.
            pass
    if not successful:
        raise failure
    return tuple(rows)


def _public_links(html: str, page_url: str) -> Iterator[tuple[str, str]]:
    for href, title in Card(html).links:
        try:
            url = public_url(urljoin(page_url, href))
        except ValueError:
            continue
        if url:
            yield url, title


def _repo_links(links: Iterable[tuple[str, str]], *, limit: int) -> list[str]:
    return list(dict.fromkeys(slug for url, _ in links if (slug := repository_slug(url))))[:limit]


def _upstream_url(value: str, excluded: frozenset[str]) -> str | None:
    url = public_url(value)
    if url and not excluded_url(url, excluded) and not excluded_url(url, _NON_UPSTREAM_HOSTS):
        return url
    return None


def _news(source: Source, at: datetime, client, excluded: frozenset[str]) -> tuple[Signal, ...]:
    response = fetch(client, str(source.url))
    rows = {}
    for attrs, text in _ARTICLES.findall(response.body.decode("utf-8", errors="replace")):
        if "post-card" not in attrs:
            continue
        card = Card(text)
        for href, title in card.links:
            url = public_url(urljoin(response.url, href))
            if url and "/p/ainews-" in urlsplit(url).path and title:
                rows.setdefault(
                    url,
                    _signal(
                        source,
                        at,
                        url=url,
                        evidence_url=url,
                        title=title,
                        summary=card.description,
                        published=card.published_at,
                        external_id=url,
                    ),
                )
    if not rows:
        raise CollectionError("parse_error")
    editions = list(rows.values())[:20]
    mentions = []
    articles = {}
    for edition in editions[:2]:
        published = edition.evidence.published_at
        if published and at - datetime.fromisoformat(published) > _FRESH_WINDOW:
            continue
        try:
            page = fetch(client, edition.url, timeout=5, limit=1024 * 1024, truncate=True)
            links = list(_public_links(page.body.decode("utf-8", errors="replace"), page.url))
        except (httpx.HTTPError, ValueError, RecursionError):
            continue
        for slug in _repo_links(links, limit=30):
            mentions.append(
                _signal(
                    source,
                    at,
                    url=f"https://github.com/{slug}",
                    evidence_url=edition.url,
                    title=edition.title,
                    summary=edition.summary,
                    external_id=slug,
                    published=published,
                )
            )
        for url, title in links:
            if len(articles) >= _NEWS_LINK_LIMIT:
                break
            if url in articles or not _upstream_url(url, excluded):
                continue
            if url == f"https://{urlsplit(url).netloc}/":
                continue
            articles[url] = _signal(
                source,
                at,
                url=url,
                evidence_url=edition.url,
                title=title or edition.title,
                summary="",
                external_id=url,
                published=published,
            )
    return (*editions, *mentions, *articles.values())


def _hn(source: Source, at, client, keywords) -> tuple[Signal, ...]:
    rows = {}
    query_terms = ("AI",) if source.domain == "ai" else tuple(dict.fromkeys(keywords))[:3]
    queries = [(term, "story") for term in query_terms] + [("", "show_hn")]
    for query, tag in queries:
        data = fetch(
            client,
            str(source.url),
            params={
                "query": query,
                "tags": tag,
                "hitsPerPage": 35,
                "numericFilters": f"created_at_i>{int(at.timestamp()) - 2 * 86400}",
            },
        ).json()
        if not isinstance(data, dict) or not isinstance(data.get("hits"), list):
            raise CollectionError("parse_error")
        for item in data["hits"]:
            if not isinstance(item, dict):
                continue
            external_id, title = item.get("objectID"), clean_text(item.get("title"), 240)
            if (
                not isinstance(external_id, str)
                or not external_id.isascii()
                or not external_id.isdigit()
                or not title
            ):
                continue
            if not query and not any(
                re.search(rf"(?<!\w){re.escape(term)}(?!\w)", title, re.I) for term in keywords
            ):
                continue
            discussion = f"https://news.ycombinator.com/item?id={external_id}"
            url = public_url(item.get("url")) or discussion
            points = count(item.get("points"))
            body = item.get("story_text")
            if isinstance(body, str) and not repository_slug(url):
                links = _repo_links(_public_links(body[:8000], discussion), limit=1)
                if links:
                    url = f"https://github.com/{links[0]}"
            rows[external_id] = _signal(
                source,
                at,
                url=url,
                evidence_url=discussion,
                title=title,
                summary=clean_text(body) if isinstance(body, str) and "<" not in body else "",
                external_id=external_id,
                published=upstream_time(item.get("created_at")),
                counter=points,
                comments=count(item.get("num_comments")),
            )
    return tuple(rows.values())


def collect_discovery(source: Source, at, client, keywords, excluded) -> tuple[Signal, ...]:
    match source.id:
        case "github_trending":
            rows = _github_discovery(source, at, client)
        case "smol_ai_news" | "ainews":
            rows = _news(source, at, client, excluded)
        case "hacker_news_algolia":
            rows = _hn(
                source, at, client, (*_AI_TERMS, *keywords) if source.domain == "ai" else keywords
            )
        case _:
            raise CollectionError("parse_error")
    return tuple(row for row in rows if not excluded_url(row.url, excluded))


def _json_dates(raw: str) -> Iterator[str]:
    try:
        nodes = [json.loads(raw)]
    except (ValueError, RecursionError):
        return
    while nodes:
        node = nodes.pop()
        if isinstance(node, dict):
            if isinstance(value := node.get("datePublished"), str):
                yield value
            nodes.append(node.get("@graph"))
        elif isinstance(node, list):
            nodes.extend(reversed(node))


class _UpstreamHead(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.done = False
        self.fields: dict[str, str] = {}
        self.dates: list[str] = []
        self._capture: str | None = None
        self._parts: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        if tag == "body":
            self.done = True
        if self.done:
            return
        attributes = dict(attrs)
        if tag == "title" or (
            tag == "script"
            and (attributes.get("type") or "").strip().casefold() == "application/ld+json"
        ):
            self._capture = tag
            self._parts = []
        if tag == "meta" and (content := (attributes.get("content") or "").strip()):
            key = (
                next(
                    (
                        attributes[key]
                        for key in ("property", "name", "itemprop")
                        if attributes.get(key)
                    ),
                    "",
                )
                .casefold()
                .strip()
            )
            if key in _PUBLISHED_FIELDS:
                self.dates.append(content)
            elif key in {"og:title", "og:description", "description"}:
                self.fields.setdefault(key, content)

    def handle_data(self, data: str) -> None:
        if not self.done and self._capture:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "head":
            self.done = True
        if self.done or tag != self._capture:
            return
        value = "".join(self._parts)
        if tag == "title":
            self.fields.setdefault("title", value)
        else:
            self.dates.extend(_json_dates(value))
        self._capture = None


def _published_time(value: str) -> datetime | None:
    try:
        time = datetime.fromisoformat(value.strip())
        return time.replace(tzinfo=UTC) if time.tzinfo is None else time.astimezone(UTC)
    except (ValueError, OverflowError):
        return None


@dataclass(frozen=True)
class _VerifiedPage:
    url: str
    title: str
    summary: str
    published_at: str | None


def _verified_metadata(
    url: str, html: str, at: datetime, *, truncated: bool
) -> _VerifiedPage | None:
    # Editorial rules also use GitHub parsing, which imports this module.
    from ...pipeline.editorial import is_editorial_noise

    head = _UpstreamHead()
    head.feed(html)
    head.close()
    if truncated and not head.done:
        return None
    title = clean_text(head.fields.get("og:title") or head.fields.get("title"), _PAGE_BYTES)
    summary = clean_text(
        head.fields.get("og:description") or head.fields.get("description"), _PAGE_BYTES
    )
    if (
        not any(char.isalnum() for char in title)
        or len(summary) < 25
        or is_editorial_noise(title, summary)
        or rule_injection_risk(title, summary)
    ):
        return None
    dates = [time for value in head.dates if (time := _published_time(value)) is not None]
    if any(not at - _FRESH_WINDOW <= time <= at + timedelta(days=1) for time in dates):
        return None
    return _VerifiedPage(
        url, title[:180].rstrip(), summary[:500].rstrip(), utc_time(dates[0]) if dates else None
    )


class _PublicPageTransport(httpx.AsyncHTTPTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host.rstrip(".")
        addresses = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        ips = [address[4][0] for address in addresses]
        if not ips or not all(public_host(ip) for ip in ips):
            raise httpx.ConnectError("Upstream DNS did not return exclusively public addresses")
        # Prefer IPv4 for runners without IPv6 egress.
        ip = next((address[4][0] for address in addresses if address[0] == socket.AF_INET), ips[0])

        # Connect to the checked address and keep certificate validation on the original hostname.
        headers = request.headers.copy()
        headers["Connection"] = "close"
        pinned = httpx.Request(
            request.method,
            request.url.copy_with(host=ip),
            headers=headers,
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": host},
        )
        return await super().handle_async_request(pinned)


async def _verify_page(
    client: httpx.AsyncClient, url: str, excluded: frozenset[str], at: datetime
) -> _VerifiedPage | None:
    try:
        async with asyncio.timeout(_PAGE_TIMEOUT):
            for _ in range(_REDIRECT_LIMIT + 1):
                final_url = _upstream_url(url, excluded)
                if not final_url:
                    return None
                request = client.build_request("GET", url)
                try:
                    response = await client.send(request, stream=True)
                except AssertionError:
                    # A supplied transport can reject routes outside its configured sources.
                    return None
                async with aclosing(response):
                    if response.has_redirect_location:
                        url = urljoin(url, response.headers["location"])
                        continue
                    media_type = (
                        response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                    )
                    encoding = response.headers.get("content-encoding", "identity").strip().lower()
                    if (
                        not response.is_success
                        or media_type not in {"text/html", "application/xhtml+xml"}
                        or encoding != "identity"
                    ):
                        return None
                    body = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=4096):
                        body.extend(chunk[: _PAGE_BYTES - len(body)])
                        if len(body) >= _PAGE_BYTES:
                            break
                    return _verified_metadata(
                        final_url,
                        body.decode(response.encoding or "utf-8", errors="replace"),
                        at,
                        truncated=len(body) == _PAGE_BYTES,
                    )
    except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, ValueError, LookupError, OSError):
        pass
    return None


async def _verify_pages(
    urls: Iterable[str],
    excluded: frozenset[str],
    at: datetime,
    transport: httpx.AsyncBaseTransport | None,
) -> list[_VerifiedPage | None]:
    slots = asyncio.Semaphore(6)
    if transport is None:
        transport = _PublicPageTransport(
            trust_env=False, limits=httpx.Limits(max_connections=6, max_keepalive_connections=0)
        )
    async with httpx.AsyncClient(
        transport=transport,
        timeout=_PAGE_TIMEOUT,
        follow_redirects=False,
        trust_env=False,
        headers={
            "User-Agent": "FrontierPulse/0.1 (public ecosystem tracker)",
            "Accept": "text/html, application/xhtml+xml",
            "Accept-Encoding": "identity",
            "Range": f"bytes=0-{_PAGE_BYTES - 1}",
        },
    ) as client:

        async def read(url: str) -> _VerifiedPage | None:
            async with slots:
                return await _verify_page(client, url, excluded, at)

        return await asyncio.gather(*(read(url) for url in urls))


def verify_discovery_links(
    results: tuple[SourceResult, ...],
    excluded: frozenset[str],
    at: datetime,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[SourceResult, ...]:
    candidates = sorted(
        (
            (url, index, row)
            for index, result in enumerate(results)
            if result.source_id in DISCOVERY_LINK_SOURCES
            for row in result.signals
            if row.evidence.kind == "discovery"
            and (url := _upstream_url(row.url, excluded))
            and url != public_url(row.evidence.source_url)
            and (
                result.source_id == "smol_ai_news"
                or (row.counter or 0) >= 50
                or (row.comments or 0) >= 30
            )
        ),
        key=lambda item: (
            item[2].evidence.source_id != "hacker_news_algolia",
            -(item[2].counter or 0),
            -(item[2].comments or 0),
        ),
    )
    selected = {}
    for url, index, row in candidates:
        selected.setdefault(url, (index, row))
        if len(selected) >= _VERIFICATION_LIMIT:
            break
    if not selected:
        return results

    pages = asyncio.run(_verify_pages(selected, excluded, at, transport))
    promoted = defaultdict(list)
    redirects = {}
    verified_urls = set()
    for (url, (index, row)), page in zip(selected.items(), pages, strict=True):
        if page is None:
            continue
        if url != page.url:
            redirects[url] = page.url
        if page.url in verified_urls:
            continue
        verified_urls.add(page.url)
        host = urlsplit(page.url).netloc
        promoted[index].append(
            row.model_copy(
                update={
                    "url": page.url,
                    "tool_url": f"https://{host}/",
                    "name": host,
                    "title": page.title,
                    "summary": page.summary,
                    "event_kind": "capability",
                    "evidence": Evidence(
                        source_id=results[index].source_id,
                        source_url=page.url,
                        observed_at=row.evidence.observed_at,
                        published_at=page.published_at or row.evidence.published_at,
                        external_id=page.url,
                        kind="primary",
                    ),
                }
            )
        )

    return tuple(
        result.model_copy(
            update={
                "signals": (
                    *result.signals,
                    # Retain the observed link and associate its discussion with the final page too.
                    *(
                        row.model_copy(update={"url": target})
                        for row in result.signals
                        if row.evidence.kind == "discovery"
                        and (target := redirects.get(public_url(row.url)))
                    ),
                    *promoted.get(index, ()),
                )
            }
        )
        if result.source_id in DISCOVERY_LINK_SOURCES
        else result
        for index, result in enumerate(results)
    )
