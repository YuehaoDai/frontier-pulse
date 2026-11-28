"""Command-line entry points for Frontier Pulse."""

import argparse
import sqlite3
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from .cli_decision import register_decision_command
from .cli_extensions import register_extension_commands
from .cli_m3 import register_m3_commands
from .cli_m3 import run as run_m3
from .cli_m5 import register_m5_commands
from .cli_m5 import run as run_m5
from .cli_mcp import register_mcp_commands
from .cli_mcp import run as run_mcp
from .collectors.benchmarks import collect_sources
from .config import ConfigError, FrontierConfig, ModuleName, SourceTier, load_config
from .pipeline.benchmark_report import collection_paths, export_collection, export_report
from .storage.sqlite_store import SQLiteStore

_OUTPUT_ROOT = Path(".frontier-pulse")
_DEFAULT_DB = _OUTPUT_ROOT / "radar.db"


def _print_summary(config: FrontierConfig) -> None:
    sources = config.sources.sources
    tiers = Counter(source.tier for source in sources)
    modules = Counter(source.module for source in sources)
    watchlist = config.watchlist
    taxonomy = config.taxonomy
    preferences = config.preferences

    print("Frontier Pulse configuration")
    print(f"Domain {config.domain} (schema v{taxonomy.schema_version})")
    print(f"Sources {len(sources)} active, {len(config.sources.excluded_sources)} excluded")
    print("By tier " + ", ".join(f"{tier}={tiers[tier]}" for tier in SourceTier))
    print("By module " + ", ".join(f"{module}={modules[module]}" for module in ModuleName))
    print(
        f"Watchlist sitemaps={len(watchlist.sitemaps)}, "
        f"repositories={len(watchlist.repositories)}, "
        f"track_releases={sum(repo.track_releases for repo in watchlist.repositories)}"
    )
    print(
        f"Taxonomy extension_types={len(taxonomy.extension_types)}, "
        f"extension_categories={len(taxonomy.extension_categories)}, "
        f"ecosystem_categories={len(taxonomy.ecosystem_categories)}, "
        f"arsenal_statuses={len(taxonomy.arsenal_statuses)}"
    )
    print(f"Daily digest limit {preferences.daily_limit}")
    weights = preferences.weights.model_dump()
    print("Scoring weights " + ", ".join(f"{name}={weight}%" for name, weight in weights.items()))


def _distinct_paths(*paths: Path) -> None:
    if len({path.resolve() for path in paths}) != len(paths):
        raise ValueError("database and report paths must be distinct")


def _collect_benchmarks(args: argparse.Namespace, config: FrontierConfig) -> int:
    available = {
        source.id: source
        for source in config.sources.sources
        if source.module == ModuleName.BENCHMARKS
    }
    selected = list(available) if args.sources is None else args.sources.split(",")
    selected = list(dict.fromkeys(source_id.strip() for source_id in selected))
    unknown = [source_id or "(empty)" for source_id in selected if source_id not in available]
    if unknown:
        raise ValueError("unknown benchmark sources " + ", ".join(unknown))
    if not selected:
        raise ValueError("the configuration has no benchmark sources")

    observed_at = datetime.now(UTC)
    markdown, latest, dated = collection_paths(args.out_dir, observed_at.date())
    _distinct_paths(args.db, markdown, latest, dated)
    results = collect_sources([available[source_id] for source_id in selected], observed_at)
    store = SQLiteStore(args.db)
    run_id = store.record_run(config.domain, observed_at, results)
    with store.publication(run_id) as run:
        if run is None:
            raise RuntimeError("recorded benchmark run is missing")
        updated_latest = export_collection(run, args.out_dir)
    for result in results:
        detail = f" {result.error}" if result.error else ""
        print(
            f"{result.source_id} {result.status} version={result.board_version or '-'} "
            f"entries={len(result.entries)} HTTP={result.http_status or '-'}{detail}"
        )
    print(f"Benchmark run {run_id[:12]}")
    if updated_latest:
        print(f"Wrote {markdown} and {latest}")
    else:
        print(f"Newer benchmark reports already exist at {latest.parent}")
    return 0 if any(result.status == "ok" for result in results) else 1


def _report_benchmarks(args: argparse.Namespace) -> int:
    _distinct_paths(args.db, args.out, args.json_out)
    if not args.db.is_file():
        raise ValueError(f"No benchmark runs in {args.db}")
    with SQLiteStore(args.db).publication() as run:
        if run is None:
            raise ValueError(f"No benchmark runs in {args.db}")
        export_report(run, args.out, args.json_out)
    print(f"Wrote {args.out} and {args.json_out}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="frontier-pulse", description="Frontier technology radar")
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate-config", help="validate the configuration bundle")
    summary = commands.add_parser("summary-config", help="summarize the configuration bundle")
    collect = commands.add_parser(
        "collect-benchmarks", help="collect public benchmark leaderboards"
    )
    report = commands.add_parser("report-benchmarks", help="rebuild the latest benchmark brief")
    for command in (validate, summary, collect):
        command.add_argument("--config-dir", type=Path, default=Path("config"), help="bundle path")
    for command in (collect, report):
        command.add_argument("--db", type=Path, default=_DEFAULT_DB, help="SQLite database path")
    collect.add_argument("--out-dir", type=Path, default=_OUTPUT_ROOT, help="snapshot root")
    collect.add_argument("--sources", help="comma-separated benchmark source IDs")
    report.add_argument("--out", type=Path, default=_OUTPUT_ROOT / "benchmarks/latest.md")
    report.add_argument("--json-out", type=Path, default=_OUTPUT_ROOT / "benchmarks/latest.json")
    register_extension_commands(commands)
    register_m3_commands(commands)
    register_decision_command(commands)
    register_m5_commands(commands)
    register_mcp_commands(commands)
    args = parser.parse_args(argv)
    if hasattr(args, "m5_handler"):
        return run_m5(args)
    if hasattr(args, "mcp_handler"):
        return run_mcp(args)
    if hasattr(args, "m3_handler"):
        return run_m3(args)
    if hasattr(args, "extension_handler"):
        return args.extension_handler(args)

    if args.command == "report-benchmarks":
        try:
            return _report_benchmarks(args)
        except (OSError, sqlite3.Error, ValueError) as error:
            print(error, file=sys.stderr)
            return 1

    try:
        config = load_config(args.config_dir)
    except ConfigError as error:
        print(f"Invalid configuration\n{error}", file=sys.stderr)
        return 1

    if args.command == "collect-benchmarks":
        try:
            return _collect_benchmarks(args, config)
        except (OSError, sqlite3.Error, ValueError) as error:
            print(error, file=sys.stderr)
            return 1
    if args.command == "summary-config":
        _print_summary(config)
    else:
        version = config.taxonomy.schema_version
        print(f"Configuration valid (domain {config.domain}, schema v{version})")
    return 0
