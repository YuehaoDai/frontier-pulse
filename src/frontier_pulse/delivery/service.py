"""Resolve independent channels and record only acknowledged deliveries."""

import base64
import hmac
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from html import unescape
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qsl, quote, quote_plus, unquote, urlsplit

import httpx

from . import briefing as formats
from .briefing import Briefing, read_briefing
from .ledger import send_pending
from .transport import DeliveryError, post_json, webhook_endpoint

CHANNELS = ("feishu", "wecom", "telegram", "heptabase")
_CREDENTIALS = (
    "FEISHU_WEBHOOK_URL",
    "FEISHU_WEBHOOK_SECRET",
    "WECOM_WEBHOOK_URL",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
)


@dataclass(frozen=True)
class DeliveryResult:
    channel: str
    status: str
    domain: str | None = None
    snapshot_id: str | None = None
    parts: int = 0
    detail: str | None = None
    preview: list[dict] | None = None


def _redactor(secrets: dict[str, str]) -> Callable[[str], str]:
    values = {value for value in secrets.values() if value}
    for name in ("FEISHU_WEBHOOK_URL", "WECOM_WEBHOOK_URL"):
        try:
            url = urlsplit(secrets[name])
            parts = [url.path.rsplit("/", 1)[-1], *(value for _, value in parse_qsl(url.query))]
        except ValueError:
            continue
        values.update(value for value in parts if len(value) >= 8)
    telegram_token = secrets.get("TELEGRAM_BOT_TOKEN", "")
    if telegram_token:
        values.add(f"bot{telegram_token}")
        telegram_secret = telegram_token.partition(":")[2]
        if len(telegram_secret) >= 8:
            values.add(telegram_secret)
    variants = {
        variant
        for value in values
        for variant in (
            value,
            unquote(value),
            quote(value, safe=""),
            quote_plus(value, safe=""),
        )
    }
    if not variants:
        return lambda value: value
    pattern = re.compile("|".join(map(re.escape, sorted(variants, key=len, reverse=True))))

    def redact(value: str) -> str:
        cleaned = pattern.sub("[redacted]", value)
        # A source can contain alternate percent escapes or HTML entities for the same secret.
        return "[redacted]" if pattern.search(unquote(unescape(cleaned))) else cleaned

    return redact


def _signed(payload: dict, secret: str) -> dict:
    if not secret:
        return payload
    timestamp = str(int(time.time()))
    digest = hmac.digest(f"{timestamp}\n{secret}".encode(), b"", "sha256")
    return payload | {"timestamp": timestamp, "sign": base64.b64encode(digest).decode("ascii")}


def _feishu_ok(response: dict) -> bool:
    code = response.get("code", response.get("StatusCode"))
    return type(code) is int and code == 0


def _wecom_ok(response: dict) -> bool:
    code = response.get("errcode")
    return type(code) is int and code == 0


def _send_remote(
    client: httpx.Client,
    channel: str,
    secrets: dict[str, str],
    payload: dict,
) -> None:
    if channel == "feishu":
        endpoint = webhook_endpoint(secrets["FEISHU_WEBHOOK_URL"])
        post_json(client, endpoint, _signed(payload, secrets["FEISHU_WEBHOOK_SECRET"]), _feishu_ok)
    elif channel == "wecom":
        endpoint = webhook_endpoint(secrets["WECOM_WEBHOOK_URL"])
        post_json(client, endpoint, payload, _wecom_ok)
    else:
        token = secrets["TELEGRAM_BOT_TOKEN"]
        if not re.fullmatch(r"[A-Za-z0-9_:-]+", token):
            raise DeliveryError("invalid Telegram bot token")
        endpoint = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = payload | {"chat_id": secrets["TELEGRAM_CHAT_ID"]}
        post_json(client, endpoint, payload, lambda response: response.get("ok") is True)


def _create_heptabase_note(markdown: str) -> None:
    executable = shutil.which("heptabase")
    if executable is None:
        raise DeliveryError("Heptabase CLI is unavailable")
    environment = {name: value for name, value in os.environ.items() if name not in _CREDENTIALS}
    try:
        with TemporaryDirectory(prefix="frontier-pulse-note-") as directory:
            path = Path(directory) / "briefing.md"
            path.write_text(markdown, encoding="utf-8", newline="\n")
            result = subprocess.run(
                [executable, "note", "create", "--content-file", path.name],
                cwd=directory,
                env=environment,
                capture_output=True,
                timeout=30,
                check=False,
            )
        response = json.loads(result.stdout) if result.returncode == 0 else None
        if (
            isinstance(response, dict)
            and response.get("id")
            and response.get("status") != "failed"
            and "failureReasonCode" not in response
        ):
            return
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        pass
    raise DeliveryError("Heptabase CLI did not confirm note creation")


