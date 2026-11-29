"""Build digest candidates whose claims are supported by comparable source observations."""

from datetime import datetime, timedelta

from ..config.models import UNCATEGORIZED
from ..public_data import stable_id
from ..publication.schema import Evidence, Related
from .digest import AlertProposal, Candidate
from .ecosystem import merge_evidence
from .editorial import is_release_noise, release_tag


def _primary(evidence: list[dict]) -> bool:
    return any(row["kind"] == "primary" for row in evidence)


def _proofs(*evidence: list[dict]) -> tuple[Evidence, ...]:
    rows = [Evidence.model_validate(item) for group in evidence for item in group]
    return tuple(Evidence.model_validate(item) for item in merge_evidence(rows))


def _benchmark_name(run: dict) -> str:
    return run.get("display_name") or " × ".join(
        run[key]["name"] for key in ("model", "harness") if run[key]
    )


def benchmark_leader(cohort: dict) -> dict | None:
    sign = 1 if cohort["metric"]["better"] == "higher" else -1
    eligible = [run for run in cohort["runs"] if run["score"] is not None]
    ranked = sorted(eligible, key=lambda run: -sign * run["score"])
    if ranked and (len(ranked) == 1 or ranked[0]["score"] != ranked[1]["score"]):
        return ranked[0]
    return None


def _candidate(module, identifier, title, summary, proofs, kind, *, cohort_id=None, **traits):
    return Candidate(
        id=stable_id("digest-item", module, identifier, cohort_id),
        module=module,
        title=title,
        summary=summary,
        evidence=proofs,
        change=kind,
        related=Related(snapshot_id="current", record_id=identifier, cohort_id=cohort_id),
        **traits,
    )


def _benchmark_alert(current, older, cohort, kind, summary):
    title = f"{_benchmark_name(current)} · {'新榜首' if kind == 'new_leader' else '性价比突破'}"
    proof = _proofs(current["evidence"], older["evidence"])
    candidate = _candidate(
        "benchmarks",
        current["subject_id"],
        title,
        summary,
        proof,
        kind,
        cohort_id=cohort["id"],
        measured=True,
    )
    label = cohort.get("label") or f"{cohort['benchmark']['name']} {cohort['benchmark']['version']}"
    baseline = f"{label} · 前次观测 {older['evidence'][0]['observed_at']}"
    return candidate, AlertProposal(
        kind=kind,
        candidate_id=candidate.id,
        baseline=baseline,
        title=title,
        summary=summary,
        evidence=proof,
    )


def _pareto(cohort: dict, *, primary_only: bool = False) -> list[dict]:
    runs = [
        row
        for row in cohort["runs"]
        if row["score"] is not None
        and row["cost"] is not None
        and (not primary_only or _primary(row["evidence"]))
    ]
    sign = 1 if cohort["metric"]["better"] == "higher" else -1
    return [row for row in runs if not any(_dominates(other, row, sign) for other in runs)]


def _dominates(a: dict, b: dict, sign: int) -> bool:
    return (
        a["cost"] <= b["cost"]
        and sign * a["score"] >= sign * b["score"]
        and (a["cost"] < b["cost"] or sign * a["score"] > sign * b["score"])
    )


