"""CLI entry points for the read-only local MCP server and its health check."""

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from .mcp_server.arsenal import read_arsenal
from .mcp_server.local_files import ReadError, checked_path
from .mcp_server.snapshots import MODULE_FIELDS, Snapshots, utc_time
from .mcp_server.stdio import Session, serve
from .mcp_server.tools import TOOLS

_LIVE_DATA = Path(".frontier-pulse/live-data")
_DASHBOARD_DATA = Path("dashboard/public/data")
_LOCAL_ARSENAL = Path(".frontier-pulse/arsenal")
_REPO_ARSENAL = Path("knowledge/arsenal")


def register_mcp_commands(commands) -> None:
    parser = commands.add_parser("mcp", help="query local snapshots over MCP")
    subcommands = parser.add_subparsers(dest="mcp_command", required=True)
    for name, handler, help_text in (
        ("serve", _serve, "start the read-only stdio server"),
        ("check", _check, "check the local manifests, snapshots and arsenal"),
    ):
        command = subcommands.add_parser(name, help=help_text)
        command.add_argument("--data-dir", type=Path, help="directory containing manifest.json")
        command.add_argument("--arsenal-dir", type=Path, help="directory containing personal cards")
        command.set_defaults(mcp_handler=handler)


def _discover(candidates: tuple[Path, ...], *parts: str) -> Path:
    for candidate in candidates:
        try:
            checked_path(candidate, parts)
        except FileNotFoundError:
            continue
        except (OSError, ReadError):
            # Keep the selected candidate so check can report the configuration error.
            pass
        return candidate
    return candidates[0]


def _paths(args: argparse.Namespace) -> tuple[Path, Path]:
    cwd = Path.cwd()
    package_parent = Path(__file__).absolute().parents[1]
    project = package_parent.parent if package_parent.name == "src" else cwd
    root = args.data_dir or os.environ.get("FRONTIER_PULSE_DATA_DIR")
    if root is None:
        root = _discover(
            (
                cwd / _LIVE_DATA,
                project / _LIVE_DATA,
                cwd / _DASHBOARD_DATA,
                cwd,
                project / _DASHBOARD_DATA,
            ),
            "manifest.json",
        )
    arsenal = args.arsenal_dir or os.environ.get("FRONTIER_PULSE_ARSENAL_DIR")
    if arsenal is None:
        arsenal = _discover((cwd / _LOCAL_ARSENAL, cwd / _REPO_ARSENAL, project / _REPO_ARSENAL))
    return Path(root).expanduser().absolute(), Path(arsenal).expanduser().absolute()


def _serve(snapshots: Snapshots, arsenal: Path) -> int:
    try:
        serve(Session(snapshots, arsenal), sys.stdin.buffer, sys.stdout.buffer)
    except KeyboardInterrupt:
        return 130
    return 0


def _check(snapshots: Snapshots, arsenal: Path) -> int:
    print(f"Data directory: {snapshots.root}")
    print("Tools: " + ", ".join(TOOLS))
    failed = False
    try:
        manifest = snapshots.manifest()
    except ReadError as error:
        print(f"Manifest: {error.code}")
        failed = True
    else:
        now = datetime.now(UTC)
        print("Domains: " + ", ".join(row["domain"] for row in manifest["domains"]))
        for entry in manifest["domains"]:
            print(entry["domain"])
            for module in MODULE_FIELDS:
                try:
                    snapshot = snapshots.module(entry, module)
                    ref = snapshots.reference(entry, module)
                    status = ref["status"]
                    stale_after = ref.get("stale_after")
                    expiry = (
                        f" [expired: stale_after={stale_after}]"
                        if stale_after is not None and now >= utc_time(stale_after)
                        else ""
                    )
                    print(f"  {module}: {status}{expiry} ({snapshot['generated_at']})")
                except ReadError as error:
                    print(f"  {module}: {error.code}")
                    failed = True
    try:
        cards = read_arsenal(arsenal)
    except ReadError as error:
        print(f"Arsenal: {error.code}")
        failed = True
    else:
        note = "" if cards["available"] else " (directory absent)"
        print(f"Arsenal: {len(cards['cards'])}{note}")
        for warning in cards["warnings"]:
            print(f"  {warning['code']}: {warning['count']}")
            failed = True
    return int(failed)


def run(args: argparse.Namespace) -> int:
    try:
        data_dir, arsenal_dir = _paths(args)
    except (OSError, RuntimeError):
        print("The configured local directory could not be resolved.", file=sys.stderr)
        return 1
    return args.mcp_handler(Snapshots(data_dir), arsenal_dir)
