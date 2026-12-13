"""Keyword classification with optional semantic completion of uncovered extensions."""

import re
import unicodedata
from collections.abc import Sequence

from ..collectors.extensions.models import (
    JEV_CATEGORY_REASON,
    NO_CATEGORY_MATCH,
    ExtensionItem,
    ExtensionSourceResult,
)
from ..config.models import UNCATEGORIZED, Category
from ..decision import DecisionService
from ..decision.models import ChoiceAnswer, Questions
from ..decision.rubrics import EXTENSION_RUBRIC, category_prediction, extension_questions
from .extension_analytics import group_extensions

DEFAULT_JEV_MAX_ITEMS = 32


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
        category, confidence, reasons = self.classify_metadata(
            item.name, item.topics, item.description, item.publisher
        )
        return item.model_copy(
            update={
                "category": category,
                "category_confidence": confidence,
                "category_reasons": reasons,
            }
        )

    def classify_metadata(
        self, name: str, topics: Sequence[str], description: str, publisher: str
    ) -> tuple[str, float, tuple[str, ...]]:
        fields = (
            ("名称", 4, _words(name)),
            ("上游标签", 3, _words(" ".join(topics))),
            ("简介", 2, _words(description)),
            ("发布者", 1, _words(publisher)),
        )
        scored = []
        for category, keywords in self.categories:
            score = 0
            reasons = []
            publisher_reasons = []
            used = set()
            for keyword, term in keywords:
                if term in used:
                    continue
                used.add(term)
                for field, weight, value in fields:
                    # Space boundaries avoid matching ASCII abbreviations inside other words.
                    match = f" {term} " in f" {value} " if term.isascii() else term in value
                    if match:
                        reason = f"{field}命中「{keyword}」"
                        if field == "发布者":
                            publisher_reasons.append(reason)
                        else:
                            score += weight
                            reasons.append(reason)
                        break
            if score:
                scored.append(
                    (score + len(publisher_reasons), category, tuple(reasons + publisher_reasons))
                )

        if not scored:
            return UNCATEGORIZED, 0.0, (NO_CATEGORY_MATCH,)
        scored.sort(key=lambda result: result[0], reverse=True)
        score, category, reasons = scored[0]
        runner_up = scored[1][0] if len(scored) > 1 else 0
        return category, round(score / (score + runner_up + 2), 3), reasons


def extension_state(item: ExtensionItem) -> dict:
    return {
        "domain": item.domain,
        "name": item.name,
        "description": item.description,
        "publisher": item.publisher,
        "topics": sorted(dict.fromkeys(item.topics))[:30],
    }


def _apply_category(item: ExtensionItem, result) -> ExtensionItem:
    answer = result.answers["category"] if result else None
    if isinstance(answer, ChoiceAnswer) and (category := category_prediction(answer)) != (
        UNCATEGORIZED
    ):
        return item.model_copy(
            update={
                "category": category,
                "category_confidence": answer.confidence,
                "category_reasons": (NO_CATEGORY_MATCH, JEV_CATEGORY_REASON),
            }
        )
    return item


def _complete_category(
    item: ExtensionItem, decision: DecisionService, questions: Questions
) -> ExtensionItem:
    evaluated = decision.evaluate(extension_state(item), questions, EXTENSION_RUBRIC)
    return _apply_category(item, evaluated)


def classify_extension_results(
    categories: Sequence[Category],
    results: Sequence[ExtensionSourceResult],
    decision: DecisionService | None = None,
) -> tuple[ExtensionSourceResult, ...]:
    rules = ExtensionClassifier(categories)
    classified = [list(map(rules.classify, result.items)) for result in results]
    if decision is not None:
        questions = extension_questions(categories)
        positions = {
            id(item): (i, j) for i, rows in enumerate(classified) for j, item in enumerate(rows)
        }
        groups = group_extensions([item for rows in classified for item in rows])
        targets: list[tuple[tuple[int, int], ExtensionItem]] = []
        for _, group in sorted(groups.items()):
            if any(item.category != UNCATEGORIZED for item in group):
                continue
            item = min(
                group, key=lambda row: (not row.description, row.source_id, row.canonical_id)
            )
            targets.append((positions[id(item)], item))
        if hasattr(decision, "evaluate_many"):
            answers = decision.evaluate_many(
                [(pos, extension_state(item)) for pos, item in targets],
                questions,
                EXTENSION_RUBRIC,
            )
            for (i, j), item in targets:
                classified[i][j] = _apply_category(item, answers.get((i, j)))
        else:
            for (i, j), item in targets:
                classified[i][j] = _complete_category(item, decision, questions)
    return tuple(
        result.model_copy(update={"items": tuple(items)})
        for result, items in zip(results, classified, strict=True)
    )
