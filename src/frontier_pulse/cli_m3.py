"""CLI entry points for ecosystem collection and dashboard publication."""

import argparse
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .cli_extensions import add_jev_budget
from .collectors.ecosystem import source_entries
from .config import Cadence, ConfigError, load_config
from .decision import DecisionService, DecisionStats, configured_jev
from .pipeline.collect_pulse import collect_pulse
from .pipeline.ecosystem import DEFAULT_DISTANCE, build_ecosystem, collect_ecosystem
from .pipeline.publish import apply_staged_publication, plan_publication, publish, validate_publish
from .public_data import json_bytes
from .publication.validate import PublishError, require
from .storage.decision_cache import DecisionCache
from .storage.ecosystem_store import EcosystemStore
from .storage.state_archive import archive_state

_ROOT = Path(".frontier-pulse")
_DB = _ROOT / "radar.db"
_PUBLICATION = _ROOT / "published"


def _ecosystem_stats(results) -> None:
    for row in results:
        primary = sum(signal.evidence.kind == "primary" for signal in row.signals)
        pages = f" sitemap_pages={len(row.sitemap)}" if row.sitemap is not None else ""
        issue = f" issue={row.issue_code}" if row.issue_code else ""
        print(
            f"{row.source_id} {row.status} records={len(row.signals)} "
            f"primary={primary} discovery={len(row.signals) - primary}{pages}{issue}"
        )


def _eco_collect(args: argparse.Namespace) -> None:
    config = load_config(args.config_dir)
    result = collect_ecosystem(
        config,
        EcosystemStore(args.db),
        datetime.now(UTC),
        cadence=Cadence(args.cadence),
        rescan_after=timedelta(hours=args.rescan_hours),
    )
    _ecosystem_stats(result)


def _eco_report(args: argparse.Namespace) -> None:
    config, store = load_config(args.config_dir), EcosystemStore(args.db)
    require(args.db.is_file(), "ecosystem state is missing")
    at = store.latest_time(config.domain)
    require(at is not None, "no ecosystem observations for this domain")
    entries = source_entries(config)
    attempts, _ = store.source_histories(config.domain, [row.id for row in entries], at)
    results = [attempts[source.id] for source in entries if source.id in attempts]
    report = build_ecosystem(config, results, simhash_distance=args.simhash_distance, store=store)
    _write_report(args.db, args.out, json_bytes(report))


def _collect(args: argparse.Namespace) -> None:
    config = load_config(args.config_dir)
    with configured_jev() as backend:
        decision = (
            DecisionService(backend, DecisionCache(args.db), max_items=args.jev_max_items)
            if backend
            else None
        )
        benchmarks, extensions, ecosystem = collect_pulse(
            config, args.db, datetime.now(UTC), Cadence(args.cadence), decision=decision
        )
    if decision is not None:
        print(f"Extension Jev {decision.stats.summary()}")
    for row in benchmarks:
        print(f"{row.source_id} {row.status} records={len(row.entries)}")
    for row in extensions:
        status = "degraded" if row.status == "ok" and (row.warnings or row.has_more) else row.status
        print(f"{row.source_id} {status} records={len(row.items)}")
    _ecosystem_stats(ecosystem)


def _configs(args: argparse.Namespace):
    return [load_config(path) for path in (args.config_dir or ["config"])]


def _digest_decisions(stats: DecisionStats) -> None:
    print(f"Digest Jev {stats.summary()}")


def _publish(args: argparse.Namespace) -> None:
    manifest = publish(
        _configs(args),
        args.db,
        args.out_dir,
        use_llm=args.llm,
        simhash_distance=args.simhash_distance,
        on_decision_stats=_digest_decisions,
    )
    for row in manifest["domains"]:
        statuses = ", ".join(f"{name}={value['status']}" for name, value in row["modules"].items())
        print(f"{row['domain']} {statuses}")
    print(f"Wrote schema v1 archive to {args.out_dir}")


def _validate(args: argparse.Namespace) -> None:
    manifest = validate_publish(args.out_dir)
    count = sum(file.path is not None for row in manifest.domains for file in row.modules.values())
    print(f"Valid schema v1 archive: {len(manifest.domains)} domain(s), {count} module snapshot(s)")


