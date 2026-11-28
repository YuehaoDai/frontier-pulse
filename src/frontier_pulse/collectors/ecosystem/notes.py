"""Extract plain text from repository documentation and changelogs."""

import re
from html import unescape

from ...public_data import clean_text

_HTML_NOISE = re.compile(
    r"<!--.*?(?:-->|$)|<(script|style|svg)\b[^>]*>.*?(?:</\1\s*>|$)", re.S | re.I,
)
_IMAGE = re.compile(r"\[!\[[^\]]*\]\([^)\n]*\)\]\([^)\n]*\)|!\[[^\]]*\]\([^)\n]*\)")
_LINK = re.compile(r"\[([^\]\n]+)\](?:\([^)\n]*\)|\[[^\]\n]*\])")
_NOISE = re.compile(
    r"^(?:merge (?:pull request|branch)|full changelog\b|new contributors\b|compare changes\b|"
    r"(?:what.s changed|release notes|breaking changes|new features|bug fixes)\s*[:.!]?\s*$|"
    r"v?\d+\.\d+(?:\.\d+)?(?:\s*[-–]\s*\d{4}-\d\d-\d\d)?\s*$|"
    r"promote\b.*\bto (?:prod(?:uction)?|staging)\b|"
    r"(?:release|bump version(?: to)?)\s+v?\d|"
    r"(?:chore(?:\([\w-]+\))?:\s*)?(?:bump|update)\b.*\b(?:dependency|dependencies|lockfile)\b)",
    re.I,
)


def note_lines(body: object) -> list[str]:
    if not isinstance(body, str):
        return []
    text = _HTML_NOISE.sub("", body)
    text = re.sub(r"</(?:p|li|div|h[1-6])\s*>|<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</?[a-zA-Z][^>\n]*>", "", text)
    text = _IMAGE.sub("", text)
    text = _LINK.sub(r"\1", text)
    result = []
    fence = None
    for raw in text.splitlines():
        line = raw.strip()
        marker = re.match(r"^(\x60{3,}|~{3,})", line)
        if marker:
            key = marker[1][0]
            fence = None if fence == key else fence or key
            continue
        if fence or line.startswith(("|", "> [!", "[!")) or re.match(r"^\[[^\]]+\]:", line):
            continue
        line = re.sub(r"^>\s*|^#{1,6}\s+|^(?:[-*+]|\d+\.)\s+", "", line)
        line = re.sub(r"\s+(?:by @[\w-]+|in https?://).*?$", "", line)
        line = re.sub(r"\bhttps?://\S+", "", line)
        line = re.sub(r"\s*\(#\d+(?:,\s*#\d+)*\)?\s*$", "", line)
        line = re.sub(r"(\*\*|__|~~)(.*?)\1", r"\2", line).replace("\x60", "")
        line = clean_text(unescape(line), 600)
        if re.search(r"\w", line):
            result.append(line)
    return result


def release_highlights(body: object) -> list[str]:
    lines = dict.fromkeys(note_lines(body))
    return [
        line for line in lines
        if len(line) >= 14 and len(re.findall(r"[\w]+", line)) >= 3 and not _NOISE.search(line)
    ][:3]
