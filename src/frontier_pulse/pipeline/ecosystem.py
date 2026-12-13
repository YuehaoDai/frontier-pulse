"""Verify ecosystem observations and publish tools, surges and official updates."""

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Event
from urllib.parse import urlsplit

import httpx

from ..collectors.ecosystem import collect_sources
from ..collectors.ecosystem.discovery import DISCOVERY_LINK_SOURCES, _upstream_url, repository_slug
from ..collectors.ecosystem.github import prerelease, verify_repository
from ..collectors.ecosystem.http import CollectionError, blocked_hosts, public_client
from ..collectors.ecosystem.models import Observation, Signal, SourceResult
from ..collectors.ecosystem.sitemap import (
    _FIRST_SEEN,
    _UNENRICHED,
    _UPDATED_PAGE,
    SITEMAP_WINDOW,
    is_sitemap_article,
)
from ..collectors.extensions.models import ExtensionSourceResult
from ..config import Cadence, FrontierConfig
from ..config.models import UNCATEGORIZED, Category, Sitemap
from ..public_data import clean_text, public_url, stable_id, utc_time
from ..publication.schema import Evidence
from ..storage.ecosystem_store import EcosystemStore
from .ecosystem_intel import Community, HotRepository, gain_strength, review_repositories
from .editorial import is_editorial_noise
from .llm import LLM

DEFAULT_DISTANCE = 3
DEFAULT_RESCAN_DELAY = timedelta(hours=12)
_RESCAN_WINDOW = timedelta(days=7)
_RESCAN_LIMIT = 12
_RELEASE_WINDOW = timedelta(days=7)
_EMPTY_SUMMARY = re.compile(
    r"^(?:公开信源未提供简介|Hacker News 发现线索|已记录一手更新)|"
    r"^官方站点.*（Sitemap）|(?:^|\s)(?:预发布版本|发布版本)\s+\S+。?$|"
    r"默认分支的最新提交为\s+[0-9a-f]+。?$",
    re.I,
)
_ROUTINE_COMMIT = re.compile(
    r"^(?:merge (?:pull request|branch)|chore\b|update benchmark results$)",
    re.I,
)
_PATCH = re.compile(r"^(?:[\w-]+-)?v?(\d+\.\d+)\.[1-9]\d*(?:\+[\w.-]+)?$", re.I)
_TOPIC_SOURCES = {
    "claude_code_repo": "coding_agents",
    "codex_repo": "coding_agents",
    "opencode_repo": "coding_agents",
    "paseo_repo": "engineering_architecture",
    "frontier_harness_eval_repo": "benchmarks_evaluation",
    "vercel_skills_repo": "mcp_skills",
    "mcp_registry_repo": "mcp_skills",
    "smol_ai_news": "industry_updates",
}
_AI_NEWS = re.compile(r"\b(?:ai|llms?|large language models?|artificial intelligence)\b|人工智能")
_AI_TOPICS = frozenset(
    {
        "frontier_models",
        "coding_agents",
        "open_source_frameworks",
        "benchmarks_evaluation",
        "mcp_skills",
        "engineering_architecture",
        "safety_alignment",
        "industry_updates",
    }
)


def _text(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))


def simhash(text: str) -> int:
    normalized = _text(text)
    # Character trigrams support both spaced languages and Chinese titles.
    features = dict.fromkeys(normalized[i : i + 3] for i in range(max(1, len(normalized) - 2)))
    votes = [0] * 64
    for feature in features:
        bits = int.from_bytes(hashlib.blake2b(feature.encode(), digest_size=8).digest())
        for i in range(64):
            votes[i] += 1 if bits & (1 << i) else -1
    return sum(1 << i for i, vote in enumerate(votes) if vote >= 0)


def merge_evidence(evidence: Sequence[Evidence]) -> list[dict]:
    unique = {}
    for item in evidence:
        previous = unique.get(item.key)
        if previous is None or (
            item.kind == "primary",
            datetime.fromisoformat(item.observed_at),
        ) > (previous.kind == "primary", datetime.fromisoformat(previous.observed_at)):
            unique[item.key] = item
    return [
        row.model_dump(mode="json")
        for row in sorted(
            unique.values(),
            key=lambda ev: (
                ev.kind != "primary",
                ev.source_id,
                ev.source_url,
                ev.external_id or "",
            ),
        )
    ]


