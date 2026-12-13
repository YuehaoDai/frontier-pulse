"""Assemble dashboard modules and publish a validated immutable batch."""

import os
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from html import escape
from pathlib import Path

from ..collectors.ecosystem import source_entries
from ..collectors.ecosystem.models import SourceResult
from ..collectors.ecosystem.sitemap import SITEMAP_WINDOW
from ..collectors.extensions.models import ExtensionSourceResult
from ..config import Cadence, FrontierConfig, ModuleName
from ..config.models import Repository, Sitemap, Source
from ..decision import DecisionService, DecisionStats, configured_jev
from ..decision.rubrics import DIGEST_RUBRIC
from ..public_data import (
    clean_text,
    compact_json_bytes,
    json_bytes,
    public_url,
    redact_description_fields,
    stable_id,
    utc_time,
)
from ..publication.schema import MODULES, DigestFile, Issue, IssueCode, Manifest
from ..publication.validate import (
    SnapshotCache,
    alias_path,
    archive_path,
    check_archive,
    check_daily_archive,
    check_markdown,
    day_key,
    model,
    read_file,
    read_json,
    require,
    snapshot_path,
    target,
    validation_pass,
)
from ..storage.decision_cache import DecisionCache
from ..storage.ecosystem_store import EcosystemStore
from ..storage.extensions_store import ExtensionStore
from ..storage.sqlite_store import SQLiteStore
from ..storage.state_archive import validate_state
from .archives import MODE_PRIORITY, _backfill_missing_archives, archive_paths, daily_manifest
from .benchmark_analytics import same_run_coverage
from .dashboard_benchmarks import build_benchmarks
from .dashboard_extensions import build_extensions
from .dashboard_pipeline import STAGE2_COMPLETED, build_pipeline
from .digest import (
    SCORING_VERSION,
    Candidate,
    ScoredDigest,
    evaluate_candidates,
    rank_candidates,
    score_candidates,
    weights_for,
)
from .digest_candidates import build_candidates, fallback_snapshot_candidates
from .ecosystem import DEFAULT_DISTANCE, build_ecosystem
from .evolution import DigestHistory, load_history, low_value_ecosystem, related_content
from .llm import configured_llm

_MESSAGES = {
    "upstream_unavailable": "上游信源暂时不可用。",
    "rate_limited": "上游信源已限流。",
    "parse_error": "上游响应未通过采集格式校验。",
    "incomplete": "部分信源或数据口径暂未完整覆盖。",
    "no_snapshot": "暂无可用快照。",
    "other": "信源本轮未能完成更新。",
}
_STATE_PATH = "state/frontier-pulse.sqlite3"


def _issue(code: IssueCode) -> dict:
    return Issue(code=code, message=_MESSAGES[code]).model_dump()


@dataclass(frozen=True)
class _Stores:
    benchmarks: SQLiteStore
    extensions: ExtensionStore
    ecosystem: EcosystemStore

    def times(self, domain: str) -> dict[str, datetime | None]:
        return {name: getattr(self, name).latest_time(domain) for name in MODULES[:-1]}


@dataclass
class _Selected:
    ids: list[str]
    results: list
    current: list
    health: list[dict]
    incomplete: bool


@dataclass(frozen=True)
class _SameDayDigest:
    payload: dict
    clipped: bool


def _descriptor(source: Source | Sitemap | Repository) -> tuple[str, str, Cadence]:
    if isinstance(source, Repository):
        return source.repo, f"https://github.com/{source.repo}", Cadence.DAILY
    cadence = source.cadence if isinstance(source, Source) else Cadence.DAILY
    return source.name, str(source.url), cadence


def _next_due(at: datetime, cadence: Cadence) -> datetime:
    due = at.astimezone(UTC).replace(
        hour=0,
        minute=15 if cadence == Cadence.DAILY else 30,
        second=0,
        microsecond=0,
    )
    if cadence == Cadence.WEEKLY:
        due -= timedelta(days=due.weekday())
        return due if due > at else due + timedelta(days=7)
    return due if due > at else due + timedelta(days=1)


def _status(attempt) -> tuple[str, IssueCode | None]:
    if attempt is None:
        return "not_run", None
    if isinstance(attempt, SourceResult):
        return attempt.status, attempt.issue_code
    if attempt.status == "failed":
        if attempt.http_status == 429:
            return "failed", "rate_limited"
        if attempt.http_status is None or attempt.http_status >= 400:
            return "failed", "upstream_unavailable"
        return "failed", "parse_error"
    if isinstance(attempt, ExtensionSourceResult) and attempt.warnings:
        return ("degraded" if attempt.items else "failed"), "incomplete"
    return "ok", None


