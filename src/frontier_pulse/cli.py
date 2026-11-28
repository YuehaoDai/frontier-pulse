"""Configuration commands for Frontier Pulse."""

import argparse
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from .cli_extensions import register_extension_commands
from .config import ConfigError, FrontierConfig, ModuleName, SourceTier, load_config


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


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="frontier-pulse", description="Frontier technology radar")
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate-config", help="validate the configuration bundle")
    summary = commands.add_parser("summary-config", help="summarize the configuration bundle")
    for command in (validate, summary):
        command.add_argument("--config-dir", type=Path, default=Path("config"), help="bundle path")
    register_extension_commands(commands)
    args = parser.parse_args(argv)
    if hasattr(args, "extension_handler"):
        return args.extension_handler(args)

    try:
        config = load_config(args.config_dir)
    except ConfigError as error:
        print(f"Invalid configuration\n{error}", file=sys.stderr)
        return 1

    if args.command == "summary-config":
        _print_summary(config)
    else:
        version = config.taxonomy.schema_version
        print(f"Configuration valid (domain {config.domain}, schema v{version})")
    return 0