def _identity(signal: Signal) -> str:
    if repo := signal.repository or repository_slug(signal.url):
        return f"https://github.com/{repo.casefold()}"
    return public_url(signal.tool_url or signal.url) or signal.url


def _priority(signal: Signal) -> tuple:
    return (
        signal.evidence.kind != "primary",
        signal.category_id is None,
        not signal.summary,
        signal.evidence.source_id,
        signal.url,
        signal.title,
    )


def _groups(signals: list[Signal], distance: int) -> list[list[Signal]]:
    groups: list[list[Signal]] = []
    by_identity: dict[str, int] = {}
    by_url: dict[str, int] = {}
    hashes: list[int] = []
    hints: list[bool] = []
    for signal in sorted(signals, key=_priority):
        identity = _identity(signal)
        url = public_url(signal.url) or signal.url
        definite = bool(signal.tool_url or signal.repository or repository_slug(signal.url))
        signature = simhash(signal.title)
        group = by_identity.get(identity, by_url.get(url))
        if group is None:
            if len(_text(signal.title)) >= 12:
                group = next(
                    (
                        i
                        for i, hashed in enumerate(hashes)
                        if not (definite and hints[i])
                        and groups[i][0].evidence.source_id != signal.evidence.source_id
                        and (signature ^ hashed).bit_count() <= distance
                    ),
                    None,
                )
            if group is None:
                group = len(groups)
                groups.append([])
                hashes.append(signature)
                hints.append(definite)
        by_identity[identity] = group
        groups[group].append(signal)
        by_url[url] = group
        hints[group] |= definite
    return groups


def _category(config: FrontierConfig, rows: list[Signal]) -> str:
    categories = config.taxonomy.ecosystem_categories
    valid_ids = {category.id for category in categories}
    override = next((row.category_id for row in rows if row.category_id in valid_ids), None)
    if override:
        return override
    classified = keyword_category(
        categories,
        [
            field
            for row in rows
            for field in (
                row.name,
                row.title,
                row.summary,
                *(row.topics or []),
            )
        ],
    )
    if classified != UNCATEGORIZED or config.domain != "ai":
        return classified
    for row in rows:
        source = row.evidence.source_id
        topic = _TOPIC_SOURCES.get(source)
        if source == "hacker_news_algolia" and _AI_NEWS.search(_text(row.title)):
            topic = "industry_updates"
        if topic in valid_ids:
            return topic
    return UNCATEGORIZED


def keyword_category(categories: Sequence[Category], texts: Sequence[str]) -> str:
    fields = tuple(dict.fromkeys(_text(clean_text(field)) for field in texts))
    scored = []
    for category in categories:
        terms = dict.fromkeys(_text(keyword) for keyword in category.keywords)
        score = sum(
            any(
                f" {term} " in f" {field} " if term.isascii() else term in field for field in fields
            )
            for term in terms
            if term
        )
        if score:
            scored.append((-score, category.id))
    return min(scored)[1] if scored else UNCATEGORIZED


def _event_category(config: FrontierConfig, row: Signal, tool_category: str) -> str:
    categories = config.taxonomy.ecosystem_categories
    if config.domain == "ai":
        topics = [cat for cat in categories if cat.id in _AI_TOPICS]
        ids = {cat.id for cat in topics}
        source_topic = _TOPIC_SOURCES.get(row.evidence.source_id)
        for match in (
            keyword_category(topics, [row.title]),
            source_topic,
            keyword_category(topics, [row.summary]),
            "industry_updates",
        ):
            if match in ids:
                return match
    classified = keyword_category(categories, [row.title, row.summary])
    return classified if classified != UNCATEGORIZED else tool_category


def _substantive(signal: Signal) -> bool:
    return bool(
        clean_text(signal.title)
        and clean_text(signal.summary)
        and not _EMPTY_SUMMARY.search(signal.summary)
        and not _ROUTINE_COMMIT.search(signal.title)
        and not is_editorial_noise(signal.title, signal.summary)
    )


