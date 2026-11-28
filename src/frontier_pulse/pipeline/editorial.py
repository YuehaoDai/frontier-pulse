"""Shared exclusion rules for public ecosystem events and briefing candidates."""

import re
import unicodedata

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


def is_editorial_noise(title: str, summary: str) -> bool:
    fields = [unicodedata.normalize("NFKC", value) for value in (title, summary)]
    if any(_CONSUMER.search(value) for value in fields):
        return True
    if not any(_FINANCE.search(value) for value in fields):
        return False
    clauses = (part for value in fields for part in re.split(r"[。！？!?;；\n]|(?<=\.)\s", value))
    return not any(_RELEASE.search(part) and _TECH.search(part) for part in clauses)
