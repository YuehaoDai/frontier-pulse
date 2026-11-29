"""Resolve daily selections to stable subjects and link their published milestones."""

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from ..collectors.ecosystem.discovery import repository_slug
from ..public_data import clean_text
from ..publication.schema import (
    AlertKind,
    DigestEvolution,
    DigestFile,
    DigestItem,
    DigestMilestoneRef,
    Manifest,
)
from ..publication.validate import model, read_file, read_json, snapshot_path
from .archives import archive_paths
from .digest import Candidate, deterministic_delta_note
from .digest_candidates import benchmark_leader
from .editorial import is_editorial_noise, is_release_noise, patch_number, release_tag

_REPO_LABELS = {
    "openai/codex": "OpenAI Codex",
    "anthropics/claude-code": "Claude Code",
    "anomalyco/opencode": "OpenCode",
}
_PRODUCTS = [
    (r"\bchatgpt\b", "product.chatgpt", "ChatGPT"),
    (r"\bclaude[- ]code\b", "repo.anthropics-claude-code", "Claude Code"),
    (r"\bcodex\b", "repo.openai-codex", "OpenAI Codex"),
    (r"\bclaude\b", "product.claude", "Claude"),
    (r"\bgpt(?=\b|\d)", "product.openai-gpt", "OpenAI GPT"),
    (r"\bgemini\b", "product.gemini", "Gemini"),
    (r"\bcursor\b", "product.cursor", "Cursor"),
    (r"\bmcp\b|\bmodel context protocol\b", "product.mcp", "MCP"),
]
_OFFICIAL_HOSTS = {"openai.com", "anthropic.com", "deepmind.google", "blog.google", "cursor.com"}
_STAGE_LABELS = {
    "debut": "首次入榜",
    "major_release": "重大版本",
    "capability_update": "能力演进",
    "breakthrough": "榜首突破",
    "milestone": "持续演进",
}
_ALERT_TITLES: dict[str, AlertKind] = {
    " · 新榜首": "new_leader",
    " · 性价比突破": "value_breakthrough",
    " · 本周黑马": "rising_extension",
}

type _Item = Candidate | DigestItem
type MetricSignature = tuple[str, ...]


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9_.-]+", "-", value.casefold()).strip("-.")


def _primary_urls(item: _Item) -> list[str]:
    return [row.source_url for row in item.evidence if row.kind == "primary"]


def _event(item: _Item, content: dict) -> dict:
    if item.related:
        return next(
            (row for row in content.get("events", []) if row["id"] == item.related.record_id), {}
        )
    return {}


def _cohort(item: _Item, content: dict) -> dict:
    if item.related:
        return next(
            (row for row in content.get("cohorts", []) if row["id"] == item.related.cohort_id), {}
        )
    return {}


def resolve_subject(item: _Item, content: dict) -> tuple[str, str]:
    source = next(proof.source_id for proof in item.evidence if proof.kind == "primary")
    if item.module == "benchmarks":
        benchmark = _cohort(item, content).get("benchmark")
        return (
            (f"bench.{benchmark['id']}", benchmark["name"])
            if benchmark
            else (
                f"bench.{source}",
                item.title.rsplit(" · ", 1)[-1],
            )
        )
    if item.module == "extensions":
        identifier = item.related.record_id if item.related else item.id
        extension = next(
            (row for row in content.get("extensions", []) if row["id"] == identifier), None
        )
        return f"ext.{identifier}", extension["name"] if extension else item.title.split(" · ")[0]

    event = _event(item, content)
    tool = next((row for row in content.get("tools", []) if row["id"] == event.get("tool_id")), {})
    urls = _primary_urls(item)
    repos = [repo for url in urls if (repo := repository_slug(url))]
    if tool.get("repository") or repos:
        repo = tool.get("repository") or repos[0]
        name = _REPO_LABELS.get(repo.casefold()) or tool.get("name") or repo
        return f"repo.{_slug(repo)}", name
    for url in urls:
        parts = urlsplit(url)
        if (
            source.endswith("_sitemap")
            or (parts.hostname or "").removeprefix("www.") in _OFFICIAL_HOSTS
        ):
            for text in (item.title, parts.path.replace("_", "-")):
                for pattern, key, label in _PRODUCTS:
                    if re.search(pattern, text, re.I):
                        return key, label
    if tool and not source.endswith("_sitemap"):
        return f"tool.{tool['id']}", tool["name"]
    return f"publisher.{source}", (urlsplit(urls[0]).hostname or source).removeprefix("www.")


