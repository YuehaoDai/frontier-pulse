"""Cross-source entity resolution and delayed verification for the ecosystem radar."""

import hashlib
import re
import unicodedata
from collections.abc import Sequence
from datetime import datetime, timedelta

import httpx

from ..collectors.ecosystem import collect_sources
from ..collectors.ecosystem.discovery import repository_slug
from ..collectors.ecosystem.github import verify_repository
from ..collectors.ecosystem.http import CollectionError, blocked_hosts, fetch, public_client
from ..collectors.ecosystem.models import Observation, Signal, SourceResult
from ..collectors.extensions.common import count
from ..config import Cadence, FrontierConfig
from ..config.models import UNCATEGORIZED, Category
from ..public_data import clean_text, public_url, stable_id
from ..publication.schema import Evidence
from ..storage.ecosystem_store import EcosystemStore
from .editorial import is_editorial_noise

DEFAULT_DISTANCE = 3
DEFAULT_RESCAN_DELAY = timedelta(hours=12)
_RESCAN_WINDOW = timedelta(days=7)
_RESCAN_LIMIT = 12
_TOPIC_SOURCES = {
    "claude_code_repo": "coding_agents", "codex_repo": "coding_agents",
    "opencode_repo": "coding_agents", "paseo_repo": "engineering_architecture",
    "frontier_harness_eval_repo": "benchmarks_evaluation",
    "vercel_skills_repo": "mcp_skills", "mcp_registry_repo": "mcp_skills",
    "smol_ai_news": "industry_updates",
}
_AI_NEWS = re.compile(r"\b(?:ai|llms?|large language models?|artificial intelligence)\b|人工智能")
_AI_TOPICS = frozenset({
    "frontier_models", "coding_agents", "open_source_frameworks", "benchmarks_evaluation",
    "mcp_skills", "engineering_architecture", "safety_alignment", "industry_updates",
})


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


def _event_identity(row: Signal) -> tuple[str, str, str]:
    url = public_url(row.url) or row.url
    return row.event_kind, row.version or row.revision or "", url if row.version is None else ""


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


def build_ecosystem(
    config: FrontierConfig,
    results: Sequence[SourceResult],
    *,
    simhash_distance: int = DEFAULT_DISTANCE,
) -> dict:
    if not 0 <= simhash_distance <= 64:
        raise ValueError("SimHash distance must be between 0 and 64")
    signals = [
        signal for row in results for signal in row.signals
        if not is_editorial_noise(signal.title, signal.summary)
    ]
    tools, events = [], []
    for group in _groups(signals, simhash_distance):
        canonical = min(
            group,
            key=lambda row: (row.tool_url is None, *_priority(row)),
        )
        identity = _identity(canonical)
        tool_id = stable_id("tool", config.domain, identity)
        tool_category = _category(config, group)
        tools.append(
            {
                "id": tool_id,
                "name": clean_text(canonical.name) or "未命名工具",
                "category_id": tool_category,
                "summary": clean_text(canonical.summary) or "公开信源未提供简介。",
                "upstream_url": identity,
                "relations": [],
                "evidence": merge_evidence([row.evidence for row in group]),
            }
        )
        grouped = {}
        for row in group:
            if row.event_kind and row.evidence.kind == "primary":
                grouped.setdefault(_event_identity(row), []).append(row)
        for event_key, rows in grouped.items():
            primary = min(rows, key=_priority)
            supporting = [
                row.evidence
                for row in group
                if row.event_kind is None
                and (
                    public_url(row.url) == public_url(primary.url)
                    or (
                        primary.repository
                        and primary.version is None
                        and repository_slug(row.url) == primary.repository
                    )
                )
            ]
            events.append(
                {
                    "id": stable_id("event", tool_id, event_key),
                    "tool_id": tool_id,
                    "kind": primary.event_kind,
                    "version": primary.version,
                    "title": clean_text(primary.title) or "一手更新",
                    "summary": clean_text(primary.summary) or "已记录一手更新。",
                    "category_id": _event_category(config, primary, tool_category),
                    "evidence": merge_evidence([*(row.evidence for row in rows), *supporting]),
                }
            )
    return {
        "tools": sorted(tools, key=lambda row: row["id"]),
        "events": sorted(events, key=lambda row: row["id"]),
    }