def _export_heptabase(path: Path, markdown: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent, prefix=".pulse-note-") as directory:
        temporary = Path(directory) / "briefing.md"
        temporary.write_text(markdown, encoding="utf-8", newline="\n")
        temporary.replace(path)


def _deliver_channel(
    channel: str,
    brief: Briefing,
    payloads: list[dict],
    ledger: Path,
    secrets: dict[str, str],
    *,
    force: bool,
    export_dir: Path | None,
    heptabase_cli: bool,
) -> bool:
    key = (channel, brief.domain, brief.snapshot_id)
    if channel == "heptabase":
        if heptabase_cli:
            return send_pending(
                ledger,
                key,
                payloads,
                lambda note: _create_heptabase_note(note["markdown"]),
                force=force,
            )
        if export_dir is None:
            raise DeliveryError("Heptabase export directory is unavailable")
        path = export_dir / f"{brief.domain}-{brief.date}-{brief.snapshot_id}.md"
        if path.resolve() == ledger.resolve():
            raise DeliveryError("Heptabase export and ledger require different paths")
        return send_pending(
            ledger,
            key,
            payloads,
            lambda note: _export_heptabase(path, note["markdown"]),
            force=force,
        )
    with httpx.Client(timeout=10) as client:
        return send_pending(
            ledger,
            key,
            payloads,
            lambda payload: _send_remote(
                client,
                channel,
                secrets,
                payload,
            ),
            force=force,
        )


def deliver(
    root: Path,
    *,
    ledger: Path,
    channels: Sequence[str] = CHANNELS,
    domain: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    export_dir: Path | None = None,
    heptabase_cli: bool = False,
) -> list[DeliveryResult]:
    secrets = {name: os.getenv(name, "").strip() for name in _CREDENTIALS}
    configured_dir = os.getenv("HEPTABASE_EXPORT_DIR", "").strip()
    if export_dir is None and configured_dir:
        export_dir = Path(configured_dir)
    enabled = {
        "feishu": bool(secrets["FEISHU_WEBHOOK_URL"]),
        "wecom": bool(secrets["WECOM_WEBHOOK_URL"]),
        "telegram": bool(secrets["TELEGRAM_BOT_TOKEN"] and secrets["TELEGRAM_CHAT_ID"]),
        "heptabase": heptabase_cli or export_dir is not None,
    }
    channels = tuple(dict.fromkeys(channels))
    if not dry_run and not any(enabled[channel] for channel in channels):
        return [DeliveryResult(channel, "skipped_unconfigured") for channel in channels]
    brief = read_briefing(root, domain, _redactor(secrets))
    render = {
        "feishu": formats.feishu,
        "wecom": formats.wecom,
        "telegram": formats.telegram,
        "heptabase": lambda source: formats.heptabase(source, cli=heptabase_cli),
    }
    results = []
    for channel in channels:
        if not enabled[channel] and not dry_run:
            results.append(DeliveryResult(channel, "skipped_unconfigured"))
            continue
        identity = {
            "domain": brief.domain,
            "snapshot_id": brief.snapshot_id,
        }
        try:
            payloads = render[channel](brief)
            identity["parts"] = len(payloads)
            if dry_run:
                if channel == "telegram":
                    payloads = [value | {"chat_id": "[redacted]"} for value in payloads]
                if channel == "feishu" and secrets["FEISHU_WEBHOOK_SECRET"]:
                    payloads = [
                        value | {"timestamp": "[generated on send]", "sign": "[redacted]"}
                        for value in payloads
                    ]
                status = "dry_run" if enabled[channel] else "skipped_unconfigured"
                results.append(DeliveryResult(channel, status, **identity, preview=payloads))
                continue
            sent = _deliver_channel(
                channel,
                brief,
                payloads,
                ledger,
                secrets,
                force=force,
                export_dir=export_dir,
                heptabase_cli=heptabase_cli,
            )
            status = "sent" if sent else "skipped_duplicate"
            results.append(DeliveryResult(channel, status, **identity))
        except DeliveryError as error:
            results.append(DeliveryResult(channel, "failed", **identity, detail=str(error)))
        except (OSError, ValueError, sqlite3.Error, httpx.HTTPError, httpx.InvalidURL):
            results.append(DeliveryResult(channel, "failed", **identity, detail="delivery failed"))
    return results