def _verified_discovery(row: Signal) -> bool:
    return (
        row.evidence.source_id in DISCOVERY_LINK_SOURCES
        and row.evidence.kind == "primary"
        and row.event_kind == "capability"
    )


def _event_time(row: Signal) -> datetime:
    return datetime.fromisoformat(row.evidence.published_at or row.evidence.observed_at)


def _repository(row: Signal) -> str | None:
    return row.repository.casefold() if row.repository else repository_slug(row.url)


def _community(rows: Sequence[Signal], extensions: tuple[Evidence, ...] = ()) -> Community:
    hn = max(
        (
            row
            for row in rows
            if row.evidence.source_id == "hacker_news_algolia"
            and ((row.counter or 0) >= 30 or (row.comments or 0) >= 15)
        ),
        key=lambda row: (row.counter or 0, row.comments or 0, row.url, row.evidence.source_url),
        default=None,
    )
    news = max(
        (row for row in rows if row.evidence.source_id in {"ainews", "smol_ai_news"}),
        key=lambda row: (_event_time(row), row.evidence.source_url),
        default=None,
    )
    return Community(hn, news, extensions)


def _extensions_by_repo(
    results: Sequence[ExtensionSourceResult],
    at: datetime,
) -> dict[str, tuple[Evidence, ...]]:
    sources: dict[str, dict[str, Evidence]] = {}
    for result in results:
        if result.status != "ok" or not at - timedelta(days=8) <= result.observed_at <= at:
            continue
        for item in result.items:
            url = public_url(item.source_url)
            slug = repository_slug(item.repo_url) if item.repo_url else None
            if not url or not slug:
                continue
            sources.setdefault(slug, {}).setdefault(
                result.source_id,
                Evidence(
                    source_id=result.source_id,
                    source_url=url,
                    observed_at=utc_time(item.observed_at),
                    external_id=None,
                    published_at=None,
                    kind="discovery",
                ),
            )
    return {slug: tuple(proofs.values()) for slug, proofs in sources.items()}


def _sitemap_baselines(
    results: Sequence[SourceResult],
    at: datetime,
) -> tuple[dict[str, dict[str, datetime]], dict[str, datetime]]:
    known_urls: dict[str, dict[str, datetime]] = {}
    earliest_baseline: dict[str, datetime] = {}
    for result in sorted(results, key=lambda row: row.observed_at):
        if result.observed_at > at or result.status != "ok" or result.sitemap is None:
            continue
        earliest_baseline.setdefault(result.source_id, result.observed_at)
        known = known_urls.setdefault(result.source_id, {})
        for url in result.sitemap:
            if url not in known and (key := public_url(url)):
                known.setdefault(key, result.observed_at)
    return known_urls, earliest_baseline


def _new_sitemap_signals(
    sources: dict[str, Sitemap],
    results: Iterable[SourceResult],
    known_urls: dict[str, dict[str, datetime]],
    earliest_baseline: dict[str, datetime],
    at: datetime,
) -> Iterator[tuple[str, Signal, bool]]:
    start = at - SITEMAP_WINDOW
    for result in results:
        source = sources.get(result.source_id)
        if source is None or not start <= result.observed_at <= at:
            continue
        known = known_urls.get(result.source_id, {})
        baseline = earliest_baseline.get(result.source_id)
        for row in result.signals:
            if (
                row.evidence.kind != "primary"
                or not row.event_kind
                or row.summary == _UPDATED_PAGE
                or not (url := public_url(row.url))
                or not is_sitemap_article(source, url)
            ):
                continue
            # A successful retry keeps the observation from the original collection.
            observed = datetime.fromisoformat(row.evidence.observed_at)
            first_seen = known.get(url)
            if start <= observed <= result.observed_at and (
                first_seen is None or first_seen >= observed
            ):
                # Enrichment can replace the first-seen summary, even on a partial first crawl.
                cold_start = row.summary == _FIRST_SEEN or (
                    (first_seen == baseline or observed <= baseline)
                    if baseline is not None
                    else result.status == "degraded"
                )
                yield url, row, cold_start


