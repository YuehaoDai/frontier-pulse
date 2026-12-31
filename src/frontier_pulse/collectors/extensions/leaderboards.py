"""Parse server-rendered skills.sh and MCP Toplist leaderboards."""

import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urljoin

import httpx

from .common import (
    IDENTIFIER_PART,
    REPO_SLUG,
    Catalog,
    CatalogError,
    GitHubRepo,
    assess_security,
    count,
    github_repo,
    is_excluded,
    object_or_empty,
    plain_text,
    qualified_name,
    skill_install,
    source_error,
)
from .models import AuditSignal, ExtensionItem, ExtensionMetrics

_FLIGHT_SCRIPT = re.compile(
    r"<script(?:\s[^>]*)?>\s*self\.__next_f\.push\((\[[^\r\n]*?\])\)\s*;?\s*</script>",
)
_SKILL_PATH = re.compile(r"/([^/]+/[^/]+)/([^/]+)")
_DOMAIN_SOURCE = re.compile(
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}",
)


def _weekly_installs(row: dict) -> int | None:
    weeks = row.get("weeklyInstalls")
    return count(weeks[-1]) if isinstance(weeks, list) and weeks else count(weeks)


def _skill_props(body: str, view: str) -> tuple[dict, bool]:
    # Next.js may split a single JSON record across multiple inline script tags.
    chunks = []
    for script in _FLIGHT_SCRIPT.finditer(body):
        try:
            frame = json.loads(script[1])
        except ValueError:
            continue
        if len(frame) == 2 and frame[0] == 1 and isinstance(frame[1], str):
            chunks.append(frame[1])
    fallback_all_time = None
    for line in "".join(chunks).split("\n"):
        if '"initialSkills"' not in line:
            continue
        try:
            stack = [json.loads(line.partition(":")[2])]
        except ValueError:
            continue
        while stack:
            value = stack.pop()
            if isinstance(value, list):
                stack.extend(value)
            elif isinstance(value, dict):
                rows = value.get("initialSkills")
                if isinstance(rows, list):
                    if value.get("view") == view:
                        return value, False
                    if (
                        view == "trending"
                        and value.get("view") == "all-time"
                        and fallback_all_time is None
                        and any((_weekly_installs(object_or_empty(raw)) or 0) > 0 for raw in rows)
                    ):
                        fallback_all_time = value
                stack.extend(value.values())
    if fallback_all_time is not None:
        return fallback_all_time, True
    raise CatalogError(f"Could not locate skills.sh {view} leaderboard metadata")


