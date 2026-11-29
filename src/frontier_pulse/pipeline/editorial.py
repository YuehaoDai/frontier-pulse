"""Shared exclusion rules for public ecosystem events and briefing candidates."""

import re
import unicodedata
from urllib.parse import unquote, urlsplit

from ..collectors.ecosystem.github import prerelease

_FINANCE = re.compile(
    r"\b(?:series[\s-]+[a-g]|funding[\s-]+round|valuation|fundrais(?:e|ing)|"
    r"venture funding|to acquire|acquired by|acquisition|merger)\b"
    r"|\brais(?:es?|ed)\s*\$|融资|估值|并购|收购", re.I,
)
_CONSUMER = re.compile(
    r"\b(?:custom[\s-]+beard[\s-]+design|face[\s-]+shape)\b|定制胡须|脸型测试", re.I,
)
_RELEASE = re.compile(
    r"\b(?:releas(?:e[sd]?|ing)|launch(?:es|ed)?|publish(?:es|ed)?|introduc(?:e[sd]?|ing)|"
    r"unveil(?:s|ed)?|open[\s-]+sourc(?:es?|ed|ing))\b|发布|推出|开放权重|开源", re.I,
)
_TECH = re.compile(
    r"\b(?:llms?|(?:language|reasoning|open[\s-]+weight|foundation|frontier|ai) models?|"
    r"model weights|(?:inference|open[\s-]+source) framework|sdk|open[\s-]+source library)\b"
    r"|大模型|语言模型|推理模型|模型权重|推理框架|开源(?:框架|库|工具)", re.I,
)
_SEMVER = re.compile(r"(?<![\w.])v?[0-9]+\.[0-9]+\.([0-9]+)(?![\d.])", re.I)
_PRERELEASE_TITLE = re.compile(
    r"\b(?:alpha|beta|rc|nightly|canary|dev|preview)"
    r"(?:(?:[ ._-]?\d+)\b|\b[)\]!?。]*\s*$|\b\s+(?:release|build)\b)"
    r"|\brelease candidate\b", re.I,
)
_PATCH_SIGNAL = re.compile(
    r"\b(?:CVE-\d{4}-\d+|security (?:fix|patch|update|hardening|vulnerabilit\w*)|"
    r"vulnerabilit\w*|breaking changes?|incompatible|major (?:features?|capabilit\w*)|"
    r"(?:add(?:s|ed)?|introduc\w+|new) (?:support\b|streaming\b|tool call\w*|"
    r"multimodal\b|voice\b|vision\b|reasoning\b|capabilit\w*|authentication\b)|"
    r"(?:support(?:s|ed)?|enable[sd]?) (?:the )?(?:MCP|HTTP/\d|OAuth|WebSocket|gRPC)\b|"
    r"(?:significant(?:ly)?|substantial(?:ly)?|major) (?:\w+ ){0,3}"
    r"(?:performance|latency|throughput|speed)\b|"
    r"(?:latency|throughput|performance|speed|faster|slower)\b[^.\n]{0,36}\d\s*[%×x]|"
    r"\d\s*[%×x][^.\n]{0,18}\b(?:faster|lower latency|higher throughput)\b)"
    r"|安全(?:修复|补丁|更新|漏洞)|漏洞|破坏性变更|不兼容|性能(?:显著|大幅)|显著提升|"
    r"新增(?:支持|重要|核心|能力|协议|流式|工具调用|多模态)|支持.{0,14}协议",
    re.I,
)


def release_tag(url: str) -> str | None:
    parts = urlsplit(url)
    if parts.hostname == "github.com" and "/releases/tag/" in parts.path:
        return unquote(parts.path.partition("/releases/tag/")[2])
    return None


def patch_number(version: str) -> int | None:
    match = _SEMVER.search(version)
    return int(match[1]) if match else None


def is_release_noise(
    title: str, summary: str, version: str | None, highlights=(), *, release: bool,
) -> bool:
    if prerelease(version or "") or prerelease(title) or _PRERELEASE_TITLE.search(title):
        return True
    if not release:
        return False
    patch = patch_number(version or "")
    if patch is None:
        patch = patch_number(title)
    return bool(patch and not has_patch_signal(title, summary, highlights))


def has_patch_signal(title: str, summary: str, highlights=()) -> bool:
    return any(_PATCH_SIGNAL.search(text) for text in (title, summary, *highlights))


def is_editorial_noise(title: str, summary: str) -> bool:
    fields = [unicodedata.normalize("NFKC", value) for value in (title, summary)]
    if any(_CONSUMER.search(value) for value in fields):
        return True
    if not any(_FINANCE.search(value) for value in fields):
        return False
    clauses = (part for value in fields for part in re.split(r"[。！？!?;；\n]|(?<=\.)\s", value))
    return not any(_RELEASE.search(part) and _TECH.search(part) for part in clauses)
