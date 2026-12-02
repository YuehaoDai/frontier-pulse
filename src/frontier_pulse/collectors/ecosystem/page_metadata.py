"""Read publication metadata from a bounded HTML page."""

import json
import re
from collections import defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

PAGE_BYTES = 96 * 1024
_PUBLISHED_FIELDS = ("article:published_time", "datepublished", "publication_date")
_PATH_DATE = re.compile(r"/([0-9]{4})/([0-9]{2})/([0-9]{2})(?=/|$)")
_NEWS_DATE = re.compile(r"/news([0-9]{2})([0-9]{2})([0-9]{2})(?=/|$)")
_CONTENT_TAGS = {"article", "main"}


def _published_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        time = datetime.fromisoformat(value.strip())
        return time.replace(tzinfo=UTC) if time.tzinfo is None else time.astimezone(UTC)
    except (ValueError, OverflowError):
        return None


def _json_ld_dates(raw: str) -> Iterator[datetime]:
    try:
        nodes = [json.loads(raw)]
    except (ValueError, RecursionError):
        return
    while nodes:
        node = nodes.pop()
        if isinstance(node, dict):
            if published := _published_time(node.get("datePublished")):
                yield published
            if "@graph" in node:
                nodes.append(node["@graph"])
        elif isinstance(node, list):
            nodes.extend(reversed(node))


def _url_date(url: str) -> datetime | None:
    path = unquote(urlsplit(url).path)
    for pattern, century in ((_PATH_DATE, ""), (_NEWS_DATE, "20")):
        for year, month, day in pattern.findall(path):
            if published := _published_time(f"{century}{year}-{month}-{day}"):
                return published
    return None


class PageMetadata(HTMLParser):
    def __init__(self, html: str) -> None:
        super().__init__()
        self.head_done = False
        self.fields: dict[str, str] = {}
        self._meta_dates: dict[str, list[datetime]] = defaultdict(list)
        self._json_dates: list[datetime] = []
        self._body_time: datetime | None = None
        self._content_time: datetime | None = None
        self._content_depth = 0
        self._capture: str | None = None
        self._parts: list[str] = []
        self.feed(html)
        self.close()

    def publication_dates(self, url: str) -> tuple[datetime, ...]:
        """Return explicit dates in priority order, or the first usable fallback."""
        dates = tuple(
            date for field in _PUBLISHED_FIELDS for date in self._meta_dates.get(field, ())
        ) + tuple(self._json_dates)
        if dates:
            return dates
        fallback = self._content_time or self._body_time or _url_date(url)
        return (fallback,) if fallback is not None else ()

    def handle_starttag(self, tag, attrs) -> None:
        if tag == "body":
            self.head_done = True
        attributes = dict(attrs)
        if (tag == "title" and not self.head_done) or (
            tag == "script"
            and (attributes.get("type") or "").strip().casefold() == "application/ld+json"
        ):
            self._capture = tag
            self._parts = []
        if not self.head_done and tag == "meta":
            key = (
                (
                    attributes.get("property")
                    or attributes.get("name")
                    or attributes.get("itemprop")
                    or ""
                )
                .strip()
                .casefold()
            )
            content = (attributes.get("content") or "").strip()
            if key in _PUBLISHED_FIELDS:
                if published := _published_time(content):
                    self._meta_dates[key].append(published)
            elif content and key in {"og:title", "og:description", "description"}:
                self.fields.setdefault(key, content)
        elif self.head_done:
            if tag in _CONTENT_TAGS:
                self._content_depth += 1
            elif tag == "time" and (published := _published_time(attributes.get("datetime"))):
                if self._body_time is None:
                    self._body_time = published
                if self._content_depth and self._content_time is None:
                    self._content_time = published

    def handle_data(self, data: str) -> None:
        if self._capture is not None:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "head":
            self.head_done = True
        elif tag in _CONTENT_TAGS and self._content_depth:
            self._content_depth -= 1
        if tag != self._capture:
            return
        value = "".join(self._parts).strip()
        if tag == "script":
            self._json_dates.extend(_json_ld_dates(value))
        elif value and not self.head_done:
            self.fields.setdefault("title", value)
        self._capture = None
        self._parts = []