class _AuditRows(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[tuple[str, list[str]]] = []
        self.row: tuple[str, list[str]] | None = None
        self.span: list[str] | None = None

    def handle_starttag(self, tag, attrs) -> None:
        if tag == "a":
            attributes = dict(attrs)
            path = attributes.get("href") or ""
            classes = (attributes.get("class") or "").split()
            if _SKILL_PATH.fullmatch(path) and any(s.startswith("grid-cols-") for s in classes):
                self.row = (path, [])
        if tag == "span" and self.row:
            self.span = []

    def handle_data(self, data) -> None:
        if self.span is not None:
            self.span.append(data)

    def handle_endtag(self, tag) -> None:
        if tag == "span" and self.row and self.span is not None:
            self.row[1].append(plain_text("".join(self.span), 32))
            self.span = None
        if tag == "a" and self.row:
            self.rows.append(self.row)
            self.row = None
            self.span = None


_AUDIT_PROVIDERS = (
    ("Gen Agent Trust Hub", "agent-trust-hub"),
    ("Socket", "socket"),
    ("Snyk", "snyk"),
)
_AUDIT_OUTCOMES = {
    "Safe": "pass",
    "Low Risk": "pass",
    "0 alerts": "pass",
    "Med Risk": "warn",
    "Medium Risk": "warn",
    "High Risk": "fail",
    "Critical": "fail",
    "Malicious": "fail",
    "Pending": "pending",
}


def _parse_audits(body: str, origin: str) -> dict[str, tuple[AuditSignal, ...]]:
    parser = _AuditRows()
    parser.feed(body)
    parser.close()
    result = {}
    for path, labels in parser.rows:
        match = _SKILL_PATH.fullmatch(path)
        if (
            len(labels) != len(_AUDIT_PROVIDERS)
            or match is None
            or not REPO_SLUG.fullmatch(match[1])
            or not IDENTIFIER_PART.fullmatch(match[2])
        ):
            continue
        signals = []
        for (provider, slug), label in zip(_AUDIT_PROVIDERS, labels, strict=True):
            outcome = _AUDIT_OUTCOMES.get(label)
            if provider == "Socket" and re.fullmatch(r"[1-9][0-9]{0,7} alerts?", label):
                outcome = "warn"
            if outcome:
                signals.append(
                    AuditSignal(
                        provider=provider,
                        outcome=outcome,
                        label=label,
                        url=urljoin(origin, f"{path}/security/{slug}"),
                    )
                )
        result[path.lower()] = tuple(signals)
    if not result:
        raise CatalogError("No recognizable skills.sh audit rows")
    return result


def skills_leaderboard(
    catalog: Catalog,
    audit_cache: dict[str, tuple[dict[str, tuple[AuditSignal, ...]], str | None]],
) -> list[ExtensionItem]:
    trending = catalog.source.id == "skills_sh_trending"
    props, derived_trending = _skill_props(catalog.get(), "trending" if trending else "all-time")
    audit_url = urljoin(catalog.endpoint, "/audits")
    if audit_url not in audit_cache:
        try:
            audit_cache[audit_url] = (
                _parse_audits(catalog.get(audit_url, auxiliary=True), catalog.endpoint),
                None,
            )
        except (CatalogError, httpx.HTTPError) as error:
            audit_cache[audit_url] = (
                {},
                f"skills.sh audit coverage unavailable ({source_error(error)})",
            )
    audits, audit_error = audit_cache[audit_url]
    if audit_error:
        catalog.warnings.append(audit_error)
    rows = props["initialSkills"]
    if derived_trending:
        rows = sorted(
            (
                row
                for raw in rows
                if ((_weekly_installs(row := object_or_empty(raw))) or 0) > 0
            ),
            key=lambda row: (
                -(_weekly_installs(row) or 0),
                -(count(row.get("installs")) or 0),
                str(row.get("source") or ""),
                str(row.get("skillId") or ""),
            ),
        )
    catalog.upstream_total = count(props.get("totalSkills"))
    catalog.has_more = catalog.upstream_total is not None and catalog.upstream_total > len(rows)
    items = []
    for index, raw in enumerate(rows, start=1):
        row = object_or_empty(raw)
        source, slug = row.get("source"), row.get("skillId")
        if not isinstance(source, str):
            continue
        if not isinstance(slug, str) or not IDENTIFIER_PART.fullmatch(slug):
            continue
        if REPO_SLUG.fullmatch(source):
            repo = GitHubRepo(source)
            identity = f"github.com/{source}"
        elif (
            len(source) <= 253
            and _DOMAIN_SOURCE.fullmatch(source)
            and not is_excluded(source, catalog.excluded_hosts)
        ):
            repo, identity = None, source
        else:
            continue
        path = f"/{source}/{slug}" if repo else f"/site/{source}/{slug}"
        repo_url = repo.url if repo else None
        installs = count(row.get("installs"))
        weekly = _weekly_installs(row)
        rank = len(items) + 1 if derived_trending else index
        metrics = (
            ExtensionMetrics(
                recent_installs=weekly,
                weekly_installs=weekly,
                total_installs=installs,
                rank=rank,
            )
            if derived_trending
            else ExtensionMetrics(
                recent_installs=installs if trending else None,
                total_installs=None if trending else installs,
                weekly_installs=None if trending else weekly,
                rank=rank,
            )
        )
        items.append(
            catalog.item(
                extension_type="skill",
                canonical_id=f"skill:{identity.lower()}/{slug.lower()}",
                name=plain_text(row.get("name"), 180) or slug,
                publisher=source.split("/")[0],
                source_url=urljoin(catalog.endpoint, path),
                repo_url=repo_url,
                install_command=skill_install(repo, slug) if repo else None,
                metrics=metrics,
                security=assess_security(
                    repo_url,
                    verification="skills.sh 官方标签" if row.get("isOfficial") is True else None,
                    audits=audits.get(path.lower(), ()),
                ),
            )
        )
    if rows and not items:
        raise CatalogError("skills.sh page has no recognizable skill metadata")
    return items


@dataclass
class _Cell:
    tag: str
    text: list[str] = field(default_factory=list)
    links: list[tuple[str, list[str]]] = field(default_factory=list)

    def value(self) -> str:
        return plain_text(" ".join(self.text), 180)


class _ToplistRows(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[_Cell]]] = []
        self.table: list[list[_Cell]] | None = None
        self.row: list[_Cell] | None = None
        self.cell: _Cell | None = None
        self.link: list[str] | None = None
        self.has_next_page = False

    def handle_starttag(self, tag, attrs) -> None:
        if tag == "table":
            self.table = []
        elif tag == "tr" and self.table is not None:
            self.row = []
        elif tag in {"th", "td"} and self.row is not None:
            self.cell = _Cell(tag)
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            if href.startswith("/mcp-server-list?page="):
                self.has_next_page = True
            if self.cell is not None:
                self.link = []
                self.cell.links.append((href, self.link))

    def handle_endtag(self, tag) -> None:
        if tag == "a":
            self.link = None
        elif tag in {"td", "th"} and self.row is not None and self.cell is not None:
            self.row.append(self.cell)
            self.cell = self.link = None
        elif tag == "tr" and self.table is not None and self.row:
            self.table.append(self.row)
            self.row = None
        elif tag == "table" and self.table is not None:
            self.tables.append(self.table)
            self.table = None

    def handle_data(self, data) -> None:
        if self.cell is not None:
            self.cell.text.append(data)
        if self.link is not None:
            self.link.append(data)