def low_value_ecosystem(item: _Item, content: dict) -> bool:
    if item.module != "ecosystem":
        return False
    event = _event(item, content)
    title, summary = event.get("title", item.title), event.get("summary", item.summary)
    tag = next((tag for url in _primary_urls(item) if (tag := release_tag(url))), None)
    return is_editorial_noise(title, summary) or is_release_noise(
        title,
        summary,
        event.get("version") or tag,
        event.get("highlights") or (),
        release=event.get("kind") == "release" or tag is not None,
    )


def metric_signature(item: _Item, content: dict) -> MetricSignature | None:
    if item.related is None:
        return None
    record = item.related.record_id
    if item.module == "benchmarks":
        cohort = _cohort(item, content)
        run = benchmark_leader(cohort) if cohort else None
        if run and run["subject_id"] == record:
            return "benchmarks", cohort["id"], record, float(run["score"]).hex()
    if item.module == "extensions":
        measurements = {
            (ev.source_id, ev.observed_at) for ev in item.evidence if ev.kind == "primary"
        }
        for group in content.get("ranking_groups", []):
            if (
                group["kind"] != "established"
                or (group["source_id"], group["observed_at"]) not in measurements
                or not item.title.endswith(f" · {group['label']}")
            ):
                continue
            row = next(
                (entry for entry in group["entries"][:2] if entry["extension_id"] == record),
                None,
            )
            if row:
                return "extensions", group["id"], record, str(row["rank"]), str(row["value"])
    return None


def _event_key(item: _Item) -> str:
    # A release or official article keeps the same item ID across daily batches.
    return item.related.record_id if item.related else item.id


@dataclass
class DigestHistory:
    recent_metrics: set[MetricSignature] = field(default_factory=set)
    metrics: set[MetricSignature] = field(default_factory=set)
    events: set[str] = field(default_factory=set)
    milestones: dict[str, list[DigestMilestoneRef]] = field(default_factory=dict)

    def repeated(self, item: _Item, content: dict) -> bool:
        if item.module == "ecosystem":
            return _event_key(item) in self.events
        if not isinstance(item, Candidate) or item.change == "observation":
            return metric_signature(item, content) in self.recent_metrics
        return False

    def attach(self, candidate: Candidate, content: dict) -> Candidate:
        evolution = self._evolution(candidate, content, candidate.change, candidate.version)
        return candidate.model_copy(update={"evolution": evolution}) if evolution else candidate

    def attach_item(
        self, item: DigestItem, content: dict, *, alert: AlertKind | None = None,
    ) -> DigestItem:
        """Restore history for a preserved item using its archived module content."""
        if item.evolution is not None:
            return item
        event = _event(item, content) if item.module == "ecosystem" else {}
        tag = next((tag for url in _primary_urls(item) if (tag := release_tag(url))), None)
        legacy_alert = next(
            (kind for suffix, kind in _ALERT_TITLES.items() if item.title.endswith(suffix)), None
        )
        change = alert or legacy_alert or event.get("kind") or ("release" if tag else "observation")
        evolution = self._evolution(item, content, change, event.get("version") or tag)
        if evolution is None:
            return item
        if previous := evolution.previous:
            evolution = evolution.model_copy(update={
                "delta_note": deterministic_delta_note(previous, item.summary),
            })
        return item.model_copy(update={"evolution": evolution})

    def _evolution(
        self, item: _Item, content: dict, change: str, version: str | None,
    ) -> DigestEvolution | None:
        if not _primary_urls(item):
            return None
        if change == "observation" and metric_signature(item, content) in self.metrics:
            return None
        key, label = resolve_subject(item, content)
        prior = self.milestones.get(key, [])
        stage = "milestone"
        if change in {"new_leader", "value_breakthrough"}:
            stage = "breakthrough"
        elif change == "release" and patch_number(version or item.title) == 0:
            stage = "major_release"
        elif not prior:
            stage = "debut"
        elif change in {"capability", "compatibility", "release", "security"}:
            stage = "capability_update"
        return DigestEvolution(
            subject_key=key,
            subject_label=clean_text(label) or key,
            stage=stage,
            stage_label=_STAGE_LABELS[stage],
            previous=prior[0] if prior else None,
            history_count=1 + len(prior),
            recent_milestones=prior[:5],
        )


