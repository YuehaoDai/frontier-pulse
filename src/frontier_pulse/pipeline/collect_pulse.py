"""Run all scheduled collectors and persist public metadata for the publisher."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from ..collectors.benchmarks import SourceFetchResult
from ..collectors.benchmarks import collect_sources as collect_benchmarks
from ..collectors.ecosystem.http import blocked_hosts, public_client
from ..collectors.extensions import collect_extensions
from ..collectors.extensions.models import ExtensionItem, ExtensionSourceResult
from ..config import Cadence, FrontierConfig, ModuleName
from ..decision import DecisionService
from ..public_data import (
    clean_text,
    contains_email,
    excluded_url,
    public_url,
    redact_description_fields,
    safe_text,
)
from ..publication.validate import check_public, require
from ..storage.ecosystem_store import EcosystemStore
from ..storage.extensions_store import HYGIENE_OMITTED_WARNING, ExtensionStore
from ..storage.sqlite_store import SQLiteStore
from .ecosystem import collect_ecosystem
from .extension_classifier import classify_extension_results


def _bench(result: SourceFetchResult) -> SourceFetchResult:
    entries = []
    for row in result.entries:
        if not all(
            safe_text(text) and not contains_email(text)
            for text in (
                row.entity_key,
                row.model_name or "",
                row.harness_name or "",
                row.effort or "",
            )
        ):
            continue
        metadata = {
            key: cleaned
            for key, value in row.raw_metadata.items()
            if not isinstance(cleaned := redact_description_fields(value, key), str)
            or (safe_text(cleaned) and not contains_email(cleaned))
        }
        entries.append(row.model_copy(update={"raw_metadata": metadata}))
    if result.status == "ok" and not entries:
        return result.model_copy(
            update={
                "status": "failed",
                "entries": [],
                "error": "No public benchmark rows",
            }
        )
    return result.model_copy(
        update={
            "entries": entries,
            "error": clean_text(result.error)
            or ("Benchmark collection failed" if result.status == "failed" else None),
        }
    )


def _extension(row: ExtensionItem, excluded: frozenset[str]) -> ExtensionItem | None:
    source_url = public_url(row.source_url)
    canonical = clean_text(row.canonical_id)
    if (
        not source_url
        or not canonical
        or contains_email(row.canonical_id)
        or excluded_url(source_url, excluded)
    ):
        return None
    upstream = public_url(row.repo_url)
    if upstream and excluded_url(upstream, excluded):
        upstream = None
    security = row.security.model_copy(
        update={
            "verification_signals": tuple(
                clean for value in row.security.verification_signals if (clean := clean_text(value))
            ),
            "risk_notes": tuple(
                clean for value in row.security.risk_notes if (clean := clean_text(value))
            ),
            "audit_signals": tuple(
                audit.model_copy(update={"url": url, "label": clean_text(audit.label)})
                for audit in row.security.audit_signals
                if (url := public_url(audit.url)) and not excluded_url(url, excluded)
            ),
        }
    )
    return row.model_copy(
        update={
            "canonical_id": canonical,
            "source_url": source_url,
            "name": clean_text(row.name) or "未命名扩展",
            "publisher": clean_text(row.publisher),
            "description": clean_text(row.description),
            "version": clean_text(row.version) or None,
            "topics": tuple(clean for topic in row.topics if (clean := clean_text(topic))),
            "repo_url": upstream,
            "install_command": None,
            "security": security,
        }
    )


def _catalog(result: ExtensionSourceResult, excluded) -> ExtensionSourceResult:
    items = tuple(item for row in result.items if (item := _extension(row, excluded)))
    warnings = tuple(clean for warning in result.warnings if (clean := clean_text(warning)))
    if result.status == "ok" and result.items and not items:
        return result.model_copy(
            update={
                "status": "failed",
                "items": (),
                "warnings": warnings,
                "error": "No publishable catalog rows",
            }
        )
    return result.model_copy(
        update={
            "items": items,
            "warnings": warnings,
            "error": clean_text(result.error) or None,
        }
    )


def _weekly_needs_retry(
    source,
    domain: str,
    at: datetime,
    benchmark_db: SQLiteStore,
    extension_db: ExtensionStore,
    ecosystem_db: EcosystemStore,
) -> bool:
    if source.module == ModuleName.BENCHMARKS:
        latest = benchmark_db.source_history(domain, source.id, at)
        return latest is None or latest.status != "ok"
    if source.module == ModuleName.EXTENSIONS:
        latest = extension_db.source_history(domain, source.id, at)
        return (
            latest is None
            or latest.status != "ok"
            or any(warning != HYGIENE_OMITTED_WARNING for warning in latest.warnings)
        )
    latest = ecosystem_db.source_history(domain, source.id, at)
    return latest is None or latest.status != "ok"


def collect_pulse(
    config: FrontierConfig,
    database: Path,
    at: datetime,
    cadence: Cadence,
    *,
    decision: DecisionService | None = None,
) -> tuple[tuple, tuple, tuple]:
    check_public(config.model_dump(mode="json"))
    require(
        all(
            public_url(str(source.url))
            for source in (*config.sources.sources, *config.watchlist.sitemaps)
        ),
        "collection config must use public HTTPS addresses",
    )
    benchmark_db = SQLiteStore(database)
    extension_db = ExtensionStore(database)
    ecosystem_db = EcosystemStore(database)
    sources = [
        source
        for source in config.sources.sources
        if cadence == Cadence.WEEKLY
        or cadence == source.cadence
        or _weekly_needs_retry(
            source, config.domain, at, benchmark_db, extension_db, ecosystem_db
        )
    ]
    benchmarks = [source for source in sources if source.module == ModuleName.BENCHMARKS]
    extensions = [source.id for source in sources if source.module == ModuleName.EXTENSIONS]
    retry_eco_ids = {
        source.id
        for source in sources
        if source.module == ModuleName.ECOSYSTEM and source.cadence != cadence
    }
    eco_config = (
        config.model_copy(
            update={
                "sources": config.sources.model_copy(
                    update={
                        "sources": [
                            source.model_copy(update={"cadence": cadence})
                            if source.id in retry_eco_ids
                            else source
                            for source in config.sources.sources
                        ]
                    }
                )
            }
        )
        if retry_eco_ids and cadence != Cadence.WEEKLY
        else config
    )
    excluded = blocked_hosts(config)
    categories = config.taxonomy.extension_categories
    with public_client(excluded, None) as http, ThreadPoolExecutor(max_workers=3) as pool:
        bench_task = pool.submit(
            collect_benchmarks,
            benchmarks,
            at,
            client=http,
            allow_unsupported=True,
        )
        ext_task = (
            pool.submit(collect_extensions, config, extensions, observed_at=at)
            if extensions
            else None
        )
        eco_task = pool.submit(
            collect_ecosystem,
            eco_config,
            ecosystem_db,
            at,
            cadence=cadence,
        )
        bench = tuple(_bench(row) for row in bench_task.result())
        if bench:
            for result in bench:
                check_public(result.model_dump(mode="json"))
            benchmark_db.record_run(config.domain, at, bench)
        ext = tuple(_catalog(row, excluded) for row in (ext_task.result() if ext_task else ()))
        if ext:
            ext = classify_extension_results(categories, ext, decision)
            for result in ext:
                check_public(result.model_dump(mode="json"))
            extension_db.save(config.domain, categories, ext)
        eco = eco_task.result()
    return bench, ext, eco
