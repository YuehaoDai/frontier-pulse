"""Normalized public metadata and provenance for extension observations."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from ...config.models import UNCATEGORIZED

ExtensionType = Literal["skill", "mcp", "plugin", "cli"]
SecurityStatus = Literal["green", "yellow", "red", "unreviewed"]
Count = Annotated[int, Field(ge=0)]
NO_CATEGORY_MATCH = "暂无词表命中"
JEV_CATEGORY_REASON = "Jev 语义补分类"


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class ExtensionMetrics(_Record):
    total_installs: Count | None = None
    weekly_installs: Count | None = None
    recent_installs: Count | None = None
    activations: Count | None = None
    stars: Count | None = None
    composite_score: Annotated[float, Field(ge=0, allow_inf_nan=False)] | None = None
    rank: Annotated[int, Field(ge=1)] | None = None


class AuditSignal(_Record):
    provider: Literal["Gen Agent Trust Hub", "Socket", "Snyk"]
    outcome: Literal["pass", "warn", "fail", "pending"]
    label: str
    url: str


class SecurityAssessment(_Record):
    status: SecurityStatus = "unreviewed"
    is_verified: bool = False
    has_public_repo: bool = False
    verification_signals: tuple[str, ...] = ()
    audit_signals: tuple[AuditSignal, ...] = ()
    risk_notes: tuple[str, ...] = ()


class ExtensionItem(_Record):
    domain: str
    source_id: str
    source_url: str
    observed_at: AwareDatetime
    extension_type: ExtensionType
    canonical_id: str
    name: str
    publisher: str
    description: str = ""
    repo_url: str | None = None
    install_command: str | None = None
    version: str | None = None
    topics: tuple[str, ...] = ()
    metrics: ExtensionMetrics = Field(default_factory=ExtensionMetrics)
    category: str = UNCATEGORIZED
    category_confidence: Annotated[float, Field(ge=0, le=1)] = 0
    category_reasons: tuple[str, ...] = ()
    security: SecurityAssessment = Field(default_factory=SecurityAssessment)

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_category(cls, value: object) -> object:
        # Old SQLite snapshots assigned zero-confidence observations to the first category.
        if (
            isinstance(value, dict)
            and value.get("category_confidence", 0) == 0
            and value.get("category", UNCATEGORIZED) != UNCATEGORIZED
        ):
            return {
                **value,
                "category": UNCATEGORIZED,
                "category_reasons": (NO_CATEGORY_MATCH,),
            }
        return value


class ExtensionSourceResult(_Record):
    source_id: str
    source_url: str
    status: Literal["ok", "failed"]
    observed_at: AwareDatetime
    items: tuple[ExtensionItem, ...] = ()
    http_status: int | None = None
    error: str | None = None
    upstream_total: Count | None = None
    pages_fetched: Count = 0
    has_more: bool = False
    warnings: tuple[str, ...] = ()
