"""Structures published under DASHBOARD_DATA_CONTRACT.md, schema version 1."""

import re
from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from ..public_data import public_url

Module = Literal["benchmarks", "extensions", "ecosystem", "digest"]
ContentModule = Literal["benchmarks", "extensions", "ecosystem"]
MODULES = ("benchmarks", "extensions", "ecosystem", "digest")
IssueCode = Literal[
    "upstream_unavailable", "rate_limited", "parse_error", "incomplete", "no_snapshot", "other"
]
EventKind = Literal["release", "capability", "compatibility", "security"]
AlertKind = Literal["new_leader", "value_breakthrough", "rising_extension"]
SourceStatus = Literal["ok", "degraded", "failed", "not_run"]
ModuleStatus = Literal["fresh", "partial", "stale", "unavailable"]
AnalysisMode = Literal[
    "deterministic_fallback", "llm_two_stage", "rules_only", "jev_stage1", "jev_plus_llm"
]
Layer = Literal["model", "model_harness", "harness"]
Id = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]
Domain = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
Nonempty = Annotated[str, StringConstraints(min_length=1)]
Positive = Annotated[int, Field(gt=0)]
Count = Annotated[int, Field(ge=0)]
NonNegative = Annotated[float, Field(ge=0)]
Percent = Annotated[float, Field(ge=0, le=100)]


def _utc(value: str) -> str:
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z", value):
        raise ValueError("expected UTC time with seconds and Z")
    datetime.fromisoformat(value)
    return value


def _date(value: str) -> str:
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("expected YYYY-MM-DD")
    return value


def _public(value: str) -> str:
    if public_url(value) is None:
        raise ValueError("expected a public HTTPS URL")
    return value


UtcTime = Annotated[str, AfterValidator(_utc)]
DateKey = Annotated[str, AfterValidator(_date)]
HttpsUrl = Annotated[str, AfterValidator(_public)]


class Record(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, allow_inf_nan=False, hide_input_in_errors=True
    )


class Evidence(Record):
    source_id: Id
    source_url: HttpsUrl
    observed_at: UtcTime
    published_at: UtcTime | None
    external_id: str | None
    kind: Literal["primary", "discovery"]

    @property
    def key(self) -> tuple[str, str, str | None]:
        return self.source_id, self.source_url, self.external_id


class Issue(Record):
    code: IssueCode
    message: Nonempty


class SourceHealth(Record):
    source_id: Id
    label: Nonempty
    source_url: HttpsUrl
    cadence: Literal["daily", "weekly"]
    status: SourceStatus
    attempted_at: UtcTime | None
    last_success_at: UtcTime | None
    next_due_at: UtcTime | None
    issue: Issue | None

    @model_validator(mode="after")
    def check_status(self) -> Self:
        if (self.status == "not_run") != (self.attempted_at is None):
            raise ValueError("source attempt time must agree with status")
        if (self.issue is not None) != (self.status in {"degraded", "failed"}):
            raise ValueError("source issue must agree with status")
        if self.last_success_at and (
            self.attempted_at is None
            or datetime.fromisoformat(self.last_success_at)
            > datetime.fromisoformat(self.attempted_at)
        ):
            raise ValueError("invalid source success time")
        if self.status == "ok" and self.last_success_at != self.attempted_at:
            raise ValueError("successful attempts must update source success time")
        return self


class ModuleFile(Record):
    status: ModuleStatus
    path: Nonempty | None
    snapshot_id: Id | None
    generated_at: UtcTime | None
    stale_after: UtcTime | None
    source_ids: list[Id]
    issue: Issue | None

    @model_validator(mode="after")
    def check_status(self) -> Self:
        fields = (self.path, self.snapshot_id, self.generated_at, self.stale_after)
        if any((value is None) != (self.status == "unavailable") for value in fields):
            raise ValueError("module reference fields must agree with status")
        if (self.issue is None) != (self.status == "fresh"):
            raise ValueError("module issue must agree with status")
        if (
            self.generated_at
            and self.stale_after
            and (
                datetime.fromisoformat(self.stale_after) < datetime.fromisoformat(self.generated_at)
            )
        ):
            raise ValueError("module expires before it was generated")
        return self


class DomainEntry(Record):
    domain: Domain
    label: Nonempty
    timezone: Nonempty
    taxonomy_version: Positive
    source_health: list[SourceHealth]
    modules: dict[Module, ModuleFile]
    pipeline_path: Nonempty | None = None