def _write_report(database: Path, out: Path, content: bytes) -> None:
    require(database.resolve() != out.resolve(), "report and SQLite state require different paths")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(content)
    print(f"Wrote {out}")


def _digest(args: argparse.Namespace) -> None:
    plan = plan_publication(
        _configs(args),
        args.db,
        args.out_dir,
        use_llm=args.llm,
        simhash_distance=args.simhash_distance,
        on_decision_stats=_digest_decisions,
    )
    require("digest/latest.md" in plan, "no digest available in the selected state")
    _write_report(args.db, args.out, plan["digest/latest.md"])


def _archive_state(args: argparse.Namespace) -> None:
    archive_state(args.db, args.out)
    print(f"Verified public SQLite state at {args.out}")


def _apply_staged(args: argparse.Namespace) -> None:
    apply_staged_publication(args.staged_dir, args.out_dir)
    print("Validated staged publication and SQLite state")


def run(args: argparse.Namespace) -> int:
    try:
        args.m3_handler(args)
    except (ConfigError, PublishError) as error:
        print(error, file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"M3 operation failed ({type(error).__name__})", file=sys.stderr)
        return 1
    return 0


def _database(command) -> None:
    command.add_argument("--db", type=Path, default=_DB, help="SQLite database path")


def _inputs(command, *, multiple: bool = False) -> None:
    _database(command)
    if multiple:
        command.add_argument("--config-dir", type=Path, action="append", help="domain bundle")
    else:
        command.add_argument(
            "--config-dir", type=Path, default=Path("config"), help="domain bundle"
        )


def _distance(command) -> None:
    command.add_argument("--simhash-distance", type=int, default=DEFAULT_DISTANCE, metavar="0..64")


def _cadence(command) -> None:
    command.add_argument("--cadence", choices=[item.value for item in Cadence], default="daily")


def _out_dir(command) -> None:
    command.add_argument("--out-dir", type=Path, default=_PUBLICATION, help="publication root")


def register_m3_commands(commands) -> None:
    ecosystem = commands.add_parser("ecosystem", help="collect or rebuild ecosystem observations")
    ec = ecosystem.add_subparsers(required=True)
    collect = ec.add_parser("collect")
    _inputs(collect)
    _cadence(collect)
    collect.add_argument("--rescan-hours", type=int, default=12)
    collect.set_defaults(m3_handler=_eco_collect)
    report = ec.add_parser("report")
    _inputs(report)
    _distance(report)
    report.add_argument("--out", type=Path, default=_ROOT / "ecosystem/report.json")
    report.set_defaults(m3_handler=_eco_report)

    pulse = commands.add_parser("collect-pulse", help="collect all sources for a publication batch")
    _inputs(pulse)
    _cadence(pulse)
    add_jev_budget(pulse)
    pulse.set_defaults(m3_handler=_collect)

    digest = commands.add_parser("digest", help="build a daily briefing")
    build = digest.add_subparsers(required=True).add_parser("build")
    build.add_argument("--out", type=Path, default=_ROOT / "digest/latest.md")
    build.set_defaults(m3_handler=_digest)
    publish_command = commands.add_parser("publish", help="publish a schema v1 dashboard archive")
    publish_command.set_defaults(m3_handler=_publish)
    for command in (build, publish_command):
        _inputs(command, multiple=True)
        _out_dir(command)
        _distance(command)
        command.add_argument("--llm", action="store_true", help="enable configured LLM analysis")

    validate = commands.add_parser("validate-publish", help="validate the published dashboard data")
    _out_dir(validate)
    validate.set_defaults(m3_handler=_validate)
    state = commands.add_parser(
        "archive-state", help="verify and compact private-to-pipeline state"
    )
    _database(state)
    state.add_argument("--out", type=Path, required=True)
    state.set_defaults(m3_handler=_archive_state)

    staged = commands.add_parser(
        "apply-staged-publication",
        help="validate and apply a data job artifact",
    )
    staged.add_argument("--staged-dir", type=Path, required=True, help="artifact directory")
    _out_dir(staged)
    staged.set_defaults(m3_handler=_apply_staged)
