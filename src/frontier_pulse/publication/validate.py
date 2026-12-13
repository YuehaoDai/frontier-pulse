"""Fail-closed validation for version-1 snapshots and their published references."""

import json
import math
import re
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError

from ..public_data import cached_env_secrets, contains_email, public_url, safe_text
from .schema import (
    MODULES,
    BenchmarksFile,
    DigestFile,
    DomainEntry,
    EcosystemFile,
    Evidence,
    ExtensionsFile,
    Manifest,
    ModuleFile,
    Record,
    Snapshot,
)

_TYPES = dict(
    zip(MODULES, (BenchmarksFile, ExtensionsFile, EcosystemFile, DigestFile), strict=True)
)
_PRIVATE_FIELD = re.compile(
    r"(?i)(?:^|[_-])(?:prompts?|password|credentials?|secret|api[_-]?key|"
    r"access[_-]?token|authorization|systemPrompt|userPrompt)(?:$|[_-])"
)
_SIMPLE_KEY = re.compile(r"[\w.-]+\Z")
_ARCHIVE_REL_PATH = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\Z")
_MARKDOWN_LINK = re.compile(r"(?<!\\)\]\(\s*(?:<([^>\r\n]+)>|([^\s)]+))")
_MAX_VALIDATION_SET = 262_144
_VALIDATION_PASS: ContextVar[tuple[set[str], set[str]] | None] = ContextVar(
    "frontier_pulse_validation_pass", default=None
)


@contextmanager
def validation_pass() -> Iterator[tuple[set[str], set[str]]]:
    existing = _VALIDATION_PASS.get()
    if existing is not None:
        yield existing
        return
    with cached_env_secrets():
        caches: tuple[set[str], set[str]] = (set(), set())
        token = _VALIDATION_PASS.set(caches)
        try:
            yield caches
        finally:
            _VALIDATION_PASS.reset(token)


