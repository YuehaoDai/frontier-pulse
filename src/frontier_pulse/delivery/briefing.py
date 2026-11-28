"""Read the public alias and render a compact briefing for each platform."""

import json
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import yaml

from ..publication.schema import DigestFile, Manifest
from ..publication.validate import (
    _digest,
    alias_path,
    day_key,
    model,
    read_file,
    read_json,
    require,
    snapshot_path,
)


@dataclass(frozen=True)
class Paragraph:
    title: str
    summary: str = ""
    url: str | None = None


@dataclass(frozen=True)
class Briefing:
    domain: str
    snapshot_id: str
    date: str
    paragraphs: tuple[Paragraph, ...]

    @property
    def title(self) -> str:
        domain = self.domain if len(self.domain) <= 80 else self.domain[:79] + "…"
        return f"Frontier Pulse · {domain} · {self.date}"


def read_briefing(root: Path, domain: str | None, redact: Callable[[str], str]) -> Briefing:
    manifest = model(Manifest, read_json(read_file(root, "manifest.json")))
    selected = domain if domain is not None else manifest.default_domain
    entries = [entry for entry in manifest.domains if entry.domain == selected]
    require(len(entries) == 1, "delivery domain is absent or duplicated in manifest")
    entry = entries[0]
    reference = entry.modules.get("digest")
    require(reference is not None and reference.path is not None, "no published digest for domain")
    require(
        datetime.fromisoformat(reference.generated_at)
        <= datetime.fromisoformat(manifest.generated_at),
        "digest cannot be newer than manifest",
    )
    day = day_key(reference.generated_at, entry.timezone)
    path = alias_path(selected, manifest.default_domain, "digest")
    digest = model(DigestFile, read_json(read_file(root, path)))
    require(
        (digest.domain, digest.snapshot_id, digest.snapshot_date, digest.generated_at)
        == (selected, reference.snapshot_id, day, reference.generated_at)
        and reference.path == snapshot_path(selected, day, digest.snapshot_id, "digest"),
        "digest identity does not match manifest",
    )
    require(
        all(redact(value) == value for value in (selected, digest.snapshot_id)),
        "unsafe delivery identity",
    )
    # Use the same item, alert and evidence checks as the full publication validator.
    _digest(digest, {row.source_id for row in entry.source_health})

    def compact(text: str, limit: int) -> str:
        line = " ".join(redact(text).split())
        return line[: limit - 1] + "…" if len(line) > limit else line

    paragraphs = []
    if digest.executive_summary:
        paragraphs.append(Paragraph("当日总评", compact(digest.executive_summary, 480)))
    headline = "本次没有已验证的关键异动。" if not digest.alerts else ""
    paragraphs.append(Paragraph("关键异动", headline))
    for alert in digest.alerts:
        link = next(
            evidence.source_url for evidence in alert.evidence if evidence.kind == "primary"
        )
        paragraphs.append(
            Paragraph(
                compact(alert.title, 120),
                f"{compact(alert.summary, 200)}\n基线：{compact(alert.baseline, 100)}",
                link if redact(link) == link else None,
            )
        )
    paragraphs.append(Paragraph(f"今日精选（{len(digest.items)} 条）"))
    for item in digest.items:
        link = next(evidence.source_url for evidence in item.evidence if evidence.kind == "primary")
        summary = compact(item.summary_zh or item.summary, 360 if item.summary_zh else 240)
        if item.why_it_matters:
            summary += f"\n{compact(item.why_it_matters, 240)}"
        paragraphs.append(
            Paragraph(
                f"{item.rank}. {compact(item.title_zh or item.title, 120)}",
                summary,
                link if redact(link) == link else None,
            )
        )
    counts = Counter(row.status for row in entry.source_health)
    health = " · ".join(
        f"{name} {counts[status]}"
        for status, name in (
            ("ok", "正常"),
            ("degraded", "降级"),
            ("failed", "失败"),
            ("not_run", "未运行"),
        )
    )
    if reference.status == "stale":
        health += "\n沿用上次有效简报。"
    paragraphs.append(Paragraph("信源健康", health))
    return Briefing(selected, digest.snapshot_id, day, tuple(paragraphs))


def _markdown_text(text: str) -> str:
    text = escape(text, quote=False)
    return re.sub(r"([\\`*_{}\[\]#+!|~])", r"\\\1", text)