class Manifest(Record):
    schema_version: Literal[1]
    generated_at: UtcTime
    default_domain: Domain
    domains: Annotated[list[DomainEntry], Field(min_length=1)]


class Snapshot(Record):
    schema_version: Literal[1]
    domain: Domain
    snapshot_id: Id
    snapshot_date: DateKey
    generated_at: UtcTime


class VersionedEntity(Record):
    id: Id
    name: Nonempty
    version: Nonempty


class TaskSet(Record):
    id: Id
    version: Nonempty
    task_count: Positive | None


class Protocol(Record):
    evaluator_version: Nonempty
    environment_id: Id
    settings_id: Id
    budget_id: Id
    description: Nonempty


class Metric(Record):
    id: Id
    label: Nonempty
    unit: Literal["percentage_points", "points", "seconds"]
    better: Literal["higher", "lower"]
    scale_min: float | None
    scale_max: float | None


class CostBasis(Record):
    unit: Literal[
        "usd_per_task", "usd_per_trial", "usd_per_rollout", "usd_per_pass", "usd_per_1m_tokens"
    ]
    scope: Nonempty
    metering_id: Id
    pricing_at: UtcTime | None
    input_token_share: Annotated[float, Field(ge=0, le=1)] | None


class BenchmarkRun(Record):
    subject_id: Id
    model: VersionedEntity | None
    harness: VersionedEntity | None
    rank: Positive | None
    score: float | None
    cost: NonNegative | None
    started_tasks: Count | None
    runtime_seconds: NonNegative | None
    evidence: Annotated[list[Evidence], Field(min_length=1)]
    display_name: Nonempty | None = None
    effort: Nonempty | None = None
    variant: Nonempty | None = None
    evaluation_set: Nonempty | None = None


class Cohort(Record):
    id: Id
    layer: Layer
    benchmark: VersionedEntity
    task_set: TaskSet
    protocol: Protocol
    fixed_model: VersionedEntity | None
    fixed_harness: VersionedEntity | None
    metric: Metric
    cost_basis: CostBasis | None
    runs: list[BenchmarkRun]
    label: Nonempty | None = None
    description: Nonempty | None = None
    metric_label: Nonempty | None = None
    category: Nonempty | None = None
    evaluation_models: Nonempty | None = None


class Component(Record):
    cohort_id: Id
    weight_pct: Annotated[float, Field(gt=0, le=100)]


class Composite(Record):
    id: Id
    label: Nonempty
    layer: Layer
    method: Literal["weighted_midrank_v1"]
    components: Annotated[list[Component], Field(min_length=2)]


class BenchmarkCoverage(Record):
    status: Literal["complete", "incomplete"]
    mapped_source_ids: list[Id]
    unmapped_source_ids: list[Id]


class BenchmarksFile(Snapshot):
    cohorts: list[Cohort]
    composites: list[Composite]
    coverage: BenchmarkCoverage | None = None


class SecurityReview(Record):
    status: Literal["reviewed", "needs_review", "unreviewed", "blocked"]
    summary: str
    reviewed_at: UtcTime | None
    reviewed_version: str | None
    permissions: list[str] | None
    data_access: list[str] | None
    network_targets: list[str] | None
    evidence: list[Evidence]


class Install(Record):
    command: Nonempty
    version: Nonempty
    upstream_url: HttpsUrl
    verified_at: UtcTime


class PopularityMetric(Record):
    kind: Literal["installs", "stars", "trending", "rank"]
    value: Count
    source_id: Id


class Extension(Record):
    id: Id
    name: Nonempty
    type: Literal["skill", "mcp", "plugin", "cli"]
    category_ids: Annotated[list[Id], Field(min_length=1)]
    publisher: str | None
    version: str | None
    summary: Nonempty
    upstream_url: HttpsUrl | None
    evidence: Annotated[list[Evidence], Field(min_length=1)]
    security: SecurityReview
    install: Install | None
    popularity_score: NonNegative | None = None
    has_verified_metric: bool | None = None
    popularity_metric: PopularityMetric | None = None


class RankingEntry(Record):
    extension_id: Id
    value: int
    rank: Positive


class ExtensionRanking(Record):
    id: Id
    kind: Literal["rising", "established"]
    label: Nonempty
    source_id: Id
    metric: Literal["installs", "stars", "downloads"]
    scope: Nonempty
    observed_at: UtcTime
    window_start: UtcTime | None
    entries: list[RankingEntry]
    evidence: Annotated[list[Evidence], Field(min_length=1)]