def _select(sources, store, domain: str, at, stream_at, timezone) -> _Selected:
    selected = _Selected([], [], [], [], False)
    day = day_key(utc_time(at), timezone)
    ordered_sources = sorted(sources, key=lambda row: row.id)
    batch_attempts, batch_successes = (
        store.source_histories(
            domain, [row.id for row in ordered_sources], at, include_fallback_success=True
        )
        if hasattr(store, "source_histories")
        else (None, None)
    )
    for source in ordered_sources:
        name, raw_url, cadence = _descriptor(source)
        url = public_url(raw_url)
        require(url is not None, "configured source does not have a public HTTPS URL")
        attempt = (
            batch_attempts.get(source.id)
            if batch_attempts is not None
            else store.source_history(domain, source.id, at)
        )
        status, code = _status(attempt)
        if status == "ok":
            success = attempt
        elif attempt is None:
            success = None
        elif batch_successes is not None:
            success = batch_successes.get(source.id)
        else:
            success = store.source_history(domain, source.id, at, successful=True)
        selected.ids.append(source.id)
        selected.health.append(
            {
                "source_id": source.id,
                "label": clean_text(name) or source.id,
                "source_url": url,
                "cadence": cadence.value,
                "status": status,
                "attempted_at": utc_time(attempt.observed_at) if attempt else None,
                "last_success_at": utc_time(success.observed_at) if success else None,
                "next_due_at": utc_time(_next_due(at, cadence)),
                "issue": _issue(code) if code else None,
            }
        )
        current = (
            attempt is not None
            and attempt.observed_at == stream_at
            and day_key(utc_time(attempt.observed_at), timezone) == day
        )
        if current and status in {"ok", "degraded"}:
            selected.results.append(attempt)
            selected.current.append(attempt)
        elif cadence == Cadence.WEEKLY and not current and attempt is not None:
            effective = attempt if status in {"ok", "degraded"} else success
            if effective and at - effective.observed_at <= timedelta(days=8):
                selected.results.append(effective)
            else:
                selected.incomplete = True
        else:
            selected.incomplete = True
        if status != "ok":
            selected.incomplete = True
    return selected


def _previous_events(
    config,
    stores,
    at,
    selected,
    distance,
    *,
    sitemap_history: Sequence[SourceResult] | None = None,
) -> set[str]:
    if not selected.current:
        return set()
    earliest = min((row.observed_at for row in selected.current), default=at)
    earlier = earliest - timedelta(microseconds=1)
    if hasattr(stores.ecosystem, "source_histories"):
        attempts, _ = stores.ecosystem.source_histories(config.domain, selected.ids, earlier)
        rows = [
            result
            for source_id in selected.ids
            if (result := attempts.get(source_id)) is not None
            and earlier - result.observed_at <= timedelta(days=7)
        ]
    else:
        rows = [
            result
            for source_id in selected.ids
            if (result := stores.ecosystem.source_history(config.domain, source_id, earlier))
            and earlier - result.observed_at <= timedelta(days=7)
        ]
    if not rows:
        return set()
    content = build_ecosystem(
        config,
        rows,
        simhash_distance=distance,
        as_of=earlier,
        store=stores.ecosystem,
        sitemap_history=sitemap_history,
        event_ids_only=True,
    )
    return content["event_ids"]


def _score_digest_candidates(config, at, candidates, stores, llm, decision) -> dict:
    preferences = config.preferences
    rows = [row.model_dump(mode="json") for row in candidates]
    if llm and llm.reasoning_effort:
        llm_config = (llm.base_url, llm.model, llm.filter_model, llm.reasoning_effort)
    elif llm:
        llm_config = (llm.base_url, llm.model, llm.filter_model)
    else:
        llm_config = None
    if decision is not None:
        categories = config.taxonomy.ecosystem_categories
        # The revised shortlist invalidates batch results while Jev answers remain reusable.
        evaluation = stable_id(
            "jev-evaluation-v2",
            SCORING_VERSION,
            DIGEST_RUBRIC,
            config.domain,
            utc_time(at),
            rows,
            [category.model_dump(mode="json") for category in categories],
            decision.backend.model,
            (llm_config, preferences.focus, preferences.exclusions, preferences.daily_limit)
            if llm
            else None,
        )
        analyzed = stores.ecosystem.read_evaluation(evaluation)
        if analyzed is None:
            result = evaluate_candidates(
                candidates,
                preferences,
                llm,
                decision=decision,
                domain=config.domain,
                categories=categories,
            )
            analyzed = asdict(result)
            if not result.llm_model or result.mode in STAGE2_COMPLETED:
                analyzed = stores.ecosystem.save_evaluation(evaluation, analyzed)
        else:
            decision.stats.batch_hits += 1
        scored = asdict(rank_candidates(ScoredDigest(**analyzed), preferences))
    else:
        evaluation = stable_id(
            "evaluation",
            SCORING_VERSION,
            config.domain,
            utc_time(at),
            preferences.model_dump(mode="json"),
            llm_config,
            rows,
        )
        scored = stores.ecosystem.read_evaluation(evaluation)
        if scored is None:
            result = score_candidates(candidates, preferences, llm)
            mode = "rules_only" if result.mode == "deterministic_fallback" else result.mode
            scored = {**asdict(result), "mode": mode}
            if not llm or mode in STAGE2_COMPLETED:
                scored = stores.ecosystem.save_evaluation(evaluation, scored)
    return redact_description_fields(scored)