def _official_signals(
    config,
    results,
    store,
    at,
    *,
    sitemap_history: Sequence[SourceResult] | None = None,
) -> list[Signal]:
    sources = {source.id: source for source in config.watchlist.sitemaps}
    start = at - SITEMAP_WINDOW
    if sitemap_history is not None:
        history = tuple(
            row
            for row in sitemap_history
            if row.source_id in sources and start <= row.observed_at <= at
        )
    elif store:
        history = store.recent_signals(
            config.domain, sorted(sources), start, at, include_sitemaps=True
        )
    else:
        history = ()
    attempts = (*results, *history)
    known_urls, earliest_baseline = _sitemap_baselines(attempts, at)
    articles = {}
    for url, row, cold_start in _new_sitemap_signals(
        sources, attempts, known_urls, earliest_baseline, at
    ):
        if cold_start and row.evidence.published_at is None:
            continue
        if not _substantive(row) or not start <= _event_time(row) <= at:
            continue
        previous = articles.get(url)
        if previous is not None and datetime.fromisoformat(
            row.evidence.observed_at
        ) <= datetime.fromisoformat(previous.evidence.observed_at):
            continue
        source = sources[row.evidence.source_id]
        publisher = f"https://{urlsplit(str(source.url)).netloc}/"
        articles[url] = row.model_copy(update={"tool_url": publisher, "name": source.name})
    return list(articles.values())


def _release_bundle(rows: list[Signal]) -> tuple[Signal, list[str], str | None, list[Evidence]]:
    newest, *older = sorted(
        rows, key=lambda row: (_event_time(row), row.version or "", row.url), reverse=True
    )
    branch = _PATCH.fullmatch(newest.version or "")
    folded = {
        row.version: row
        for row in older
        if row.version != newest.version
        and branch
        and (patch := _PATCH.fullmatch(row.version or ""))
        and patch[1] == branch[1]
        and _event_time(newest) - _event_time(row) <= _RELEASE_WINDOW
    }
    sources = {}
    for row in (newest, *folded.values()):
        for line in row.highlights or ():
            if text := clean_text(line):
                sources.setdefault(text, row.evidence)
    notes = list(sources)[:3]
    metrics = f"合并同周 {len(folded)} 个小补丁" if folded else None
    return newest, notes, metrics, [sources[line] for line in notes]


def _primary_event(
    config,
    row,
    group,
    tool_id,
    category,
    signal_kind,
    extra_evidence=(),
    **details,
) -> dict:
    related = [
        other.evidence
        for other in group
        if public_url(other.url) == public_url(row.url) and other.evidence.kind == "discovery"
    ]
    return {
        "id": stable_id("event", tool_id, signal_kind, row.version or public_url(row.url)),
        "tool_id": tool_id,
        "kind": row.event_kind,
        "version": row.version,
        "title": clean_text(row.title, 240),
        "summary": clean_text(row.summary),
        "category_id": _event_category(config, row, category),
        "evidence": merge_evidence([row.evidence, *extra_evidence, *related]),
        "signal_kind": signal_kind,
        **details,
    }