def load_history(root: Path, overlay: dict[str, bytes], domain: str, day: str) -> DigestHistory:
    """Use the selected archived digests, including ones staged in the same publication."""
    cutoff = (date.fromisoformat(day) - timedelta(days=7)).isoformat()
    paths = archive_paths(root, domain) | {
        path for path in overlay if path.startswith(f"archives/{domain}/")
    }
    history = DigestHistory()
    snapshots = {}
    for path in sorted(paths):
        archived_day = path.split("/")[2]
        if archived_day >= day:
            continue
        manifest = model(
            Manifest, read_json(overlay[path] if path in overlay else read_file(root, path))
        )
        refs = manifest.domains[0].modules
        if refs["digest"].path is None:
            continue
        digest = model(DigestFile, read_json(read_file(root, refs["digest"].path)))
        if digest.snapshot_date != archived_day:
            continue  # The same digest can remain stale across multiple archive dates.
        alerts = {alert.digest_item_id for alert in digest.alerts}
        subjects = set()
        for item in digest.items:  # Published order is descending score, with an ID tiebreaker.
            content = related_content(
                root, domain, item, archived_day, refs[item.module].path, snapshots
            )
            if low_value_ecosystem(item, content):
                continue
            signature = metric_signature(item, content)
            if signature and archived_day >= cutoff:
                history.recent_metrics.add(signature)
            if item.module == "ecosystem":
                event = _event_key(item)
                if event in history.events:
                    continue
                history.events.add(event)
            elif item.id not in alerts and not item.title.endswith(tuple(_ALERT_TITLES)):
                if signature is None or signature in history.metrics:
                    continue
            if signature:
                history.metrics.add(signature)
            key, _ = resolve_subject(item, content)
            key = item.evolution.subject_key if item.evolution else key
            if key in subjects:
                continue
            subjects.add(key)
            history.milestones.setdefault(key, []).insert(
                0,
                DigestMilestoneRef(
                    date=archived_day,
                    snapshot_id=digest.snapshot_id,
                    item_id=item.id,
                    title=clean_text(item.title_zh or item.title) or item.id,
                    summary=clean_text(item.summary_zh or item.summary, 180) or item.id,
                    evidence_url=_primary_urls(item)[0],
                ),
            )
    return history


def related_content(
    root: Path, domain: str, item: DigestItem, day: str, reference: str | None, snapshots: dict
) -> dict:
    if item.related is None:
        return {}
    identifier = item.related.snapshot_id
    key = item.module, identifier
    if key not in snapshots:
        expected = snapshot_path(domain, day, identifier, item.module)
        if reference and reference.split("/")[-2] == identifier:
            path = reference
        elif (root / expected).is_file():
            path = expected
        else:
            path = next(
                (
                    row.relative_to(root).as_posix()
                    for row in sorted(
                        root.glob(
                            f"snapshots/{domain}/*/{identifier}/{item.module}.json",
                        )
                    )
                    if row.is_file()
                ),
                None,
            )
        snapshots[key] = read_json(read_file(root, path)) if path else {}
    return snapshots[key]