def _preserved_same_day_digest(
    root: Path,
    prior,
    day: str,
    at: datetime,
    known_sources: set[str],
    history: DigestHistory,
    *,
    ecosystem_event_ids: set[str],
) -> _SameDayDigest | None:
    if prior is None or prior.modules["digest"].path is None:
        return None
    prior_time = prior.modules["digest"].generated_at
    if prior_time is not None and datetime.fromisoformat(prior_time) >= at:
        return None
    raw = read_json(read_file(root, prior.modules["digest"].path))
    archived = model(DigestFile, raw)
    if archived.snapshot_date != day or not archived.items:
        return None
    cited = {ev.source_id for row in (*archived.items, *archived.alerts) for ev in row.evidence}
    if not cited <= known_sources:
        return None
    snapshots = {}
    alerts = {alert.digest_item_id: alert.kind for alert in archived.alerts}
    kept = []
    for row, original in zip(archived.items, raw["items"], strict=True):
        if row.module == "ecosystem" and (
            row.related is None or row.related.record_id not in ecosystem_event_ids
        ):
            continue
        content = related_content(
            root,
            archived.domain,
            row,
            day,
            prior.modules[row.module].path,
            snapshots,
        )
        if low_value_ecosystem(row, content) or history.repeated(row, content):
            continue
        if row.evolution is None:
            enriched = history.attach_item(row, content, alert=alerts.get(row.id))
            if enriched.evolution is not None:
                original = {**original, "evolution": enriched.evolution.model_dump()}
        kept.append(original)
    payload = {**raw, "items": kept}
    for key in ("schema_version", "domain", "snapshot_id", "snapshot_date", "generated_at"):
        payload.pop(key, None)
    clipped = len(kept) < len(archived.items)
    if clipped:
        kept_ids = {row["id"] for row in kept}
        payload["items"] = [{**row, "rank": rank} for rank, row in enumerate(kept, 1)]
        payload["alerts"] = [row for row in raw["alerts"] if row["digest_item_id"] in kept_ids]
        for key in ("executive_summary", "analysis_mode", "decision_stats", "model", "llm_model"):
            payload.pop(key, None)
    return _SameDayDigest(payload, clipped)


def _merge_same_day_digest(
    fresh: dict,
    preserved: dict,
    limit: int,
) -> tuple[dict, set[str]]:
    if preserved.get("weights_pct") != fresh.get("weights_pct") or preserved.get(
        "scoring_version"
    ) != fresh.get("scoring_version"):
        return fresh, set()

    fresh_ids = {row["id"] for row in fresh["items"]}
    combined = {row["id"]: dict(row) for row in preserved["items"]}
    for row in fresh["items"]:
        combined[row["id"]] = dict(row)
    ranked = sorted(combined.values(), key=lambda row: (-row["score"], row["id"]))[:limit]
    merged_items = [{**row, "rank": index} for index, row in enumerate(ranked, start=1)]
    kept_ids = {row["id"] for row in merged_items}
    preserved_ids = kept_ids - fresh_ids

    alerts_by_kind = {}
    for alert in (*fresh.get("alerts", ()), *preserved.get("alerts", ())):
        if alert["digest_item_id"] in kept_ids and alert["kind"] not in alerts_by_kind:
            alerts_by_kind[alert["kind"]] = dict(alert)
    merged_alerts = list(alerts_by_kind.values())[:3]

    fresh_mode = fresh.get("analysis_mode") or "rules_only"
    prev_mode = preserved.get("analysis_mode") or "rules_only"
    mode = (
        fresh_mode
        if MODE_PRIORITY.get(fresh_mode, 0) >= MODE_PRIORITY.get(prev_mode, 0)
        else prev_mode
    )

    merged = {
        **fresh,
        "analysis_mode": mode,
        "items": merged_items,
        "alerts": merged_alerts,
    }
    if not merged.get("llm_model") and preserved.get("llm_model"):
        merged["llm_model"] = preserved["llm_model"]
    if not merged.get("model") and preserved.get("model"):
        merged["model"] = preserved["model"]
    if preserved.get("executive_summary") and (
        not merged.get("executive_summary") or len(fresh["items"]) < len(preserved["items"])
    ):
        merged["executive_summary"] = preserved["executive_summary"]
    prev_stats = preserved.get("decision_stats")
    fresh_stats = fresh.get("decision_stats")
    if isinstance(prev_stats, dict) and isinstance(fresh_stats, dict):
        merged["decision_stats"] = (
            dict(prev_stats)
            if (prev_stats.get("evaluated") or 0) > (fresh_stats.get("evaluated") or 0)
            else dict(fresh_stats)
        )
    elif isinstance(prev_stats, dict) and not fresh_stats:
        merged["decision_stats"] = dict(prev_stats)
    return merged, preserved_ids