def _ranked_mcp_item(catalog: Catalog, cells: dict[str, _Cell]) -> ExtensionItem | None:
    server_link = next(
        ((href, title) for href, title in cells["server"].links if href.startswith("/server/")),
        None,
    )
    if server_link is None:
        return None
    href, title = server_link
    qualified = unquote(href.removeprefix("/server/"))
    parts = qualified.split("/")
    if len(parts) == 3 and parts[0] in {"glama", "mcp.so"}:
        namespace, short_name = parts[1:]
        if not REPO_SLUG.fullmatch(f"{namespace}/{short_name}"):
            return None
    elif len(parts) == 2 and qualified_name(qualified):
        namespace, short_name = parts
    else:
        return None
    repo = next(
        (
            repo
            for href, _ in cells.get("repository", _Cell("td")).links
            if (repo := github_repo(href))
        ),
        None,
    )
    repo_url = repo.url if repo else None
    rank = cells["rank"].value().lstrip("# ")
    stars = cells.get("stars", _Cell("td")).value().replace(",", "")
    score = re.match(r"[0-9]{1,8}(?:\.[0-9]{1,8})?", cells["score"].value())
    return catalog.item(
        extension_type="mcp",
        canonical_id=f"mcp:{qualified.lower()}",
        name=plain_text("".join(title), 180) or short_name,
        publisher=cells.get("organization", _Cell("td")).value() or namespace,
        source_url=urljoin(catalog.endpoint, f"/server/{quote(qualified, safe='')}"),
        repo_url=repo_url,
        metrics=ExtensionMetrics(
            rank=int(rank) if re.fullmatch(r"[1-9][0-9]{0,8}", rank) else None,
            stars=int(stars) if re.fullmatch(r"[0-9]{1,15}", stars) else None,
            composite_score=float(score[0]) if score else None,
        ),
        security=assess_security(repo_url),
    )


def mcp_toplist(catalog: Catalog) -> list[ExtensionItem]:
    parser = _ToplistRows()
    parser.feed(catalog.get())
    parser.close()
    for table in parser.tables:
        if not table or not all(cell.tag == "th" for cell in table[0]):
            continue
        headers = [cell.value().lower().partition(" ")[0] for cell in table[0]]
        if not {"rank", "server", "score"} <= set(headers):
            continue
        items = []
        for row in table[1:]:
            if len(row) == len(headers):
                cells = dict(zip(headers, row, strict=True))
                if item := _ranked_mcp_item(catalog, cells):
                    items.append(item)
        if items:
            catalog.has_more = parser.has_next_page
            return items
    raise CatalogError("Could not locate the MCP Toplist ranked server table")
