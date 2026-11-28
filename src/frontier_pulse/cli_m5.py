"""CLI commands for digest delivery and the local tool evaluation library."""

import argparse
import json
import sqlite3
import sys
from dataclasses import asdict
from pathlib import Path

from .arsenal.cards import STATUSES, ArsenalError, Card, Library, card_markdown
from .arsenal.dashboard import export_dashboard, import_dashboard
from .delivery.service import CHANNELS, deliver
from .publication.validate import PublishError

_LOCAL = Path(".frontier-pulse")
_CARD_FIELDS = (
    "name",
    "category",
    "status",
    "verdict",
    "pros",
    "cons",
    "tested_at",
    "version",
    "source_url",
    "tags",
    "notes",
)


def _json(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _deliver(args: argparse.Namespace) -> int:
    results = deliver(
        args.out_dir,
        ledger=args.ledger,
        channels=args.channel or CHANNELS,
        domain=args.domain,
        dry_run=args.dry_run,
        force=args.force,
        export_dir=args.heptabase_dir,
        heptabase_cli=args.heptabase_cli,
    )
    _json([asdict(row) for row in results])
    return int(any(row.status == "failed" for row in results))


def _card_summary(card: Card) -> dict:
    return card.model_dump(
        include={
            "domain",
            "tool_id",
            "name",
            "category",
            "status",
            "tested_at",
            "version",
            "updated_at",
        }
    )


def _upsert(library: Library, args: argparse.Namespace) -> None:
    changes = {
        field: value for field in _CARD_FIELDS if (value := getattr(args, field)) is not None
    }
    _json(_card_summary(library.upsert(args.domain, args.tool_id, changes)))


def _status(library: Library, args: argparse.Namespace) -> None:
    card = library.upsert(args.domain, args.tool_id, {"status": args.status}, existing=True)
    _json(_card_summary(card))


def _show(library: Library, args: argparse.Namespace) -> None:
    record = library.read(args.domain, args.tool_id)
    if record is None:
        raise ArsenalError("card not found")
    print(card_markdown(*record), end="")


def _list(library: Library, args: argparse.Namespace) -> None:
    if args.status is not None and args.status not in STATUSES:
        raise ArsenalError("invalid status filter")
    keyword = (args.keyword or "").casefold()
    rows = []
    for card, body in library.cards(args.domain):
        if args.status is not None and card.status != args.status:
            continue
        if args.category is not None and card.category.casefold() != args.category.casefold():
            continue
        text = " ".join(
            (
                card.tool_id,
                card.name,
                card.category,
                card.verdict,
                card.notes,
                body,
                card.version or "",
                *card.pros,
                *card.cons,
                *card.tags,
            )
        )
        if keyword in text.casefold():
            rows.append(_card_summary(card))
    _json(rows)


def _export(library: Library, args: argparse.Namespace) -> None:
    _json({"exported": export_dashboard(library, args.out)})


def _import(library: Library, args: argparse.Namespace) -> None:
    _json({"updated": import_dashboard(library, args.input)})


def _arsenal(args: argparse.Namespace) -> int:
    args.arsenal_handler(Library(args.cards_dir), args)
    return 0


def run(args: argparse.Namespace) -> int:
    try:
        return args.m5_handler(args)
    except (ArsenalError, PublishError) as error:
        print(error, file=sys.stderr)
    except (OSError, ValueError, OverflowError, sqlite3.Error):
        print("M5 operation failed", file=sys.stderr)
    return 1


def register_m5_commands(commands) -> None:
    delivery = commands.add_parser("deliver", help="send or preview a published digest")
    delivery.set_defaults(m5_handler=_deliver)
    delivery.add_argument("--out-dir", type=Path, default=_LOCAL / "published")
    delivery.add_argument("--ledger", type=Path, default=_LOCAL / "delivery.sqlite3")
    delivery.add_argument(
        "--domain", help="domain from the manifest (defaults to its default domain)"
    )
    delivery.add_argument(
        "--channel", choices=CHANNELS, action="append", help="repeat to select channels"
    )
    delivery.add_argument(
        "--dry-run", action="store_true", help="preview payloads without side effects"
    )
    delivery.add_argument("--force", action="store_true", help="resend all parts for the snapshot")
    heptabase = delivery.add_mutually_exclusive_group()
    heptabase.add_argument("--heptabase-dir", type=Path, help="export a Markdown note")
    heptabase.add_argument(
        "--heptabase-cli", action="store_true", help="create a note in the running app"
    )

    arsenal = commands.add_parser("arsenal", help="manage private tool evaluation cards")
    arsenal.set_defaults(m5_handler=_arsenal)
    arsenal.add_argument("--cards-dir", type=Path, default=_LOCAL / "arsenal")
    operations = arsenal.add_subparsers(required=True)
    upsert = operations.add_parser("upsert", help="create or edit a card")
    status = operations.add_parser("status", help="change the status of an existing card")
    show = operations.add_parser("show", help="read a card with its private notes")
    for command, handler in ((upsert, _upsert), (status, _status), (show, _show)):
        command.set_defaults(arsenal_handler=handler)
        command.add_argument("tool_id")
        command.add_argument("--domain", default="ai")
    for field in (
        "name",
        "category",
        "status",
        "verdict",
        "tested-at",
        "version",
        "source-url",
        "notes",
    ):
        upsert.add_argument(f"--{field}")
    for field in ("pro", "con", "tag"):
        upsert.add_argument(f"--{field}", dest=f"{field}s", action="append")
    status.add_argument("status")

    listing = operations.add_parser("list", help="search cards without displaying private notes")
    listing.set_defaults(arsenal_handler=_list)
    for field in ("domain", "status", "category", "keyword"):
        listing.add_argument(f"--{field}")
    export = operations.add_parser(
        "export-dashboard", help="export browser localStorage status entries"
    )
    export.set_defaults(arsenal_handler=_export)
    export.add_argument("--out", type=Path, required=True)
    sync = operations.add_parser(
        "import-dashboard", help="merge newer browser localStorage statuses"
    )
    sync.set_defaults(arsenal_handler=_import)
    sync.add_argument("--in", dest="input", type=Path, required=True)