def build_ecosystem(
    config: FrontierConfig,
    results: Sequence[SourceResult],
    *,
    simhash_distance: int = DEFAULT_DISTANCE,
    as_of: datetime | None = None,
    store: EcosystemStore | None = None,
    llm: LLM | None = None,
    extensions: Sequence[ExtensionSourceResult] = (),
    sitemap_history: Sequence[SourceResult] | None = None,
    event_ids_only: bool = False,
) -> dict:
    if not 0 <= simhash_distance <= 64:
        raise ValueError("SimHash distance must be between 0 and 64")
    at = as_of or max((row.observed_at for row in results), default=None)
    if at is None:
        return {"event_ids": set()} if event_ids_only else {"tools": [], "events": []}
    publishers = {row.id for row in config.watchlist.sitemaps}
    watchlist = {row.id: row.repo.casefold() for row in config.watchlist.repositories}
    extension_proof = () if event_ids_only else _extensions_by_repo(extensions, at)
    official_signals = _official_signals(
        config, results, store, at, sitemap_history=sitemap_history
    )
    official_urls = {public_url(row.url) for row in official_signals}
    excluded = blocked_hosts(config)
    signals = [
        signal
        for row in results
        if row.observed_at <= at
        for signal in row.signals
        if row.source_id not in publishers
        and not (
            _verified_discovery(signal)
            and ((url := _upstream_url(signal.url, excluded)) is None or url in official_urls)
        )
    ]
    signals.extend(official_signals)
    groups = _groups(signals, simhash_distance)
    hot_by_group = {}
    for i, group in enumerate(groups):
        hot = next(
            (
                row
                for row in group
                if row.readme
                and row.repository
                and row.stars is not None
                and row.evidence.kind == "primary"
                and not is_editorial_noise(row.title, row.summary)
            ),
            None,
        )
        if hot:
            same_repo = [row for row in group if _repository(row) == hot.repository]
            ext_evidence = () if event_ids_only else extension_proof.get(hot.repository, ())
            community = _community(same_repo, ext_evidence)
            if gain_strength(hot) >= 1 or community.evidence:
                cat = UNCATEGORIZED if event_ids_only else _category(config, [hot])
                hot_by_group[i] = HotRepository(hot, community, cat)

    assessments = review_repositories(
        list(hot_by_group.values()),
        config.taxonomy.ecosystem_categories,
        None if event_ids_only else llm,
        None if event_ids_only else store,
    )
    if event_ids_only:
        event_ids: set[str] = set()
        for i, group in enumerate(groups):
            official = [row for row in group if row.evidence.source_id in publishers]
            verified = {}
            for row in group:
                if _verified_discovery(row) and _substantive(row):
                    verified.setdefault(public_url(row.url), row)
            repo = hot_by_group.get(i)
            report = assessments.get(repo.signal.repository) if repo else None
            release_rows = [
                row
                for row in group
                if row.event_kind
                and row.evidence.kind == "primary"
                and row.evidence.source_id in watchlist
                and watchlist[row.evidence.source_id] == _repository(row)
                and not prerelease(row.version or "")
                and _substantive(row)
            ]
            bundle = _release_bundle(release_rows) if release_rows else None
            if report and not report["keep"]:
                repo, report = None, None
            canonical = (
                repo.signal if repo else bundle[0] if bundle else next(iter(official), None)
            ) or next(iter(verified.values()), None)
            if canonical is None:
                continue
            tool_id = stable_id("tool", config.domain, _identity(canonical))
            if bundle:
                newest = bundle[0]
                event_ids.add(
                    stable_id(
                        "event",
                        tool_id,
                        "release_highlight",
                        newest.version or public_url(newest.url),
                    )
                )
            if repo and report:
                event_ids.add(stable_id("event", tool_id, "trending_surge"))
            for row in official:
                event_ids.add(
                    stable_id(
                        "event", tool_id, "official_update", row.version or public_url(row.url)
                    )
                )
            for row in verified.values():
                event_ids.add(
                    stable_id(
                        "event", tool_id, "community_buzz", row.version or public_url(row.url)
                    )
                )
        return {"event_ids": event_ids}

    tools, events = [], []
    for i, group in enumerate(groups):
        official = [row for row in group if row.evidence.source_id in publishers]
        verified = {}
        for row in group:
            if _verified_discovery(row) and _substantive(row):
                verified.setdefault(public_url(row.url), row)
        repo = hot_by_group.get(i)
        report = assessments.get(repo.signal.repository) if repo else None
        release_rows = [
            row
            for row in group
            if row.event_kind
            and row.evidence.kind == "primary"
            and row.evidence.source_id in watchlist
            and watchlist[row.evidence.source_id] == _repository(row)
            and not prerelease(row.version or "")
            and _substantive(row)
        ]
        bundle = _release_bundle(release_rows) if release_rows else None
        if report and not report["keep"]:
            repo, report = None, None
        canonical = (
            repo.signal if repo else bundle[0] if bundle else next(iter(official), None)
        ) or next(iter(verified.values()), None)
        if canonical is None:
            continue
        identity = _identity(canonical)
        tool_id = stable_id("tool", config.domain, identity)
        category = report["category_id"] if report else _category(config, [canonical])
        proof = [canonical.evidence]
        if repo:
            proof.extend(repo.community.evidence)
            proof.extend(
                row.evidence
                for row in group
                if _repository(row) == canonical.repository
                and row.evidence.source_id == "github_trending"
            )
        if official or verified:
            urls = {public_url(row.url) for row in official} | verified.keys()
            proof.extend(row.evidence for row in group if public_url(row.url) in urls)
        tool = {
            "id": tool_id,
            "name": clean_text(canonical.name) or clean_text(canonical.title),
            "category_id": category,
            "summary": report["summary_zh"] if report else clean_text(canonical.summary),
            "upstream_url": identity,
            "relations": [],
            "evidence": merge_evidence(proof),
        }
        if bundle:
            newest, notes, metrics, folded_proof = bundle
            tool.update(repository=_repository(newest), verification_status="official_release")
            events.append(
                _primary_event(
                    config,
                    newest,
                    group,
                    tool_id,
                    category,
                    "release_highlight",
                    folded_proof,
                    highlights=notes or None,
                    metrics_summary=metrics,
                )
            )
        if repo and report:
            tool.update(
                {
                    field: getattr(canonical, field)
                    for field in (
                        "repository",
                        "stars",
                        "stars_delta",
                        "delta_window",
                        "forks",
                        "language",
                        "license",
                        "topics",
                        "pushed_at",
                    )
                }
            )
            tool.update(
                verification_status="verified_hot",
                verdict=report["verdict"],
                why_trending=report["why_trending"],
                highlights=report["highlights"],
                momentum_score=repo.score(report["value_score"]),
            )
            events.append(
                {
                    "id": stable_id("event", tool_id, "trending_surge"),
                    "tool_id": tool_id,
                    "kind": "capability",
                    "version": None,
                    "title": f"{tool['name']} 的 GitHub 热点异动",
                    "summary": report["summary_zh"],
                    "category_id": category,
                    "evidence": tool["evidence"],
                    "signal_kind": "trending_surge",
                    "highlights": report["highlights"],
                    "metrics_summary": repo.metrics_summary,
                }
            )
        events.extend(
            _primary_event(config, row, group, tool_id, category, "official_update")
            for row in official
        )
        events.extend(
            _primary_event(config, row, group, tool_id, category, "community_buzz")
            for row in verified.values()
        )
        tools.append(tool)
    return {
        "tools": sorted(tools, key=lambda row: row["id"]),
        "events": sorted(events, key=lambda row: row["id"]),
    }