def _digest(
    config,
    at,
    day,
    contents,
    selections,
    stores,
    llm,
    decision,
    distance,
    *,
    editorial_history: DigestHistory,
    preserved_same_day: _SameDayDigest | None = None,
    sitemap_history: Sequence[SourceResult] | None = None,
) -> tuple[dict, set[str]]:
    if hasattr(stores.benchmarks, "previous_histories"):
        prev = stores.benchmarks.previous_histories(
            config.domain,
            [(row.source_id, row.observed_at) for row in selections["benchmarks"].current],
        )
    else:
        prev = {
            row.source_id: previous
            for row in selections["benchmarks"].current
            if (
                previous := stores.benchmarks.source_history(
                    config.domain,
                    row.source_id,
                    row.observed_at,
                    successful=True,
                    before=True,
                )
            )
        }
    previous_benchmarks, _ = build_benchmarks(config, list(prev.values()))
    sources = {row.source_id for selection in selections.values() for row in selection.current}
    for row in selections["benchmarks"].current:
        if (previous := prev.get(row.source_id)) and not same_run_coverage(row, previous):
            sources.discard(row.source_id)
    prev_events = (
        _previous_events(
            config,
            stores,
            at,
            selections["ecosystem"],
            distance,
            sitemap_history=sitemap_history,
        )
        if selections["ecosystem"].current and contents["ecosystem"]["events"]
        else set()
    )
    candidates, alerts = build_candidates(
        contents,
        previous_benchmarks,
        prev_events,
        sources,
        at,
        fallback=False,
    )
    preferences = config.preferences

    def editorial(rows: list[Candidate]) -> list[Candidate]:
        return [
            editorial_history.attach(row, contents[row.module])
            for row in rows
            if not editorial_history.repeated(row, contents[row.module])
        ]

    current = editorial(candidates)
    candidates = [row for row in current if row.change != "observation"]
    seen_candidate_ids = {row.id for row in candidates}
    preserved = preserved_same_day.payload if preserved_same_day else None
    clipped = preserved_same_day is not None and preserved_same_day.clipped
    rich_preserved = not clipped and preserved is not None and len(preserved["items"]) >= 3
    if not candidates and rich_preserved:
        return preserved, {row["id"] for row in preserved["items"]}

    def snapshot_news(fallback: list[Candidate]) -> list[Candidate]:
        return editorial(
            [
                row
                for row in fallback
                if row.change != "observation" and row.id not in seen_candidate_ids
            ]
        )

    if clipped:
        candidates.extend(snapshot_news(fallback_snapshot_candidates(contents, sources, at)))
    scored = _score_digest_candidates(config, at, candidates, stores, llm, decision)
    minimum_items = min(3, preferences.daily_limit)
    if not clipped and not rich_preserved and len(scored["items"]) < minimum_items:
        fallback = fallback_snapshot_candidates(contents, sources, at)
        extra_news = snapshot_news(fallback)
        if extra_news:
            topup = _score_digest_candidates(
                config, at, [*candidates, *extra_news], stores, llm, decision
            )
            if len(topup["items"]) > len(scored["items"]):
                scored = topup

        shortfall = minimum_items - len(scored["items"])
        if shortfall > 0:
            observations = [row for row in fallback if row.change == "observation"]
            current_observations = [row for row in current if row.change == "observation"]
            modules = {row["module"] for row in scored["items"]}
            modules.update(row.module for row in current_observations)
            # Snapshot observations broaden a sparse single-module digest.
            snapshot_observations = editorial(observations) if len(modules) <= 1 else []
            new_baselines = {row.id: row for row in [*snapshot_observations, *current_observations]}
            if scored["items"]:
                baseline = score_candidates(
                    [row for row in new_baselines.values() if row.id not in seen_candidate_ids],
                    preferences,
                )
                # Preserve the selected news and use rule scores for the remaining slots.
                combined = [*scored["items"], *baseline.items[:shortfall]]
                scored["items"] = rank_candidates(
                    ScoredDigest(scored["mode"], combined), preferences
                ).items
            else:
                if new_baselines:
                    scored = _score_digest_candidates(
                        config, at, list(new_baselines.values()), stores, llm, decision
                    )
                    alerts = []
                if not scored["items"] and preserved is None:
                    baseline = score_candidates(observations, preferences)
                    if baseline.items:
                        scored = {
                            **asdict(baseline),
                            "mode": "rules_only",
                            "items": baseline.items[:2],
                        }
                        alerts = []
    if not scored["items"] and preserved is not None and not clipped:
        return preserved, {row["id"] for row in preserved["items"]}

    selected = {row["id"]: row for row in scored["items"]}
    chosen = {}
    for alert in sorted(
        alerts,
        key=lambda row: (
            selected.get(row.candidate_id, {}).get("rank", 1000),
            row.kind,
            row.baseline,
        ),
    ):
        if alert.candidate_id not in selected:
            continue
        chosen.setdefault(
            alert.kind,
            {
                "id": stable_id("alert", config.domain, day, alert.kind),
                "kind": alert.kind,
                "digest_item_id": alert.candidate_id,
                "title": alert.title,
                "summary": alert.summary,
                "baseline": alert.baseline,
                "evidence": [ev.model_dump() for ev in alert.evidence],
            },
        )
    fresh = {
        "digest_id": stable_id("digest", config.domain, day),
        "scoring_version": SCORING_VERSION,
        "analysis_mode": scored["mode"],
        "daily_limit": preferences.daily_limit,
        "weights_pct": weights_for(preferences),
        "items": scored["items"],
        "alerts": list(chosen.values()),
        **{
            field: scored[field]
            for field in ("decision_stats", "model", "llm_model", "executive_summary")
            if scored.get(field) is not None
        },
    }
    if clipped and preserved is not None:
        merged, preserved_ids = _merge_same_day_digest(fresh, preserved, preferences.daily_limit)
        items = merged["items"]
        if items and (
            not merged.get("executive_summary") or {row["id"] for row in items} != selected.keys()
        ):
            headlines = "、".join(
                f"「{clean_text(row.get('title_zh') or row['title'], 80)}」" for row in items[:3]
            )
            merged["executive_summary"] = f"本期收录 {len(items)} 条更新。头条包括{headlines}。"
        return merged, preserved_ids
    if (
        preserved is not None
        and len(fresh["items"]) < len(preserved["items"])
        and MODE_PRIORITY.get(preserved.get("analysis_mode") or "rules_only", 0)
        >= MODE_PRIORITY.get(fresh.get("analysis_mode") or "rules_only", 0)
    ):
        return _merge_same_day_digest(fresh, preserved, preferences.daily_limit)
    return fresh, set()