class PublishError(ValueError):
    """A report cannot cross the publication boundary."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise PublishError(message)


def unique(values: Iterable[object], label: str) -> None:
    values = list(values)
    require(len(set(values)) == len(values), f"duplicate {label}")


def check_public(value: object) -> None:
    caches = _VALIDATION_PASS.get()
    if caches is None:
        with validation_pass() as fresh_caches:
            _check_public_with_caches(value, fresh_caches[0], fresh_caches[1])
        return
    _check_public_with_caches(value, caches[0], caches[1])


def _check_public_with_caches(
    root_value: object, checked_keys: set[str], checked_strings: set[str]
) -> None:
    if len(checked_keys) > _MAX_VALIDATION_SET:
        checked_keys.clear()
    if len(checked_strings) > _MAX_VALIDATION_SET:
        checked_strings.clear()
    stack = [root_value]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            for key, child in current.items():
                require(isinstance(key, str), "invalid object key")
                if key not in checked_keys:
                    require(not contains_email(key), "email address is forbidden in public data")
                    require(safe_text(key), "private or unsafe object key")
                    if _SIMPLE_KEY.fullmatch(key) is not None:
                        require(_PRIVATE_FIELD.search(key) is None, "private or forbidden field")
                    checked_keys.add(key)
                if isinstance(child, str):
                    if child not in checked_strings:
                        require(
                            not contains_email(child),
                            "email address is forbidden in public data",
                        )
                        require(safe_text(child), "unsafe text or non-public address")
                        checked_strings.add(child)
                elif isinstance(child, (dict, list, tuple)):
                    stack.append(child)
        elif isinstance(current, (tuple, list)):
            for child in current:
                if isinstance(child, str):
                    if child not in checked_strings:
                        require(
                            not contains_email(child),
                            "email address is forbidden in public data",
                        )
                        require(safe_text(child), "unsafe text or non-public address")
                        checked_strings.add(child)
                elif isinstance(child, (dict, list, tuple)):
                    stack.append(child)
        elif isinstance(current, str) and current not in checked_strings:
            require(not contains_email(current), "email address is forbidden in public data")
            require(safe_text(current), "unsafe text or non-public address")
            checked_strings.add(current)


def model[T: Record](cls: type[T], value: object) -> T:
    check_public(value)
    if isinstance(value, dict) and "schema_version" in value:
        require(type(value["schema_version"]) is int, "schema_version must be an integer")
    try:
        return cls.model_validate(value)
    except ValidationError as error:
        # Locations are structural. Never include validation inputs or upstream content.
        issues = ", ".join(
            ".".join(
                str(field)
                for field in row["loc"]
                if isinstance(field, int) or str(field) in cls.model_fields
            )
            or "record"
            for row in error.errors(include_input=False, include_context=False)[:5]
        )
        raise PublishError(f"{cls.__name__} violates schema v1 ({issues})") from None


def read_json(data: bytes) -> dict:
    def pairs(items: list[tuple[str, object]]) -> dict:
        unique((key for key, _ in items), "JSON keys")
        return dict(items)

    def invalid_number(_):
        raise PublishError("non-finite JSON value")

    try:
        value = json.loads(
            data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid_number
        )
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise PublishError("invalid UTF-8 JSON") from None
    require(isinstance(value, dict), "expected JSON object")
    return value


def target(root: Path, path: str) -> Path:
    parts = PurePosixPath(path)
    require(
        _ARCHIVE_REL_PATH.fullmatch(path) is not None
        and all(part not in {".", ".."} for part in path.split("/")),
        "unsafe archive path",
    )
    result = root.joinpath(*parts.parts)
    require(result.resolve().is_relative_to(root.resolve()), "archive path escapes root")
    for parent in (result, *result.parents):
        if parent == root:
            break
        require(not parent.is_symlink(), "symlink in archive path")
    return result


def snapshot_path(domain: str, date: str, identifier: str, module: str) -> str:
    return f"snapshots/{domain}/{date}/{identifier}/{module}.json"


def archive_path(domain: str, date: str) -> str:
    return f"archives/{domain}/{date}/manifest.json"


def alias_path(domain: str, default: str, module: str) -> str:
    return (
        f"{module}/latest.json" if default == domain else f"domains/{domain}/{module}/latest.json"
    )


def day_key(at: str, timezone: str) -> str:
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise PublishError("manifest timezone is unavailable or invalid") from None
    return datetime.fromisoformat(at).astimezone(zone).date().isoformat()


def _evidence(rows: list[Evidence], sources: set[str], *, primary: bool = False) -> None:
    unique((row.key for row in rows), "evidence")
    require(all(row.source_id in sources for row in rows), "unknown evidence source")
    if primary:
        require(any(row.kind == "primary" for row in rows), "primary evidence required")


def _benchmark(file: BenchmarksFile, sources: set[str]) -> None:
    unique((cohort.id for cohort in file.cohorts), "cohorts")
    cohorts = {cohort.id: cohort for cohort in file.cohorts}
    for cohort in file.cohorts:
        unique((run.subject_id for run in cohort.runs), "subjects within cohort")
        metric, cost = cohort.metric, cohort.cost_basis
        require(
            metric.scale_min is None
            or metric.scale_max is None
            or metric.scale_min <= metric.scale_max,
            "invalid metric boundaries",
        )
        if cost and cost.unit == "usd_per_1m_tokens":
            require(cost.input_token_share is not None, "missing pricing token mix")
        require(
            (cohort.layer == "harness" and (
                cohort.fixed_model is not None
                or cohort.benchmark.id in {"frontier_harness_eval", "frontier_harness_arena"}
            )) or (cohort.layer != "harness" and cohort.fixed_model is None),
            "fixed model must agree with benchmark layer",
        )
        require(cohort.layer == "model" or cohort.fixed_harness is None, "invalid fixed harness")
        for run in cohort.runs:
            require(
                (run.model is not None) == (cohort.layer != "harness")
                and (run.harness is not None) == (cohort.layer != "model"),
                "benchmark entity must agree with layer",
            )
            require(cost is not None or run.cost is None, "missing cost basis")
            require(
                run.score is None
                or (
                    (metric.scale_min is None or metric.scale_min <= run.score)
                    and (metric.scale_max is None or run.score <= metric.scale_max)
                ),
                "benchmark score outside metric bounds",
            )
            _evidence(run.evidence, sources)
    unique((composite.id for composite in file.composites), "composites")
    for composite in file.composites:
        unique((entry.cohort_id for entry in composite.components), "composite components")
        require(
            math.isclose(math.fsum(row.weight_pct for row in composite.components), 100),
            "composite weights must total 100",
        )
        require(
            all(row.cohort_id in cohorts for row in composite.components),
            "composite references unknown cohort",
        )
        selected = [cohorts[row.cohort_id] for row in composite.components]
        require(all(row.layer == composite.layer for row in selected), "mixed composite layers")
        if composite.layer == "harness":
            first = selected[0]
            require(
                all(
                    row.fixed_model is not None and row.fixed_model == first.fixed_model
                    and row.protocol.settings_id == first.protocol.settings_id
                    for row in selected
                ),
                "mixed composite harness settings",
            )


def _extensions(file: ExtensionsFile, sources: set[str]) -> None:
    unique((row.id for row in file.extensions), "extensions")
    ids = {row.id for row in file.extensions}
    for row in file.extensions:
        unique(row.category_ids, "extension categories")
        _evidence(row.evidence, sources)
        if row.has_verified_metric is not None:
            require(row.has_verified_metric == (row.popularity_metric is not None),
                    "extension popularity evidence does not match its metric flag")
        if row.popularity_metric:
            require(any(ev.source_id == row.popularity_metric.source_id for ev in row.evidence),
                    "extension popularity does not reference one of its sources")
            require(row.popularity_metric.kind != "rank" or row.popularity_metric.value > 0,
                    "invalid extension source rank")
        review = row.security
        _evidence(review.evidence, sources)
        if review.status == "reviewed":
            require(
                bool(review.reviewed_at and review.reviewed_version and review.evidence)
                and all(
                    field is not None
                    for field in (review.permissions, review.data_access, review.network_targets)
                ),
                "incomplete review",
            )
        if review.status == "blocked":
            require(bool(review.evidence), "blocking evidence is required")
        if row.install:
            require(
                review.status in {"reviewed", "needs_review"}
                and row.install.version == row.version
                and len(row.install.command.splitlines()) == 1
                and bool(row.install.command.strip()),
                "unverified install metadata",
            )
    unique((group.id for group in file.ranking_groups), "ranking groups")
    for group in file.ranking_groups:
        require(group.source_id in sources, "unknown ranking source")
        _evidence(group.evidence, sources)
        unique((entry.extension_id for entry in group.entries), "ranking entries")
        require(
            (group.window_start is not None) == (group.kind == "rising"), "invalid ranking window"
        )
        if group.window_start:
            start = datetime.fromisoformat(group.window_start)
            end = datetime.fromisoformat(group.observed_at)
            require(end - start == timedelta(days=7), "expected seven UTC days")
        previous = None
        for index, entry in enumerate(group.entries, start=1):
            require(entry.extension_id in ids, "ranking references unknown extension")
            require(group.kind == "rising" or entry.value >= 0, "negative cumulative count")
            if previous is None or previous.value != entry.value:
                require(entry.rank == index, "invalid ranking rank")
            else:
                require(entry.rank == previous.rank, "ties must share rank")
            if previous is not None:
                require(previous.value >= entry.value, "ranking values must descend")
            previous = entry


def _ecosystem(file: EcosystemFile, sources: set[str]) -> None:
    unique((row.id for row in file.tools), "tools")
    unique((row.id for row in file.events), "tool events")
    ids = {row.id for row in file.tools}
    for tool in file.tools:
        _evidence(tool.evidence, sources)
        unique(
            ((row.type, row.target_tool_id, row.criterion) for row in tool.relations),
            "tool relations",
        )
        for relation in tool.relations:
            require(relation.target_tool_id in ids, "relation references unknown tool")
            _evidence(relation.evidence, sources)
    for event in file.events:
        require(event.tool_id in ids, "event references unknown tool")
        _evidence(event.evidence, sources, primary=True)


def _digest(file: DigestFile, sources: set[str]) -> None:
    weights = file.weights_pct.model_dump()
    require(math.isclose(math.fsum(weights.values()), 100), "digest weights must total 100")
    require(len(file.items) <= file.daily_limit, "daily limit exceeded")
    unique((row.id for row in file.items), "digest items")
    require(
        file.items == sorted(file.items, key=lambda row: (-row.score, row.id)),
        "digest order must follow unrounded scores",
    )
    ids = {row.id for row in file.items}
    for rank, item in enumerate(file.items, 1):
        require(item.rank == rank, "non-contiguous digest ranks")
        expected = math.fsum(
            value * weights[key] / 100 for key, value in item.scores.model_dump().items()
        )
        require(math.isclose(expected, item.score, rel_tol=1e-12), "invalid weighted score")
        _evidence(item.evidence, sources, primary=True)
        if item.related:
            require(
                (item.related.cohort_id is not None) == (item.module == "benchmarks"),
                "invalid digest cohort reference",
            )
        if item.evolution:
            evolution = item.evolution
            recent = evolution.recent_milestones
            require(len(recent) <= 5, "too many recent milestones")
            require(evolution.history_count >= 1 + len(recent), "invalid milestone count")
            require(evolution.previous == (recent[0] if recent else None),
                    "previous milestone must match the most recent milestone")
            dates = [file.snapshot_date, *(row.date for row in recent)]
            require(all(a > b for a, b in zip(dates, dates[1:], strict=False)),
                    "milestone dates must be strictly decreasing")
    unique((row.id for row in file.alerts), "alerts")
    unique((row.kind for row in file.alerts), "alert kinds")
    for alert in file.alerts:
        require(alert.digest_item_id in ids, "alert references unselected item")
        _evidence(alert.evidence, sources, primary=True)


_CHECKS = dict(zip(MODULES, (_benchmark, _extensions, _ecosystem, _digest), strict=True))


SnapshotCache = dict[tuple[str, str, frozenset[str]], Snapshot]


def _referenced_snapshot(
    read: Callable[[str], bytes],
    entry: DomainEntry,
    default: str,
    name: str,
    reference: ModuleFile,
    sources: set[str],
    *,
    verify_alias: bool,
    snapshot_cache: SnapshotCache | None = None,
) -> Snapshot:
    day = day_key(reference.generated_at, entry.timezone)
    path = snapshot_path(entry.domain, day, reference.snapshot_id, name)
    require(reference.path == path, "module must reference its own immutable snapshot path")
    cache_key = (path, entry.timezone, frozenset(sources))
    if snapshot_cache is not None and cache_key in snapshot_cache and not verify_alias:
        snapshot = snapshot_cache[cache_key]
    else:
        original = read(path)
        if verify_alias:
            require(
                original == read(alias_path(entry.domain, default, name)), "latest alias differs"
            )
        if snapshot_cache is not None and cache_key in snapshot_cache:
            snapshot = snapshot_cache[cache_key]
        else:
            snapshot = read_snapshot(read_json(original), path, entry.timezone, sources)
            if snapshot_cache is not None:
                snapshot_cache[cache_key] = snapshot
    require(
        snapshot.generated_at == reference.generated_at,
        "module identity does not match manifest",
    )
    return snapshot


def _related(snapshots: dict[str, Snapshot]) -> None:
    digest = snapshots.get("digest")
    if digest is None:
        return
    for item in digest.items:
        if item.related is None:
            continue
        other = snapshots.get(item.module)
        if other is None or other.snapshot_id != item.related.snapshot_id:
            # Old digest evidence remains usable while a target module moves independently.
            continue
        if item.module == "benchmarks":
            candidates = (
                run.subject_id
                for cohort in other.cohorts
                if cohort.id == item.related.cohort_id
                for run in cohort.runs
            )
        elif item.module == "extensions":
            candidates = (row.id for row in other.extensions)
        else:
            candidates = (row.id for row in other.events)
        require(item.related.record_id in candidates, "invalid digest record reference")


def check_archive(
    read: Callable[[str], bytes],
    *,
    verify_aliases: bool = True,
    manifest_path: str = "manifest.json",
    snapshot_cache: SnapshotCache | None = None,
) -> Manifest:
    with validation_pass():
        manifest = model(Manifest, read_json(read(manifest_path)))
        unique((entry.domain for entry in manifest.domains), "domains")
        require(
            manifest.default_domain in {entry.domain for entry in manifest.domains},
            "manifest default domain is absent",
        )
        for entry in manifest.domains:
            day_key(manifest.generated_at, entry.timezone)
            unique((row.source_id for row in entry.source_health), "sources")
            sources = {row.source_id for row in entry.source_health}
            require(
                set(entry.modules) == set(MODULES), "manifest must describe all four modules"
            )
            snapshots = {}
            for name, ref in entry.modules.items():
                unique(ref.source_ids, "module sources")
                require(set(ref.source_ids) <= sources, "unknown module source")
                if ref.path is None:
                    continue
                require(
                    datetime.fromisoformat(ref.generated_at)
                    <= datetime.fromisoformat(manifest.generated_at),
                    "future module",
                )
                snapshots[name] = _referenced_snapshot(
                    read,
                    entry,
                    manifest.default_domain,
                    name,
                    ref,
                    sources,
                    verify_alias=verify_aliases,
                    snapshot_cache=snapshot_cache,
                )
            _related(snapshots)
            active = [ref for ref in entry.modules.values() if ref.status in {"fresh", "partial"}]
            require(
                len({(ref.snapshot_id, ref.generated_at) for ref in active}) <= 1,
                "current modules must share one batch identity",
            )
        return manifest


def check_daily_archive(
    read: Callable[[str], bytes],
    path: str,
    *,
    snapshot_cache: SnapshotCache | None = None,
) -> Manifest:
    manifest = check_archive(
        read, verify_aliases=False, manifest_path=path, snapshot_cache=snapshot_cache
    )
    entry = manifest.domains[0]
    require(
        len(manifest.domains) == 1
        and manifest.default_domain == entry.domain
        and archive_path(entry.domain, day_key(manifest.generated_at, entry.timezone)) == path,
        "archive domain or date does not match its path",
    )
    return manifest


def read_snapshot(data: dict, path: str, timezone: str, sources: set[str]) -> Snapshot:
    """Check an immutable module when its original manifest is unavailable."""
    name = PurePosixPath(path).stem
    snapshot = model(_TYPES[name], data)
    day = day_key(snapshot.generated_at, timezone)
    require(
        path == snapshot_path(snapshot.domain, day, snapshot.snapshot_id, name)
        and snapshot.snapshot_date == day,
        "module identity does not match archive path",
    )
    _CHECKS[name](snapshot, sources)
    return snapshot


def check_markdown(data: bytes) -> None:
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        raise PublishError("invalid UTF-8 Markdown") from None
    check_public(text)
    require(
        all(public_url(a or b) for a, b in _MARKDOWN_LINK.findall(text)), "non-public Markdown link"
    )


def read_file(root: Path, path: str) -> bytes:
    try:
        return target(root, path).read_bytes()
    except OSError:
        raise PublishError("a referenced archive file is missing or unreadable") from None
