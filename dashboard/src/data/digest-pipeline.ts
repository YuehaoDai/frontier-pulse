import type { Digest } from "./module-schemas.ts";

export function digestPipeline(digest: Digest) {
  const { schema_version, domain, snapshot_id, snapshot_date, generated_at, decision_stats: stats } = digest;
  const mode = digest.analysis_mode ?? digest.mode ?? null;
  const jevStatus = (stats?.evaluated || mode === "jev_stage1" || mode === "jev_plus_llm") ? "ready"
    : stats?.fallback ? "fallback" : mode ? "not_run" : "not_reported";
  const stageTwoStatus = (mode === "jev_plus_llm" || mode === "llm_two_stage") ? "completed"
    : digest.llm_model ? "fallback" : mode ? "not_run" : "not_reported";
  const stageTwoEvaluated = stats?.stage2_evaluated ?? (
    stageTwoStatus === "not_run" || stageTwoStatus === "fallback" ? 0
      : mode === "jev_plus_llm" ? stats?.stage2_candidates ?? null : null);
  return {
    schema_version, domain, snapshot_id, snapshot_date, generated_at, mode,
    jev: { status: jevStatus, model: digest.model ?? null,
      evaluated: stats?.evaluated ?? (jevStatus === "not_run" ? 0 : null),
      fallback: stats?.fallback ?? null, irrelevant: stats?.irrelevant ?? null,
      injection_blocked: stats?.injection_blocked ?? null },
    stage_two: { status: stageTwoStatus, model: digest.llm_model ?? null,
      candidates: stats?.stage2_candidates ?? null, evaluated: stageTwoEvaluated },
  } as const;
}