def _benchmark_candidates(current, previous, current_sources) -> tuple[list, list]:
    candidates, alerts = [], []
    previous_cohorts = {cohort["id"]: cohort for cohort in previous["cohorts"]}
    first_observations = set()
    for cohort in sorted(current["cohorts"], key=lambda row: (-len(row["runs"]), row["id"])):
        source = cohort["benchmark"]["id"]
        if source not in current_sources:
            continue
        old = previous_cohorts.get(cohort["id"])
        leader, old_leader = benchmark_leader(cohort), benchmark_leader(old) if old else None
        if leader and _primary(leader["evidence"]):
            score = f"{leader['score']:g}"
            label = cohort["benchmark"]["name"]
            if (
                old_leader
                and old_leader["subject_id"] != leader["subject_id"]
                and _primary(old_leader["evidence"])
            ):
                summary = (
                    f"{label} 同口径榜首由 {_benchmark_name(old_leader)} 变为 "
                    f"{_benchmark_name(leader)}（{score}）。"
                )
                item, alert = _benchmark_alert(leader, old_leader, cohort, "new_leader", summary)
                candidates.append(item)
                alerts.append(alert)
            elif old is None and source not in first_observations:
                first_observations.add(source)
                candidates.append(
                    _candidate(
                        "benchmarks",
                        leader["subject_id"],
                        f"{_benchmark_name(leader)} · {label}",
                        f"{label} {cohort['benchmark']['version']} 的独立最高得分为 {score}。",
                        _proofs(leader["evidence"]),
                        "observation",
                        cohort_id=cohort["id"],
                        measured=True,
                    )
                )
        if not old or not cohort["cost_basis"]:
            continue
        sign = 1 if cohort["metric"]["better"] == "higher" else -1
        front = _pareto(old)
        for run in _pareto(cohort, primary_only=True):
            if any(
                _dominates(other, run, sign)
                or (other["cost"], other["score"]) == (run["cost"], run["score"])
                for other in front
            ):
                continue
            improved = next(
                (
                    other
                    for other in front
                    if _primary(other["evidence"]) and _dominates(run, other, sign)
                ),
                None,
            )
            if improved:
                summary = (
                    f"{cohort['benchmark']['name']} 同口径得分 {improved['score']:g} → "
                    f"{run['score']:g}，任务成本 USD {improved['cost']:g} → {run['cost']:g}。"
                )
                item, alert = _benchmark_alert(run, improved, cohort, "value_breakthrough", summary)
                candidates.insert(0, item)
                alerts.append(alert)
    return candidates, alerts


def _extension_candidates(extensions, current_sources) -> tuple[list, list]:
    items = {row["id"]: row for row in extensions["extensions"]}
    candidates, alerts = [], []
    for group in extensions["ranking_groups"]:
        if (
            group["kind"] != "rising"
            or group["source_id"] not in current_sources
            or not group["entries"]
            or group["entries"][0]["value"] <= 0
        ):
            continue
        top = group["entries"][0]
        row = items[top["extension_id"]]
        if row["security"]["status"] == "blocked":
            continue
        source = group["source_id"]
        measurement = [
            {**ev, "kind": "primary"} for ev in row["evidence"] if ev["source_id"] == source
        ]
        if not measurement:
            continue
        units = {"installs": "安装", "stars": "星标", "downloads": "下载"}[group["metric"]]
        title = f"{row['name']} · 本周黑马"
        summary = f"该目录七天内记录 {top['value']} 次{units}净增。"
        evidence = _proofs(measurement, row["evidence"])
        candidate = _candidate(
            "extensions",
            row["id"],
            title,
            summary,
            evidence,
            "rising_extension",
            measured=True,
            audited=row["security"]["status"] == "reviewed",
        )
        candidates.append(candidate)
        alerts.append(
            AlertProposal(
                kind="rising_extension",
                candidate_id=candidate.id,
                title=title,
                summary=summary,
                baseline=f"{group['scope']} · {group['window_start']} 至 {group['observed_at']}",
                evidence=evidence,
            )
        )
    return candidates, alerts


