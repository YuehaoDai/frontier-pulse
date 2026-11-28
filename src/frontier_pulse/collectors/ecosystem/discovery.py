"""Parse GitHub Trending, HN Algolia and the AINews edition index."""

import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from ...config.models import Source
from ...public_data import clean_text, excluded_url, public_url, upstream_time, utc_time
from ...publication.schema import Evidence
from ..extensions.common import REPO_SLUG, count
from .http import CollectionError, Response, fetch
from .models import Signal

_ARTICLES = re.compile(r"<article\b([^>]*)>(.*?)</article\s*>", re.S | re.I)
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


class Card(HTMLParser):
    def __init__(self, text: str) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self.heading_links: list[str] = []
        self.description = ""
        self.published_at = None
        self._parts: list[str] = []
        self._tag = ""
        self._href = ""
        self._heading: str | None = None
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs) -> None:
        attributes = dict(attrs)
        if tag == "time":
            self.published_at = upstream_time(attributes.get("datetime"))
        if tag in {"h1", "h2", "h3"}:
            self._heading = tag
        if tag in {"a", "p"}:
            self._tag, self._parts, self._href = tag, [], attributes.get("href") or ""

    def handle_data(self, data: str) -> None:
        if self._tag:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == self._heading:
            self._heading = None
        if tag != self._tag:
            return
        value = clean_text("".join(self._parts))
        if tag == "a":
            self.links.append((self._href, value))
            if self._heading:
                self.heading_links.append(self._href)
        elif not self.description:
            self.description = value
        self._tag = ""


def repository_slug(value: str) -> str | None:
    parts = urlsplit(value)
    if parts.hostname != "github.com":
        return None
    slug = "/".join(parts.path.strip("/").split("/")[:2]).removesuffix(".git")
    if REPO_SLUG.fullmatch(slug) and slug.split("/")[0] not in {"topics", "orgs", "users"}:
        return slug.casefold()
    return None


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
    rescan: bool = False,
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
        rescan=rescan,
        evidence=Evidence(
            source_id=source.id,
            source_url=evidence_url,
            observed_at=utc_time(at),
            published_at=published,
            external_id=external_id,
            kind="discovery",
        ),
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
        stars = next(
            (
                int(value.replace(",", ""))
                for href, value in card.links
                if href.endswith("/stargazers") and re.fullmatch(r"[0-9][0-9,]{0,14}", value)
            ),
            None,
        )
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
                rescan=True,
            )
        )
    if not found or not rows:
        raise CollectionError("parse_error")
    return tuple(rows)


def _news(source: Source, at, response: Response) -> tuple[Signal, ...]:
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
    return tuple(list(rows.values())[:20])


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
            rows[external_id] = _signal(
                source,
                at,
                url=url,
                evidence_url=discussion,
                title=title,
                summary="Hacker News 发现线索。",
                external_id=external_id,
                published=upstream_time(item.get("created_at")),
                counter=points,
                rescan=points is not None and points >= 30,
            )
    return tuple(rows.values())


def collect_discovery(source: Source, at, client, keywords, excluded) -> tuple[Signal, ...]:
    match source.id:
        case "github_trending":
            rows = _trending(source, at, fetch(client, str(source.url)))
        case "smol_ai_news" | "ainews":
            rows = _news(source, at, fetch(client, str(source.url)))
        case "hacker_news_algolia":
            rows = _hn(
                source, at, client, (*_AI_TERMS, *keywords) if source.domain == "ai" else keywords
            )
        case _:
            raise CollectionError("parse_error")
    return tuple(row for row in rows if not excluded_url(row.url, excluded))