def _verify_hot_repositories(
    config,
    base: tuple[SourceResult, ...],
    store,
    at,
    rescan_after,
    client,
) -> tuple[tuple[SourceResult, ...], list[Observation]]:
    source = next((row for row in base if row.source_id == "github_trending"), None)
    if source is None or source.status == "failed":
        return base, []
    known = {
        row.identity: row
        for row in store.observations(config.domain)
        if row.source_id == source.source_id and row.last_seen_at <= at
    }
    by_repo: dict[str, list[Signal]] = {}
    for result in base:
        for row in result.signals:
            if slug := _repository(row):
                by_repo.setdefault(slug, []).append(row)
    pending, observations = [], {}
    for slug, rows in by_repo.items():
        trending = [row for row in rows if row.evidence.source_id == source.source_id]
        if not trending:
            continue
        leader = max(trending, key=lambda row: (gain_strength(row), row.stars or 0))
        sample = next((row for row in trending if row.delta_window == "day"), leader)
        previous = known.get(slug)
        first_seen = previous.first_seen_at if previous else at
        sample_stars = sample.stars
        baseline = sample
        earlier_stars = None
        if previous:
            age = at - datetime.fromisoformat(previous.signal.evidence.observed_at)
            if sample_stars is None or age < rescan_after:
                baseline = previous.signal
            elif age <= _RESCAN_WINDOW:
                earlier_stars = previous.signal.counter
        if sample_stars is not None or previous:
            observations[slug] = Observation(
                source_id=source.source_id,
                identity=slug,
                signal=baseline,
                first_seen_at=first_seen,
                last_seen_at=at,
            )
        if (
            gain_strength(leader) < 1
            and earlier_stars is not None
            and sample_stars is not None
            and sample_stars - earlier_stars >= 80
        ):
            leader = leader.model_copy(
                update={"delta_window": "snapshot", "stars_delta": sample_stars - earlier_stars},
            )
        community = _community(rows)
        if gain_strength(leader) >= 1 or community.evidence:
            rank = gain_strength(leader) + (1.5 if community.evidence else 0)
            pending.append((-rank, -(leader.stars or 0), slug, leader, earlier_stars, community))

    limited = Event()

    def check(candidate) -> Signal | None:
        if limited.is_set():
            return None
        _, _, _, row, earlier_stars, community = candidate
        try:
            checked = verify_repository(row, at, client, require_ai=config.domain == "ai")
        except CollectionError as error:
            if error.code == "rate_limited":
                limited.set()
            return None
        except (httpx.HTTPError, ValueError, TypeError, RecursionError):
            return None
        if checked is None:
            return None
        if checked.delta_window == "snapshot":
            checked = checked.model_copy(update={"stars_delta": checked.stars - earlier_stars})
        return checked if gain_strength(checked) >= 1 or community.evidence else None

    shortlisted = sorted(pending)[:_RESCAN_LIMIT]
    with ThreadPoolExecutor(max_workers=4) as pool:
        checked = [row for row in pool.map(check, shortlisted) if row is not None]
    for row in checked:
        if row.repository in observations:
            observation = observations[row.repository]
            observations[row.repository] = observation.model_copy(
                update={
                    "status": "confirmed",
                    "last_checked_at": at,
                }
            )
    fields = {"signals": (*source.signals, *checked)}
    if limited.is_set():
        fields.update(status="degraded", issue_code="rate_limited")
    refreshed = source.model_copy(update=fields)
    return tuple(refreshed if row is source else row for row in base), list(observations.values())