def _refresh(observation: Observation, at, client, config, primary) -> Signal | None:
    signal = observation.signal
    initial = signal.counter
    if signal.evidence.source_id == "hacker_news_algolia":
        source = next(s for s in config.sources.sources if s.id == "hacker_news_algolia")
        url = str(source.url).rstrip("/").rsplit("/", 1)[0]
        data = fetch(client, f"{url}/items/{signal.evidence.external_id}").json()
        points = count(data.get("points")) if isinstance(data, dict) else None
        if points is None or initial is None or points <= initial:
            return None
        if public_url(signal.url) in primary:
            # The sitemap/release record already carries the publication evidence.
            return signal.model_copy(update={"counter": points, "rescan": False})
        if signal.repository:
            checked = verify_repository(signal, at, client)
            summary = f"Hacker News 讨论得分由 {initial} 升至 {points}，已核实公开仓库。"
            return checked.model_copy(
                update={
                    "summary": summary,
                    "title": f"{signal.repository} 的讨论热度上升",
                }
            )
        return None
    if not signal.repository:
        return None
    verified = verify_repository(signal, at, client)
    current = verified.counter
    if initial is None or current is None or current <= initial:
        return None
    evidence_summary = f"GitHub 公开仓库星标由 {initial} 增至 {current}。"
    return verified.model_copy(update={"summary": f"{evidence_summary} {verified.summary}".strip()})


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
    baselines = {}
    for sitemap in config.watchlist.sitemaps:
        previous = store.source_history(config.domain, sitemap.id, at, successful=True)
        if previous is not None and previous.sitemap is not None:
            baselines[sitemap.id] = previous.sitemap
    known = {
        (row.source_id, row.identity): row
        for row in store.observations(config.domain)
        if row.first_seen_at <= at
    }
    updated = {}
    excluded = blocked_hosts(config)
    with public_client(excluded, transport) as client:
        base = collect_sources(
            config, at, client, baselines, excluded, cadence, transport=transport,
        )
        by_source = {row.source_id: row for row in base}
        primary = {}
        for result in base:
            for signal in result.signals:
                if signal.evidence.kind == "primary":
                    primary[public_url(signal.url)] = signal
                if not signal.rescan:
                    continue
                key = (result.source_id, signal.evidence.external_id or _identity(signal))
                if key in known:
                    previous = known[key]
                    fields = {"last_seen_at": at}
                    if previous.signal.counter is None and signal.counter is not None:
                        fields.update(signal=signal, last_checked_at=at)
                    updated[key] = previous.model_copy(update=fields)
                else:
                    updated[key] = Observation(
                        source_id=result.source_id,
                        identity=key[1],
                        signal=signal,
                        first_seen_at=at,
                        last_seen_at=at,
                    )
        ordered = sorted(
            (
                row
                for row in (known | updated).values()
                if row.source_id in by_source
                and by_source[row.source_id].status != "failed"
                and at - row.first_seen_at <= _RESCAN_WINDOW
            ),
            key=lambda row: (row.last_checked_at or row.first_seen_at, row.source_id, row.identity),
        )
        budget = _RESCAN_LIMIT
        for row in ordered:
            result = by_source[row.source_id]
            if budget and row.is_due(at, rescan_after):
                budget -= 1
                try:
                    verified = _refresh(row, at, client, config, primary)
                except (httpx.HTTPError, CollectionError, TypeError, ValueError, AttributeError):
                    verified = None
                row = row.model_copy(
                    update={
                        "last_checked_at": at,
                        "status": "confirmed" if verified else "pending",
                        "verification": verified,
                    }
                )
                updated[(row.source_id, row.identity)] = row
            if row.verification and (
                row.verification.evidence.kind == "primary"
                or public_url(row.verification.url) in primary
            ):
                by_source[row.source_id] = result.model_copy(
                    update={
                        "signals": (*result.signals, row.signal, row.verification),
                    }
                )
    results = tuple(by_source.values())
    store.save(config.domain, at, results, list(updated.values()))
    return results