def _plain(value: str) -> str:
    escaped = escape(" ".join(value.split()), quote=False)
    return "".join("\\" + char if char in "\\[]*_" else char for char in escaped)


def render_digest(payload: DigestFile) -> bytes:
    lines = [
        "# Frontier Pulse 每日简报",
        "",
        f"{_plain(payload.domain)} · {payload.snapshot_date} · {payload.generated_at}",
        "",
    ]
    if payload.analysis_mode:
        lines.extend((f"研判模式 {payload.analysis_mode}", ""))
    if payload.decision_stats:
        stats = payload.decision_stats
        lines.extend(
            (
                f"初筛 {stats.evaluated} 条 · 注入拦截 {stats.injection_blocked} 条"
                f" · 低相关 {stats.irrelevant} 条 · 规则降级 {stats.fallback} 条",
                "",
            )
        )
    if payload.executive_summary:
        lines.extend(("## 当日总评", "", _plain(payload.executive_summary), ""))
    if not payload.items:
        lines.extend(("本批暂无符合一手证据要求的精选。", ""))
    for item in payload.items:
        lines.extend(
            (
                f"## {item.rank}. {_plain(item.title_zh or item.title)}",
                "",
                f"{_plain(item.summary_zh or item.summary)}（{item.score:.2f} 分）",
                "",
                *((_plain(item.why_it_matters), "") if item.why_it_matters else ()),
                *_evolution_lines(item.evolution),
                " · ".join(f"[{_plain(ev.source_id)}](<{ev.source_url}>)" for ev in item.evidence),
                "",
            )
        )
    if payload.alerts:
        lines.extend(("## 关键异动", ""))
        lines.extend(
            f"- **{_plain(row.title)}** {_plain(row.summary)} 基线 {_plain(row.baseline)}"
            for row in payload.alerts
        )
        lines.append("")
    return "\n".join(lines).encode("utf-8")


def _evolution_lines(evolution) -> tuple[str, ...]:
    if not evolution or not evolution.previous:
        return ()
    previous = evolution.previous
    title = _plain(previous.title)
    link = f"[{title}](<{previous.evidence_url}>)" if previous.evidence_url else title
    note = f" · {_plain(evolution.delta_note)}" if evolution.delta_note else ""
    return f"演进脉络 · {previous.date} {link}{note}", ""


def _digest_paths(domain: str, default: str, day: str) -> tuple[str, str]:
    prefix = "" if domain == default else f"domains/{domain}/"
    return f"{prefix}digest/latest.md", f"{prefix}briefings/daily/{day}.md"


def _pipeline_alias(domain: str, default: str) -> str:
    return "pipeline.json" if domain == default else f"domains/{domain}/pipeline.json"


