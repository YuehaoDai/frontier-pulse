"""CLI wiring for extension collection and offline report regeneration."""

import argparse
import sqlite3
import sys
from pathlib import Path

from .collectors.extensions import collect_extensions
from .config import ConfigError, load_config
from .decision import DecisionService, configured_jev
from .pipeline.extension_classifier import DEFAULT_JEV_MAX_ITEMS, classify_extension_results
from .pipeline.extension_report import write_extension_report
from .storage.decision_cache import DecisionCache
from .storage.extensions_store import ExtensionRun, ExtensionStore

DEFAULT_OUT_DIR = Path("data")
DEFAULT_DB = DEFAULT_OUT_DIR / "frontier-pulse.sqlite3"
DEFAULT_MARKDOWN = DEFAULT_OUT_DIR / "extensions" / "latest.md"


def _outputs(db: Path, markdown: Path, json_path: Path) -> None:
    if len({path.resolve() for path in (db, markdown, json_path)}) != 3:
        raise ValueError("SQLite, Markdown and JSON require different output paths")


def _collect(args: argparse.Namespace) -> int:
    try:
        markdown = args.out_dir / "extensions" / "latest.md"
        json_path = markdown.with_suffix(".json")
        _outputs(args.db, markdown, json_path)
        config = load_config(args.config_dir)
        selected = (
            tuple(source.strip() for source in args.sources.split(",") if source.strip())
            if args.sources is not None
            else None
        )
        categories = tuple(config.taxonomy.extension_categories)
        collected = collect_extensions(config, selected)
        with configured_jev() as backend:
            decision = (
                DecisionService(backend, DecisionCache(args.db), max_items=args.jev_max_items)
                if backend
                else None
            )
            results = classify_extension_results(categories, collected, decision)
        store = ExtensionStore(args.db)
        run_id = store.save(config.domain, categories, results)
        run = ExtensionRun(run_id, config.domain, results[0].observed_at, categories, results)
        analysis = write_extension_report(store, run, markdown, json_path)
    except (ConfigError, OSError, ValueError, sqlite3.Error) as error:
        print(f"Extension collection failed\n{error}", file=sys.stderr)
        return 1
    for result in results:
        detail = f" ({result.error})" if result.error else ""
        print(f"{result.source_id} {result.status} {len(result.items)} items{detail}")
    if decision is not None:
        print(f"Extension Jev {decision.stats.summary()}")
    print(f"Extension snapshot {run_id} has {len(analysis.items)} unique items")
    print(f"Wrote {markdown} and {json_path}")
    return 0 if any(result.status == "ok" for result in results) else 1


def _report(args: argparse.Namespace) -> int:
    json_path = args.json_out or args.out.with_suffix(".json")
    try:
        _outputs(args.db, args.out, json_path)
        store = ExtensionStore(args.db)
        run = store.latest() if args.db.is_file() else None
        if run is None:
            raise ValueError("No extension snapshot in the selected database")
        write_extension_report(store, run, args.out, json_path)
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Extension report failed\n{error}", file=sys.stderr)
        return 1
    print(f"Wrote {args.out} and {json_path} for extension snapshot {run.run_id}")
    return 0


def add_jev_budget(parser: argparse.ArgumentParser) -> None:
    def nonnegative(argument: str) -> int:
        amount = int(argument)
        if amount < 0:
            raise argparse.ArgumentTypeError("Jev budget must be non-negative")
        return amount

    parser.add_argument(
        "--jev-max-items",
        type=nonnegative,
        default=DEFAULT_JEV_MAX_ITEMS,
        help="maximum new Jev extension decisions per run (cache hits are free)",
    )


def register_extension_commands(commands: argparse._SubParsersAction) -> None:
    collect = commands.add_parser("collect-extensions", help="collect public extension catalogs")
    collect.add_argument("--config-dir", type=Path, default=Path("config"), help="bundle path")
    collect.add_argument("--db", type=Path, default=DEFAULT_DB, help="SQLite database path")
    collect.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="report root")
    collect.add_argument("--sources", help="comma-separated extension source IDs")
    add_jev_budget(collect)
    collect.set_defaults(extension_handler=_collect)

    report = commands.add_parser("report-extensions", help="render the latest extension snapshot")
    report.add_argument("--db", type=Path, default=DEFAULT_DB, help="SQLite database path")
    report.add_argument("--out", type=Path, default=DEFAULT_MARKDOWN, help="Markdown report path")
    report.add_argument("--json-out", type=Path, help="JSON path (defaults next to Markdown)")
    report.set_defaults(extension_handler=_report)
