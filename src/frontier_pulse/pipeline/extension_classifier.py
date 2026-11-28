"""Deterministic, taxonomy-driven classification for extension metadata."""

import re
import unicodedata
from collections.abc import Sequence

from ..collectors.extensions.models import ExtensionItem
from ..config.models import Category


def _words(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold()))


class ExtensionClassifier:
    def __init__(self, categories: Sequence[Category]) -> None:
        self.categories = tuple(
            (
                category.id,
                tuple(
                    (keyword, normalized)
                    for keyword in category.keywords
                    if (normalized := _words(keyword))
                ),
            )
            for category in categories
        )

    def classify(self, item: ExtensionItem) -> ExtensionItem:
        fields = (
            ("名称", 4, _words(item.name)),
            ("上游标签", 3, _words(" ".join(item.topics))),
            ("简介", 2, _words(item.description)),
            ("发布者", 1, _words(item.publisher)),
        )
        scored = []
        for category, keywords in self.categories:
            score = 0
            reasons = []
            used = set()
            for keyword, term in keywords:
                if term in used:
                    continue
                used.add(term)
                for field, weight, value in fields:
                    # Space boundaries avoid matching ASCII abbreviations inside other words.
                    match = f" {term} " in f" {value} " if term.isascii() else term in value
                    if match:
                        score += weight
                        reasons.append(f"{field}命中「{keyword}」")
                        break
            scored.append((score, category, tuple(reasons)))

        scored.sort(key=lambda result: result[0], reverse=True)
        score, category, reasons = scored[0]
        runner_up = scored[1][0] if len(scored) > 1 else 0
        return item.model_copy(
            update={
                "category": category,
                "category_confidence": round(score / (score + runner_up + 2), 3),
                "category_reasons": reasons or ("暂无词表命中，使用配置中的首个分类",),
            }
        )
