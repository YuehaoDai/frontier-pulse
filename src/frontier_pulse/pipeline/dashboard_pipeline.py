"""Derive batch telemetry from the digest that was actually published."""

from ..publication.schema import DigestFile

STAGE2_COMPLETED = frozenset({"jev_plus_llm", "llm_two_stage"})


def build_pipeline(digest: DigestFile) -> dict:
    mode, stats = digest.analysis_mode, digest.decision_stats
    if (stats and stats.evaluated) or mode in {"jev_stage1", "jev_plus_llm"}:
        jev_status = "ready"
    elif stats and stats.fallback:
        jev_status = "fallback"
    else:
        jev_status = "not_run" if mode else "not_reported"

    if mode in STAGE2_COMPLETED:
        stage2_status = "completed"
    elif digest.llm_model:
        stage2_status = "fallback"
    else:
        stage2_status = "not_run" if mode else "not_reported"
    stage2_evaluated = stats.stage2_evaluated if stats else None
    if stage2_evaluated is None and stage2_status in {"not_run", "fallback"}:
        stage2_evaluated = 0
    elif stage2_evaluated is None and mode == "jev_plus_llm" and stats:
        stage2_evaluated = stats.stage2_candidates

    return {
        **digest.model_dump(include={
            "schema_version", "domain", "snapshot_id", "snapshot_date", "generated_at",
        }),
        "mode": mode,
        "jev": {
            "status": jev_status,
            "model": digest.model,
            "evaluated": stats.evaluated if stats else 0 if jev_status == "not_run" else None,
            "fallback": stats.fallback if stats else None,
            "irrelevant": stats.irrelevant if stats else None,
            "injection_blocked": stats.injection_blocked if stats else None,
        },
        "stage_two": {
            "status": stage2_status,
            "model": digest.llm_model,
            "candidates": stats.stage2_candidates if stats else None,
            "evaluated": stage2_evaluated,
        },
    }
