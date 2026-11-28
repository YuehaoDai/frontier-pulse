"""Versioned, typed configuration models."""

import re
from collections.abc import Iterable, Mapping, Sequence
from enum import StrEnum
from typing import Annotated, Self
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    field_validator,
    model_validator,
)

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
PathPrefix = Annotated[str, StringConstraints(pattern=r"^/([^\s/?#][^\s?#]*)?$")]
RepoSlug = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?/[A-Za-z0-9_.-]+$")
]
Percentage = Annotated[int, Field(ge=0, le=100)]
UNCATEGORIZED = "uncategorized"


class SourceTier(StrEnum):
    T1 = "T1"
    T1_5 = "T1.5"
    T2 = "T2"


class Cadence(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"


class ModuleName(StrEnum):
    BENCHMARKS = "benchmarks"
    EXTENSIONS = "extensions"
    ECOSYSTEM = "ecosystem"


def _enum_string(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("expected a string enum value")
    return value


def _check_http_url(value: object) -> str:
    if isinstance(value, HttpUrl):
        value = str(value)
    message = "expected an absolute HTTP(S) URL with a host and no whitespace"
    if not isinstance(value, str) or re.search(r"[\x00-\x20\x7f\\]|\s", value):
        raise ValueError(message)
    try:
        url = urlsplit(value)
    except ValueError:
        raise ValueError(message) from None
    if url.scheme not in {"http", "https"} or not url.hostname:
        raise ValueError(message)
    if url.username is not None:
        raise ValueError("URL credentials are forbidden")
    return value


SourceUrl = Annotated[HttpUrl, BeforeValidator(_check_http_url)]
SourceTierValue = Annotated[SourceTier, Field(strict=False), BeforeValidator(_enum_string)]
CadenceValue = Annotated[Cadence, Field(strict=False), BeforeValidator(_enum_string)]
ModuleValue = Annotated[ModuleName, Field(strict=False), BeforeValidator(_enum_string)]


class _StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class _Versioned(_StrictModel):
    schema_version: Annotated[int, Field(ge=1, le=1)]


class _Identified(_StrictModel):
    id: Identifier


class Source(_Identified):
    name: NonEmptyText
    url: SourceUrl
    tier: SourceTierValue
    cadence: CadenceValue
    module: ModuleValue
    description: NonEmptyText
    domain: Identifier


class ExcludedSource(_Identified):
    name: NonEmptyText
    url: SourceUrl
    reason: NonEmptyText


class SourcesConfig(_Versioned):
    default_domain: Identifier
    sources: Annotated[list[Source], Field(min_length=1)]
    excluded_sources: list[ExcludedSource]

    @model_validator(mode="before")
    @classmethod
    def inherit_source_domains(cls, data: object) -> object:
        if not isinstance(data, dict) or "default_domain" not in data:
            return data
        sources = data.get("sources")
        if not isinstance(sources, list):
            return data
        return {
            **data,
            "sources": [
                {"domain": data["default_domain"], **source} if isinstance(source, dict) else source
                for source in sources
            ],
        }


class Sitemap(_Identified):
    name: NonEmptyText
    url: SourceUrl
    domain: Identifier
    path_prefixes: list[PathPrefix] = Field(default_factory=list)


class Repository(_Identified):
    repo: RepoSlug
    module: ModuleValue
    category: Identifier
    domain: Identifier
    track_releases: bool


class WatchlistConfig(_Versioned):
    sitemaps: list[Sitemap]
    repositories: list[Repository]


class Category(_Identified):
    name_zh: NonEmptyText
    name_en: NonEmptyText
    description: NonEmptyText
    keywords: Annotated[list[NonEmptyText], Field(min_length=1)]


class TaxonomyConfig(_Versioned):
    domain: Identifier
    extension_types: Annotated[list[Identifier], Field(min_length=1)]
    extension_categories: Annotated[list[Category], Field(min_length=1)]
    ecosystem_categories: Annotated[list[Category], Field(min_length=1)]
    arsenal_statuses: Annotated[list[Identifier], Field(min_length=1)]

    @field_validator("extension_categories")
    @classmethod
    def reserve_uncategorized(cls, categories: list[Category]) -> list[Category]:
        if any(category.id == UNCATEGORIZED for category in categories):
            raise ValueError("uncategorized is reserved for unmatched extensions")
        return categories


class ScoringWeights(_StrictModel):
    frontier: Percentage
    usefulness: Percentage
    authority: Percentage
    value: Percentage
    safety: Percentage

    @model_validator(mode="after")
    def check_total(self) -> Self:
        if sum(self.model_dump().values()) != 100:
            raise ValueError("weights must total 100%")
        return self


class Preferences(_StrictModel):
    focus: NonEmptyText
    exclusions: NonEmptyText
    weights: ScoringWeights
    daily_limit: Annotated[int, Field(ge=1, le=10)]


def _require_unique(occurrences: Iterable[tuple[str, str]], label: str) -> None:
    seen: dict[str, str] = {}
    for location, value in occurrences:
        if value in seen:
            raise ValueError(f"{location}: duplicate {label}, first declared at {seen[value]}")
        seen[value] = location


def _require_unique_ids(groups: Mapping[str, Sequence[_Identified]]) -> None:
    _require_unique(
        (
            (f"{group}[{index}].id", row.id)
            for group, rows in groups.items()
            for index, row in enumerate(rows)
        ),
        "ID",
    )


def _host(url: HttpUrl) -> str:
    return (url.host or "").casefold().rstrip(".")


class FrontierConfig(_StrictModel):
    sources: SourcesConfig
    watchlist: WatchlistConfig
    taxonomy: TaxonomyConfig
    preferences: Preferences

    @property
    def domain(self) -> str:
        return self.taxonomy.domain

    @model_validator(mode="after")
    def check_unique_references(self) -> Self:
        _require_unique_ids(
            {
                "sources.yaml:sources": self.sources.sources,
                "sources.yaml:excluded_sources": self.sources.excluded_sources,
                "watchlist.yaml:sitemaps": self.watchlist.sitemaps,
                "watchlist.yaml:repositories": self.watchlist.repositories,
            }
        )
        _require_unique_ids(
            {
                "taxonomy.yaml:extension_categories": self.taxonomy.extension_categories,
                "taxonomy.yaml:ecosystem_categories": self.taxonomy.ecosystem_categories,
            }
        )
        _require_unique(
            (
                (f"watchlist.yaml:repositories[{index}].repo", row.repo.casefold())
                for index, row in enumerate(self.watchlist.repositories)
            ),
            "repo",
        )
        code_lists = {
            "extension_types": self.taxonomy.extension_types,
            "arsenal_statuses": self.taxonomy.arsenal_statuses,
        }
        for field, codes in code_lists.items():
            _require_unique(
                ((f"taxonomy.yaml:{field}[{index}]", code) for index, code in enumerate(codes)),
                "code",
            )
        return self

    @model_validator(mode="after")
    def check_domains_and_categories(self) -> Self:
        if self.sources.default_domain != self.domain:
            raise ValueError("sources.yaml:default_domain: must match taxonomy.yaml:domain")
        domain_rows = {
            "sources.yaml:sources": self.sources.sources,
            "watchlist.yaml:sitemaps": self.watchlist.sitemaps,
            "watchlist.yaml:repositories": self.watchlist.repositories,
        }
        for group, rows in domain_rows.items():
            for index, row in enumerate(rows):
                if row.domain != self.domain:
                    raise ValueError(f"{group}[{index}].domain: must match taxonomy.yaml:domain")
        categories = {
            ModuleName.EXTENSIONS: {row.id for row in self.taxonomy.extension_categories},
            ModuleName.ECOSYSTEM: {row.id for row in self.taxonomy.ecosystem_categories},
        }
        for index, repo in enumerate(self.watchlist.repositories):
            location = f"watchlist.yaml:repositories[{index}]"
            if repo.module not in categories:
                raise ValueError(
                    f"{location}.module: only extensions and ecosystem have categories"
                )
            if repo.category not in categories[repo.module]:
                raise ValueError(
                    f"{location}.category: unknown {repo.module} category in taxonomy.yaml"
                )
        return self

    @model_validator(mode="after")
    def check_excluded_hosts(self) -> Self:
        blocked = {_host(source.url) for source in self.sources.excluded_sources}
        groups = {
            "sources.yaml:sources": self.sources.sources,
            "watchlist.yaml:sitemaps": self.watchlist.sitemaps,
        }
        for group, rows in groups.items():
            for index, row in enumerate(rows):
                host = _host(row.url)
                if any(host == domain or host.endswith(f".{domain}") for domain in blocked):
                    raise ValueError(
                        f"{group}[{index}].url: excluded host declared in "
                        "sources.yaml:excluded_sources"
                    )
        return self