def _markdown_url(url: str) -> str:
    parts = urlsplit(url)
    path = quote(parts.path, safe="/:@%+-._~!$&*,;=")
    query = quote(parts.query, safe="/?&=:%+-._~!$*,;@")
    fragment = quote(parts.fragment, safe="/?&=:%+-._~!$*,;@")
    return urlunsplit((parts.scheme, parts.netloc, path, query, fragment))


def _markdown_parts(paragraph: Paragraph) -> list[str]:
    lines = [f"**{_markdown_text(paragraph.title)}**"]
    if paragraph.summary:
        lines.append(_markdown_text(paragraph.summary))
    if paragraph.url:
        lines.append(f"[一手证据]({_markdown_url(paragraph.url)})")
    return lines


def _telegram_parts(paragraph: Paragraph) -> list[str]:
    lines = [f"<b>{escape(paragraph.title)}</b>"]
    if paragraph.summary:
        lines.append(escape(paragraph.summary))
    if paragraph.url:
        lines.append(f'<a href="{escape(paragraph.url)}">一手证据</a>')
    return lines


def _batches[T, U](
    entries: Iterable[T],
    wrap: Callable[[list[T]], U],
    size: Callable[[U], int],
    limit: int,
) -> Iterable[U]:
    batch = []
    for entry in entries:
        if batch and size(wrap([*batch, entry])) > limit:
            yield wrap(batch)
            batch = []
        batch.append(entry)
    if batch:
        yield wrap(batch)


def _text_messages(
    title: str,
    paragraphs: tuple[Paragraph, ...],
    render: Callable[[Paragraph], list[str]],
    size: Callable[[str], int],
) -> Iterable[str]:
    def wrap(blocks: list[str]) -> str:
        return "\n\n".join([title, *blocks])

    def blocks() -> Iterable[str]:
        for paragraph in paragraphs:
            parts = render(paragraph)
            block = "\n".join(parts)
            if size(wrap([block])) <= 4096:
                yield block
            else:
                for part in parts:
                    # Keep every markup entity intact. Some URLs alone can exceed the budget.
                    yield part if size(wrap([part])) <= 4096 else "一手证据链接超过通道长度限制。"

    return _batches(blocks(), wrap, size, 4096)


def wecom(briefing: Briefing) -> list[dict]:
    messages = _text_messages(
        f"**{_markdown_text(briefing.title)}**",
        briefing.paragraphs,
        _markdown_parts,
        lambda text: len(text.encode("utf-8")),
    )
    return [{"msgtype": "markdown", "markdown": {"content": text}} for text in messages]


def telegram(briefing: Briefing) -> list[dict]:
    messages = _text_messages(
        f"<b>{escape(briefing.title)}</b>",
        briefing.paragraphs,
        _telegram_parts,
        lambda text: len(text.encode("utf-16-le")) // 2,
    )
    return [
        {"text": text, "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
        for text in messages
    ]


def feishu(briefing: Briefing) -> list[dict]:
    def wrap(rows: list[list[dict]]) -> dict:
        return {
            "msg_type": "post",
            "content": {
                "post": {
                    "zh_cn": {
                        "title": briefing.title,
                        "content": rows,
                    }
                }
            },
        }

    def paragraphs() -> Iterable[list[dict]]:
        for paragraph in briefing.paragraphs:
            parts = [{"tag": "text", "text": paragraph.title}]
            if paragraph.summary:
                parts.append({"tag": "text", "text": "\n" + paragraph.summary})
            if paragraph.url:
                parts.append({"tag": "a", "text": " 一手证据", "href": paragraph.url})
            yield parts

    def size(payload: dict) -> int:
        return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    # The webhook limit is 20 KB. Keep room for timestamp and signature.
    return list(_batches(paragraphs(), wrap, size, 19_000))


def heptabase(briefing: Briefing, *, cli: bool) -> list[dict]:
    body = [f"# {briefing.title}"]
    for paragraph in briefing.paragraphs:
        body.append("\n".join(_markdown_parts(paragraph)))
    markdown = "\n\n".join(body) + "\n"
    if not cli:
        front = yaml.safe_dump(
            {
                "title": briefing.title,
                "date": briefing.date,
                "domain": briefing.domain,
                "snapshot_id": briefing.snapshot_id,
                "tags": ["frontier-pulse", briefing.domain],
            },
            allow_unicode=True,
            sort_keys=False,
        )
        markdown = f"---\n{front}---\n\n{markdown}"
    return [{"markdown": markdown}]