def fallback_snapshot_candidates(
    contents: dict[str, dict],
    current_sources: set[str],
    at: datetime,
) -> list[Candidate]:
    """Keep the daily briefing populated on same-day re-runs when no unseen delta arrived."""
    candidates: list[Candidate] = []
    seen_sources: set[str] = set()
    for cohort in sorted(
        contents["benchmarks"]["cohorts"],
        key=lambda row: (-len(row["runs"]), row["id"]),
    ):
        source = cohort["benchmark"]["id"]
        if source in seen_sources or (current_sources and source not in current_sources):
            continue
        leader = benchmark_leader(cohort)
        if not leader or not _primary(leader["evidence"]):
            continue
        seen_sources.add(source)
        score = f"{leader['score']:g}"
        label = cohort["benchmark"]["name"]
        candidates.append(
            _candidate(
                "benchmarks",
                leader["subject_id"],
                f"{_benchmark_name(leader)} · {label}",
                f"{label} {cohort['benchmark']['version']} 的独立最高得分为 {score}。",
                _proofs(leader["evidence"]),
                "observation",
                cohort_id=cohort["id"],
                measured=True,
            )
        )

    candidates.extend(_ecosystem_candidates(
        contents["ecosystem"], set(), current_sources or None, at,
    ))

    items = {row["id"]: row for row in contents["extensions"]["extensions"]}
    seen_ext: set[str] = set()
    for group in contents["extensions"]["ranking_groups"]:
        if group["kind"] != "established" or not group["entries"]:
            continue
        units = {"installs": "安装", "stars": "星标", "downloads": "下载"}.get(
            group["metric"],
            group["metric"],
        )
        for top in group["entries"][:2]:
            row = items.get(top["extension_id"])
            if not row or row["id"] in seen_ext or row["security"]["status"] == "blocked":
                continue
            measurement = [
                {**proof, "kind": "primary"} for proof in row["evidence"]
                if proof["source_id"] == group["source_id"]
                and proof["observed_at"] == group["observed_at"]
            ]
            if not measurement:
                continue
            seen_ext.add(row["id"])
            candidates.append(
                _candidate(
                    "extensions",
                    row["id"],
                    f"{row['name']} · {group['label']}",
                    f"{group['scope']}排名第 {top['rank']}，累计 {top['value']:,} 次{units}。",
                    _proofs(measurement, row["evidence"]),
                    "observation",
                    measured=True,
                    audited=row["security"]["status"] == "reviewed",
                )
            )
    return candidates


def _ecosystem_candidates(eco, previous_event_ids, current_sources, at) -> list[Candidate]:
    candidates = []
    tool_by_id = {row["id"]: row for row in eco["tools"]}
    for event in eco["events"]:
        if event["id"] in previous_event_ids:
            continue
        highlights = tuple(event.get("highlights") or ())
        tag = next((tag for proof in event["evidence"] if proof["kind"] == "primary"
                    and (tag := release_tag(proof["source_url"]))), None)
        if is_release_noise(
            event["title"], event["summary"], event.get("version") or tag, highlights,
            release=event["kind"] == "release" or tag is not None,
        ):
            continue
        if not any(
            proof["kind"] == "primary"
            and (current_sources is None or proof["source_id"] in current_sources)
            and at - timedelta(days=7)
            <= datetime.fromisoformat(proof["published_at"] or proof["observed_at"]) <= at
            for proof in event["evidence"]
        ):
            continue
        tool = tool_by_id[event["tool_id"]]
        category = event.get("category_id") or tool["category_id"]
        candidates.append(
            _candidate(
                "ecosystem",
                event["id"],
                event["title"],
                event["summary"],
                _proofs(event["evidence"]),
                event["kind"],
                categorized=category != UNCATEGORIZED,
                category_id=category,
                version=event.get("version"),
                highlights=highlights,
            )
        )
    return candidates


def build_candidates(
    contents: dict[str, dict],
    previous_benchmarks: dict,
    previous_event_ids: set[str],
    current_sources: set[str],
    at: datetime,
    *,
    fallback: bool = True,
) -> tuple[list[Candidate], list[AlertProposal]]:
    candidates, alerts = _benchmark_candidates(
        contents["benchmarks"], previous_benchmarks, current_sources,
    )
    new_items, new_alerts = _extension_candidates(contents["extensions"], current_sources)
    candidates.extend(new_items)
    alerts.extend(new_alerts)
    candidates.extend(_ecosystem_candidates(contents["ecosystem"], previous_event_ids,
                                            current_sources, at))
    if not candidates and fallback:
        candidates = fallback_snapshot_candidates(contents, current_sources, at)
    return candidates, alerts