def _stage_file(root: Path, path: str, content: bytes) -> None:
    destination = target(root, path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        os.replace(temporary, destination)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def _validate(root: Path, overlay: dict[str, bytes]) -> tuple[Manifest, dict[str, Manifest]]:
    bytes_cache: dict[str, bytes] = {}
    snapshot_cache: SnapshotCache = {}
    digest_cache: dict[str, DigestFile] = {}
    pipeline_bytes_cache: dict[str, bytes] = {}

    def read(path: str) -> bytes:
        if path in overlay:
            return overlay[path]
        cached = bytes_cache.get(path)
        if cached is None:
            cached = read_file(root, path)
            bytes_cache[path] = cached
        return cached

    def load_digest(path: str) -> DigestFile:
        cached = digest_cache.get(path)
        if cached is not None:
            return cached
        for (snap_path, _, _), snap in snapshot_cache.items():
            if snap_path == path and isinstance(snap, DigestFile):
                digest_cache[path] = snap
                return snap
        parsed = model(DigestFile, read_json(read(path)))
        digest_cache[path] = parsed
        return parsed

    def expected_pipeline_bytes(path: str, digest: DigestFile) -> bytes:
        cached = pipeline_bytes_cache.get(path)
        if cached is None:
            cached = json_bytes(build_pipeline(digest))
            pipeline_bytes_cache[path] = cached
        return cached

    with validation_pass():
        manifest = check_archive(read, snapshot_cache=snapshot_cache)
        for domain in manifest.domains:
            reference = domain.modules["digest"]
            if reference.path is None:
                require(domain.pipeline_path is None, "pipeline telemetry requires a digest")
                continue
            day = day_key(reference.generated_at, domain.timezone)
            latest, dated = _digest_paths(domain.domain, manifest.default_domain, day)
            markdown = read(latest)
            check_markdown(markdown)
            require(markdown == read(dated), "briefing archive differs from latest Markdown")
            if domain.pipeline_path is not None:
                digest = load_digest(reference.path)
                expected_path = snapshot_path(domain.domain, day, digest.snapshot_id, "pipeline")
                require(domain.pipeline_path == expected_path, "invalid pipeline snapshot path")
                expected = expected_pipeline_bytes(reference.path, digest)
                alias = _pipeline_alias(domain.domain, manifest.default_domain)
                require(
                    read(expected_path) == expected and read(alias) == expected,
                    "pipeline telemetry differs from its digest",
                )
        domains = {entry.domain for entry in manifest.domains}
        paths = {path for path in overlay if path.startswith("archives/")}
        base = target(root, "archives")
        if base.is_dir():
            for child in base.iterdir():
                if child.is_dir() or child.is_symlink():
                    require(child.name in domains, "unknown archive domain")
                    paths.update(archive_paths(root, child.name))
        archives = {}
        for path in sorted(paths):
            require(path.split("/")[1] in domains, "unknown archive domain")
            archived = check_daily_archive(read, path, snapshot_cache=snapshot_cache)
            entry = archived.domains[0]
            if entry.pipeline_path is not None:
                digest_ref = entry.modules["digest"]
                require(digest_ref.path is not None, "pipeline telemetry requires a digest")
                digest = load_digest(digest_ref.path)
                expected_path = snapshot_path(
                    entry.domain,
                    digest.snapshot_date,
                    digest.snapshot_id,
                    "pipeline",
                )
                require(entry.pipeline_path == expected_path, "invalid pipeline snapshot path")
                require(
                    read(expected_path) == expected_pipeline_bytes(digest_ref.path, digest),
                    "pipeline telemetry differs from its digest",
                )
            archives[path] = archived
        return manifest, archives


def validate_publish(root: Path) -> Manifest:
    manifest, _ = _validate(root, {})
    return manifest


def _referenced_files(manifest: Manifest, archives: dict[str, Manifest]) -> set[str]:
    names = {"manifest.json", *archives}
    for archived in archives.values():
        entry = archived.domains[0]
        names.update(ref.path for ref in entry.modules.values() if ref.path is not None)
        if entry.pipeline_path is not None:
            names.add(entry.pipeline_path)
    for domain in manifest.domains:
        if domain.pipeline_path is not None:
            names.update(
                (
                    domain.pipeline_path,
                    _pipeline_alias(domain.domain, manifest.default_domain),
                )
            )
        for module, file in domain.modules.items():
            if file.path is None:
                continue
            names.add(file.path)
            names.add(alias_path(domain.domain, manifest.default_domain, module))
            if module == "digest":
                day = day_key(file.generated_at, domain.timezone)
                names.update(_digest_paths(domain.domain, manifest.default_domain, day))
    return names


def apply_staged_publication(staged: Path, root: Path) -> None:
    """Validate the data-job artifact as an overlay before writing to the data checkout."""
    staged, root = staged.absolute(), root.absolute()
    require(staged.is_dir() and not staged.is_symlink(), "staged publication is missing")
    require(
        not staged.resolve().is_relative_to(root.resolve())
        and not root.resolve().is_relative_to(staged.resolve()),
        "staged publication and archive must use separate directories",
    )
    overlay = {}
    staged_state = None
    for path in sorted(staged.rglob("*")):
        name = path.relative_to(staged).as_posix()
        require(not path.is_symlink(), "symlink in staged publication")
        if path.is_dir():
            continue
        require(path.is_file(), "unexpected staged file type")
        if name == _STATE_PATH:
            staged_state = target(staged, name)
        else:
            overlay[name] = read_file(staged, name)

    require(bool(overlay) or staged_state is not None, "staged publication is empty")
    manifest, archives = _validate(root, overlay)
    require(
        overlay.keys() <= _referenced_files(manifest, archives),
        "unexpected staged publication file",
    )
    if staged_state is not None:
        validate_state(staged_state)
    else:
        validate_state(target(root, _STATE_PATH))

    _check_destinations(root, overlay)
    if staged_state is not None:
        _stage_file(root, _STATE_PATH, staged_state.read_bytes())
    _write_publication(root, overlay)
    _prune_unreferenced_snapshots(root, manifest, archives)


def _fallback(previous, name, selection) -> dict:
    code = (
        "upstream_unavailable"
        if any(row["status"] in {"failed", "degraded"} for row in selection.health)
        else "no_snapshot"
    )
    if previous and previous.modules[name].path is not None:
        old = previous.modules[name].model_dump()
        return {**old, "status": "stale", "source_ids": selection.ids, "issue": _issue(code)}
    return {
        "status": "unavailable",
        "path": None,
        "snapshot_id": None,
        "generated_at": None,
        "stale_after": None,
        "source_ids": selection.ids,
        "issue": _issue(code),
    }


def _domain(
    config,
    times,
    at,
    published_at,
    stores,
    previous,
    llm,
    decision,
    distance,
    root,
    default,
    overlay,
) -> dict:
    domain = config.domain
    prior = (
        next((row for row in previous.domains if row.domain == domain), None) if previous else None
    )
    timezone = prior.timezone if prior else "Asia/Shanghai" if domain == "ai" else "UTC"
    stamp = utc_time(at)
    day = day_key(stamp, timezone)
    archive_day = day_key(published_at, timezone)
    overlay.update(
        _backfill_missing_archives(
            root,
            domain,
            archive_day,
            timezone,
            config.taxonomy.schema_version,
            prior,
        )
    )
    groups = {
        name: [row for row in config.sources.sources if row.module == name]
        for name in (ModuleName.BENCHMARKS, ModuleName.EXTENSIONS)
    }
    groups["ecosystem"] = source_entries(config)
    selected = {
        name: _select(sources, getattr(stores, name), domain, at, times[name], timezone)
        for name, sources in groups.items()
    }
    health = {row["source_id"]: row for selection in selected.values() for row in selection.health}
    bench, incomplete = build_benchmarks(config, selected["benchmarks"].results)
    selected["benchmarks"].incomplete |= incomplete
    if hasattr(stores.extensions, "week_baselines"):
        baselines = {
            source_id: previous.items
            for source_id, previous in stores.extensions.week_baselines(
                domain,
                [(row.source_id, row.observed_at) for row in selected["extensions"].results],
            ).items()
        }
    else:
        baselines = {
            row.source_id: previous.items
            for row in selected["extensions"].results
            if (
                previous := stores.extensions.week_baseline(domain, row.source_id, row.observed_at)
            )
        }
    ext = build_extensions(config, selected["extensions"].results, baselines)
    sitemap_ids = sorted(source.id for source in config.watchlist.sitemaps)
    earliest_eco = min(
        (row.observed_at for row in selected["ecosystem"].current),
        default=at,
    )
    sitemap_history = (
        stores.ecosystem.recent_signals(
            domain,
            sitemap_ids,
            earliest_eco - SITEMAP_WINDOW - timedelta(microseconds=1),
            at,
            include_sitemaps=True,
        )
        if sitemap_ids and hasattr(stores.ecosystem, "recent_signals")
        else None
    )
    eco = build_ecosystem(
        config,
        selected["ecosystem"].results,
        simhash_distance=distance,
        as_of=at,
        store=stores.ecosystem,
        llm=llm,
        extensions=selected["extensions"].results,
        sitemap_history=sitemap_history,
    )
    content = {"benchmarks": bench, "extensions": ext, "ecosystem": eco}
    digest = _Selected(
        sorted(health),
        [],
        [row for selection in selected.values() for row in selection.current],
        list(health.values()),
        any(selection.incomplete for selection in selected.values()),
    )
    preserved_item_ids: set[str] = set()
    if digest.current:
        editorial_history = load_history(root, overlay, domain, day)
        preserved_same_day = _preserved_same_day_digest(
            root,
            prior,
            day,
            at,
            set(health),
            editorial_history,
            ecosystem_event_ids={row["id"] for row in eco["events"]},
        )
        content["digest"], preserved_item_ids = _digest(
            config,
            at,
            day,
            content,
            selected,
            stores,
            llm,
            decision,
            distance,
            editorial_history=editorial_history,
            preserved_same_day=preserved_same_day,
            sitemap_history=sitemap_history,
        )
    selected["digest"] = digest
    batch_id = stable_id(
        "pulse",
        domain,
        stamp,
        {name: value for name, value in content.items() if selected[name].current},
    )
    modules = {}
    for name in MODULES:
        inputs = selected[name]
        alias = alias_path(domain, default, name)
        if not inputs.current:
            ref = _fallback(prior, name, inputs)
            if ref["path"]:
                archived = read_file(root, ref["path"])
                overlay[alias] = archived
                if name == "digest":
                    archived_digest = model(DigestFile, read_json(archived))
                    markdown = render_digest(archived_digest)
                    for path in _digest_paths(domain, default, archived_digest.snapshot_date):
                        overlay[path] = markdown
            modules[name] = ref
            continue
        payload = {
            "schema_version": 1,
            "domain": domain,
            "snapshot_id": batch_id,
            "snapshot_date": day,
            "generated_at": stamp,
            **content[name],
        }
        if name == "digest":
            for item in payload["items"]:
                if item["related"] and item["id"] not in preserved_item_ids:
                    item["related"]["snapshot_id"] = batch_id
            markdown = render_digest(model(DigestFile, payload))
            for path in _digest_paths(domain, default, day):
                overlay[path] = markdown
        path = snapshot_path(domain, day, batch_id, name)
        serializer = (
            compact_json_bytes if name in {"benchmarks", "extensions", "ecosystem"} else json_bytes
        )
        overlay[path] = overlay[alias] = serializer(payload)
        weekly_only = inputs.health and all(row["cadence"] == "weekly" for row in inputs.health)
        modules[name] = {
            "status": "partial" if inputs.incomplete else "fresh",
            "path": path,
            "snapshot_id": batch_id,
            "generated_at": stamp,
            "stale_after": utc_time(
                at + (timedelta(days=8) if weekly_only else timedelta(hours=26))
            ),
            "source_ids": inputs.ids,
            "issue": _issue("incomplete") if inputs.incomplete else None,
        }
    if prior and any(row["status"] == "stale" for row in modules.values()):
        for earlier in prior.source_health:
            health.setdefault(earlier.source_id, earlier.model_dump())
    pipeline_path = None
    if modules["digest"]["path"] is not None:
        digest_file = model(DigestFile, read_json(overlay[alias_path(domain, default, "digest")]))
        pipeline_path = snapshot_path(
            domain,
            digest_file.snapshot_date,
            digest_file.snapshot_id,
            "pipeline",
        )
        overlay[pipeline_path] = overlay[_pipeline_alias(domain, default)] = json_bytes(
            build_pipeline(digest_file)
        )
    entry = {
        "domain": domain,
        "label": "AI" if domain == "ai" else domain.replace("_", " ").title(),
        "timezone": timezone,
        "taxonomy_version": config.taxonomy.schema_version,
        "source_health": [health[key] for key in sorted(health)],
        "modules": modules,
        **({"pipeline_path": pipeline_path} if pipeline_path else {}),
    }
    overlay[archive_path(domain, archive_day)] = daily_manifest(domain, published_at, entry)
    return entry


def plan_publication(
    configs: Sequence[FrontierConfig],
    database: Path,
    root: Path,
    *,
    use_llm: bool = False,
    simhash_distance: int = DEFAULT_DISTANCE,
    on_decision_stats: Callable[[DecisionStats], None] | None = None,
) -> dict[str, bytes]:
    root = root.absolute()
    require(
        bool(configs) and len({cfg.domain for cfg in configs}) == len(configs),
        "publish requires distinct domain configurations",
    )
    with validation_pass():
        previous = (
            check_archive(lambda path: read_file(root, path), verify_aliases=False)
            if (root / "manifest.json").exists()
            else None
        )
        default = configs[0].domain
        stores = _Stores(SQLiteStore(database), ExtensionStore(database), EcosystemStore(database))
        times = {cfg.domain: stores.times(cfg.domain) for cfg in configs}
        known = [at for values in times.values() for at in values.values() if at is not None]
        stamp = max(known) if known else datetime.now(UTC)
        if previous:
            require(
                stamp >= datetime.fromisoformat(previous.generated_at),
                "database predates the current published manifest",
            )
            require(
                {row.domain for row in previous.domains} <= set(times),
                "include the configuration for each previously published domain",
            )
            require(previous.default_domain == default, "keep the existing default domain first")
        overlay = {}
        published_at = utc_time(stamp)
        with configured_llm(use_llm) as llm, configured_jev() as backend:
            decision = DecisionService(backend, DecisionCache(database)) if backend else None
            domains = [
                _domain(
                    cfg,
                    times[cfg.domain],
                    max(
                        (at for at in times[cfg.domain].values() if at is not None), default=stamp
                    ),
                    published_at,
                    stores,
                    previous,
                    llm,
                    decision,
                    simhash_distance,
                    root,
                    default,
                    overlay,
                )
                for cfg in sorted(configs, key=lambda row: row.domain)
            ]
            if decision is not None and on_decision_stats is not None:
                on_decision_stats(decision.stats)
        overlay["manifest.json"] = json_bytes(
            {
                "schema_version": 1,
                "generated_at": published_at,
                "default_domain": default,
                "domains": domains,
            }
        )
        return overlay


def _check_destinations(root: Path, overlay: dict[str, bytes]) -> None:
    for name, content in overlay.items():
        file = target(root, name)
        if name.startswith("snapshots/") and file.exists():
            require(file.read_bytes() == content, "immutable snapshot already has different bytes")


def _write_publication(root: Path, overlay: dict[str, bytes]) -> None:
    # A manifest only advances after every immutable file and its alias is written.
    def order(name: str) -> tuple[bool, bool, str]:
        return name == "manifest.json", name.startswith("archives/"), name

    for name in sorted(overlay, key=order):
        _stage_file(root, name, overlay[name])


def _prune_unreferenced_snapshots(
    root: Path,
    manifest: Manifest,
    archives: dict[str, Manifest],
) -> None:
    referenced = _referenced_files(manifest, archives)
    retained_ids: set[str] = set()
    for path in referenced:
        parts = path.split("/")
        if len(parts) == 5 and parts[0] == "snapshots":
            retained_ids.add(parts[3])
            if parts[4] == "digest.json":
                digest_file = target(root, path)
                if not digest_file.is_file():
                    continue
                raw = read_json(digest_file.read_bytes())
                for item in raw.get("items", ()):
                    if not isinstance(item, dict):
                        continue
                    related = item.get("related")
                    if isinstance(related, dict) and isinstance(related.get("snapshot_id"), str):
                        retained_ids.add(related["snapshot_id"])
                    evolution = item.get("evolution")
                    if isinstance(evolution, dict):
                        prev = evolution.get("previous")
                        if isinstance(prev, dict) and isinstance(prev.get("snapshot_id"), str):
                            retained_ids.add(prev["snapshot_id"])
                        for milestone in evolution.get("recent_milestones", ()):
                            if isinstance(milestone, dict) and isinstance(
                                milestone.get("snapshot_id"), str
                            ):
                                retained_ids.add(milestone["snapshot_id"])

    for archive_manifest_path in sorted(archives):
        parts = archive_manifest_path.split("/")
        if len(parts) != 4 or parts[0] != "archives":
            continue
        domain, day = parts[1], parts[2]
        day_dir = root / "snapshots" / domain / day
        if not day_dir.is_dir() or day_dir.is_symlink():
            continue
        for batch_dir in sorted(day_dir.iterdir()):
            if not batch_dir.is_dir() or batch_dir.is_symlink() or batch_dir.name in retained_ids:
                continue
            for child in sorted(batch_dir.iterdir()):
                rel = child.relative_to(root).as_posix()
                if child.is_file() and not child.is_symlink() and rel not in referenced:
                    child.unlink(missing_ok=True)
            try:
                batch_dir.rmdir()
            except OSError:
                pass


def publish(
    configs: Sequence[FrontierConfig],
    database: Path,
    root: Path,
    *,
    use_llm: bool = False,
    simhash_distance: int = DEFAULT_DISTANCE,
    on_decision_stats: Callable[[DecisionStats], None] | None = None,
) -> dict:
    root = root.absolute()
    overlay = plan_publication(
        configs,
        database,
        root,
        use_llm=use_llm,
        simhash_distance=simhash_distance,
        on_decision_stats=on_decision_stats,
    )
    manifest, archives = _validate(root, overlay)
    _check_destinations(root, overlay)
    require(
        all(target(root, name).resolve() != database.resolve() for name in overlay),
        "archive file collides with SQLite state",
    )
    _write_publication(root, overlay)
    _prune_unreferenced_snapshots(root, manifest, archives)
    return manifest.model_dump()
