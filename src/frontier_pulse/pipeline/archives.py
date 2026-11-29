"""Reconstruct missing daily manifests from published immutable snapshots."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from ..public_data import json_bytes, utc_time
from ..publication.schema import MODULES, DigestFile, DomainEntry, Snapshot
from ..publication.validate import (
    PublishError,
    archive_path,
    check_daily_archive,
    read_file,
    read_json,
    read_snapshot,
    target,
)

MODE_PRIORITY = {
    "jev_plus_llm": 4,
    "llm_two_stage": 3,
    "jev_stage1": 2,
    "rules_only": 1,
    "deterministic_fallback": 0,
}
_GAP = {"code": "no_snapshot", "message": "该批次未找到有效的模块快照。"}
_UNKNOWN = {"code": "incomplete", "message": "历史信源状态未随快照保存。"}


def daily_manifest(domain: str, stamp: str, entry: dict) -> bytes:
    return json_bytes(
        {
            "schema_version": 1,
            "generated_at": stamp,
            "default_domain": domain,
            "domains": [entry],
        }
    )


def archive_paths(root: Path, domain: str) -> set[str]:
    base = target(root, f"archives/{domain}")
    return (
        {
            archive_path(domain, path.name)
            for path in base.iterdir()
            if path.is_dir() or path.is_symlink()
        }
        if base.is_dir()
        else set()
    )


def _source_records(value: object):
    if isinstance(value, dict):
        if isinstance(value.get("source_id"), str):
            yield value
        for child in value.values():
            yield from _source_records(child)
    elif isinstance(value, list):
        for child in value:
            yield from _source_records(child)


@dataclass(frozen=True)
class _ArchivedModule:
    file: Snapshot
    path: str
    source_ids: set[str]
    evidence: dict[str, dict]

    @property
    def time(self) -> datetime:
        return datetime.fromisoformat(self.file.generated_at)


def _load_module(root: Path, path: str, timezone: str) -> _ArchivedModule | None:
    try:
        raw = read_json(read_file(root, path))
        records = list(_source_records(raw))
        sources = {row["source_id"] for row in records}
        file = read_snapshot(raw, path, timezone, sources)
    except PublishError:
        return None
    evidence = {}
    for row in records:
        if {"source_url", "observed_at", "kind"} <= row.keys():
            source = row["source_id"]
            if source not in evidence or row["observed_at"] > evidence[source]["observed_at"]:
                evidence[source] = row
    return _ArchivedModule(file, path, sources, evidence)


def _snapshot_days(root: Path, domain: str, before: str) -> list[Path]:
    base = target(root, f"snapshots/{domain}")
    if not base.is_dir():
        return []
    days = []
    for path in sorted(base.iterdir()):
        try:
            is_date = date.fromisoformat(path.name).isoformat() == path.name
        except ValueError:
            continue
        if is_date and path.name < before and path.is_dir():
            days.append(path)
    return days


def _descriptor(
    selected: _ArchivedModule | None,
    reference,
    digest: _ArchivedModule,
) -> dict:
    if selected is None:
        return dict(
            status="unavailable",
            path=None,
            snapshot_id=None,
            generated_at=None,
            stale_after=None,
            source_ids=[],
            issue=_GAP,
        )
    same_batch = (selected.file.snapshot_id, selected.time) == (
        digest.file.snapshot_id,
        digest.time,
    )
    if reference is not None and reference.path == selected.path:
        result = reference.model_dump()
        result["source_ids"] = sorted(selected.source_ids | set(reference.source_ids))
    else:
        result = dict(
            status="partial",
            path=selected.path,
            snapshot_id=selected.file.snapshot_id,
            generated_at=selected.file.generated_at,
            stale_after=utc_time(selected.time + timedelta(hours=26)),
            source_ids=sorted(selected.source_ids),
            issue=_UNKNOWN,
        )
    if not same_batch:
        result.update(status="stale", issue=_GAP)
    elif result["status"] == "stale":
        result.update(status="partial", issue=_UNKNOWN)
    return result


def _health(
    source_ids: set[str], selected: list[_ArchivedModule], prior: DomainEntry | None, at: datetime
) -> list[dict]:
    known = {row.source_id: row for row in prior.source_health} if prior else {}
    result = []
    for source in sorted(source_ids):
        old = known.get(source)
        if old and old.attempted_at and datetime.fromisoformat(old.attempted_at) <= at:
            result.append(old.model_dump())
            continue
        proofs = [row.evidence[source] for row in selected if source in row.evidence]
        if not old and not proofs:
            raise PublishError("historical source has no public evidence or descriptor")
        proof = (
            max(proofs, key=lambda row: datetime.fromisoformat(row["observed_at"]))
            if proofs
            else None
        )
        observed = proof["observed_at"] if proof else None
        result.append(
            dict(
                source_id=source,
                label=old.label if old else source,
                source_url=old.source_url if old else proof["source_url"],
                cadence=old.cadence if old else "daily",
                status="degraded" if observed else "not_run",
                attempted_at=observed,
                last_success_at=None,
                next_due_at=None,
                issue=_UNKNOWN if observed else None,
            )
        )
    return result


def _backfill_missing_archives(
    root: Path,
    domain: str,
    day: str,
    timezone: str,
    taxonomy_version: int,
    prior: DomainEntry | None,
) -> dict[str, bytes]:
    days = _snapshot_days(root, domain, day)
    missing = {
        path.name for path in days if not target(root, archive_path(domain, path.name)).exists()
    }
    if not missing:
        return {}
    archive = {}
    latest: dict[str, _ArchivedModule] = {}
    for directory in days:
        batches = {name: [] for name in MODULES}
        for batch in sorted(directory.glob("pulse-*")):
            for name in MODULES:
                path = f"{batch.relative_to(root).as_posix()}/{name}.json"
                if row := _load_module(root, path, timezone):
                    batches[name].append(row)
        if directory.name in missing:
            path = archive_path(domain, directory.name)
            digests = sorted(
                (
                    row
                    for row in batches["digest"]
                    if isinstance(row.file, DigestFile) and row.file.items
                ),
                key=lambda row: (
                    len(row.file.items),
                    MODE_PRIORITY.get(row.file.analysis_mode, 0),
                    row.time,
                    row.file.snapshot_id,
                ),
                reverse=True,
            )
            for digest in digests:
                selected = {"digest": digest}
                for name in MODULES[:-1]:
                    eligible = [row for row in batches[name] if row.time <= digest.time]
                    if eligible:
                        selected[name] = max(
                            eligible,
                            key=lambda row: (
                                row.file.snapshot_id == digest.file.snapshot_id,
                                row.time,
                                row.file.snapshot_id,
                            ),
                        )
                    elif name in latest:
                        selected[name] = latest[name]
                modules = {
                    name: _descriptor(
                        selected.get(name), prior.modules[name] if prior else None, digest
                    )
                    for name in MODULES
                }
                try:
                    health = _health(
                        {source for ref in modules.values() for source in ref["source_ids"]},
                        list(selected.values()),
                        prior,
                        digest.time,
                    )
                    data = daily_manifest(
                        domain,
                        digest.file.generated_at,
                        {
                            "domain": domain,
                            "timezone": timezone,
                            "taxonomy_version": taxonomy_version,
                            "label": prior.label if prior else "AI" if domain == "ai" else domain,
                            "source_health": health,
                            "modules": modules,
                        },
                    )
                    files = {path: data}
                    check_daily_archive(
                        lambda name, files=files: (
                            files[name] if name in files else read_file(root, name)
                        ),
                        path,
                    )
                except PublishError:
                    continue
                archive[path] = data
                break
        for name in MODULES[:-1]:
            if batches[name]:
                latest[name] = max(batches[name], key=lambda row: (row.time, row.file.snapshot_id))
    return archive