class ExtensionsFile(Snapshot):
    extensions: list[Extension]
    ranking_groups: list[ExtensionRanking]


class ToolRelation(Record):
    type: Literal["alternative_to", "integrates_with", "related_to"]
    target_tool_id: Id
    criterion: Nonempty
    summary: str
    evidence: Annotated[list[Evidence], Field(min_length=1)]


DeltaWindow = Literal["day", "week", "snapshot"]
VerificationStatus = Literal[
    "verified_hot", "verified_tool", "official_release", "community_signal",
]
SignalKind = Literal["trending_surge", "official_update", "release_highlight", "community_buzz"]


class Tool(Record):
    id: Id
    name: Nonempty
    category_id: Id
    summary: Nonempty
    upstream_url: HttpsUrl
    evidence: Annotated[list[Evidence], Field(min_length=1)]
    relations: list[ToolRelation]
    repository: str | None = None
    stars: Count | None = None
    stars_delta: int | None = None
    delta_window: DeltaWindow | None = None
    forks: Count | None = None
    language: str | None = None
    license: str | None = None
    topics: list[str] | None = None
    pushed_at: UtcTime | None = None
    verdict: str | None = None
    why_trending: str | None = None
    highlights: list[str] | None = None
    momentum_score: Percent | None = None
    verification_status: VerificationStatus | None = None


class ToolEvent(Record):
    id: Id
    tool_id: Id
    kind: EventKind
    version: str | None
    title: Nonempty
    summary: Nonempty
    evidence: Annotated[list[Evidence], Field(min_length=1)]
    category_id: Id | None = None
    signal_kind: SignalKind | None = None
    highlights: list[str] | None = None
    metrics_summary: str | None = None


class EcosystemFile(Snapshot):
    tools: list[Tool]
    events: list[ToolEvent]


class Dimensions(Record):
    novelty: Percent
    utility: Percent
    authority: Percent
    value: Percent
    safety: Percent


class Related(Record):
    snapshot_id: Id
    record_id: Id
    cohort_id: Id | None


class DigestMilestoneRef(Record):
    date: DateKey
    snapshot_id: Id
    item_id: Id
    title: Nonempty
    summary: Annotated[Nonempty, StringConstraints(max_length=180, pattern=r"^[^\r\n]+$")]
    evidence_url: HttpsUrl | None = None


EvolutionStage = Literal["debut", "major_release", "capability_update", "breakthrough", "milestone"]


class DigestEvolution(Record):
    subject_key: Id
    subject_label: Nonempty
    stage: EvolutionStage
    stage_label: Nonempty
    delta_note: Nonempty | None = None
    previous: DigestMilestoneRef | None = None
    history_count: Positive
    recent_milestones: list[DigestMilestoneRef] = Field(default_factory=list)


class DigestItem(Record):
    id: Id
    rank: Positive
    module: ContentModule
    title: Nonempty
    summary: Nonempty
    scores: Dimensions
    score: Percent
    related: Related | None
    evidence: Annotated[list[Evidence], Field(min_length=1)]
    category_id: Id | None = None
    title_zh: Nonempty | None = None
    summary_zh: Nonempty | None = None
    why_it_matters: Nonempty | None = None
    evolution: DigestEvolution | None = None


class DigestAlert(Record):
    id: Id
    kind: AlertKind
    digest_item_id: Id
    title: Nonempty
    summary: Nonempty
    baseline: Nonempty
    evidence: Annotated[list[Evidence], Field(min_length=1)]


class DigestDecisionStats(Record):
    evaluated: Count = 0
    injection_blocked: Count = 0
    irrelevant: Count = 0
    fallback: Count = 0
    stage2_candidates: Count = 0
    stage2_evaluated: Count | None = None


class DigestFile(Snapshot):
    digest_id: Id
    scoring_version: Id
    analysis_mode: AnalysisMode | None = Field(
        default=None, validation_alias=AliasChoices("analysis_mode", "mode"),
    )
    decision_stats: DigestDecisionStats | None = None
    model: Nonempty | None = None
    llm_model: Nonempty | None = None
    executive_summary: Nonempty | None = None
    daily_limit: Annotated[int, Field(ge=1, le=10)]
    weights_pct: Dimensions
    items: list[DigestItem]
    alerts: list[DigestAlert]