def _sitemap_retries(
    sources: dict[str, Sitemap],
    history: Sequence[SourceResult],
    known_urls: dict[str, dict[str, datetime]],
    earliest_baseline: dict[str, datetime],
    at: datetime,
) -> dict[str, list[Signal]]:
    pending: dict[tuple[str, str], Signal] = {}
    enriched: set[tuple[str, str]] = set()
    for url, row, _ in _new_sitemap_signals(
        sources, reversed(history), known_urls, earliest_baseline, at
    ):
        key = row.evidence.source_id, url
        if row.summary in _UNENRICHED:
            pending.setdefault(key, row)
        else:
            enriched.add(key)
    retries: dict[str, list[Signal]] = {}
    for key, row in pending.items():
        if key not in enriched:
            retries.setdefault(row.evidence.source_id, []).append(row)
    return retries


def collect_ecosystem(
    config: FrontierConfig,
    store: EcosystemStore,
    at: datetime,
    *,
    transport: httpx.BaseTransport | None = None,
    cadence: Cadence = Cadence.DAILY,
    rescan_after: timedelta = DEFAULT_RESCAN_DELAY,
) -> tuple[SourceResult, ...]:
    if rescan_after <= timedelta(0):
        raise ValueError("rescan delay must be positive")
    sitemaps = {source.id: source for source in config.watchlist.sitemaps}
    history = store.recent_signals(
        config.domain,
        sorted(sitemaps),
        at - SITEMAP_WINDOW,
        at,
        include_sitemaps=True,
    )
    known_urls, earliest_baseline = _sitemap_baselines(history, at)
    # A quiet window still has a baseline, including URLs absent from the latest sitemap.
    baselines = {source_id: set(urls) for source_id, urls in known_urls.items()}
    retries = _sitemap_retries(sitemaps, history, known_urls, earliest_baseline, at)
    excluded = blocked_hosts(config)
    with public_client(excluded, transport) as client:
        base = collect_sources(
            config,
            at,
            client,
            baselines,
            excluded,
            cadence,
            transport=transport,
            sitemap_retries=retries,
        )
        results, observations = _verify_hot_repositories(
            config,
            base,
            store,
            at,
            rescan_after,
            client,
        )
    store.save(config.domain, at, results, observations)
    return results
