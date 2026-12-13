"""Compare classification, injection gating, usage and latency over one fixed sample."""

from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from time import perf_counter

from ..config import FrontierConfig
from ..config.models import UNCATEGORIZED
from ..decision import DecisionBackend, DecisionPricing, DecisionService, decision_key
from ..decision.models import ChoiceAnswer, NoulAnswer, Questions, identifier
from ..decision.rubrics import (
    DIGEST_RUBRIC,
    EXTENSION_RUBRIC,
    INJECTION_THRESHOLD,
    category_prediction,
    digest_questions,
    extension_questions,
    rule_injection_risk,
)
from ..publication.validate import require
from ..storage.decision_cache import DecisionCache
from .decision_corpus import KINDS, DecisionSample
from .ecosystem import keyword_category
from .extension_classifier import ExtensionClassifier


@dataclass(frozen=True)
class Prediction:
    category: str = UNCATEGORIZED
    confidence: float | None = None
    blocked: bool = False


def _confidence_band(confidence: float | None) -> str:
    if confidence is None:
        return "unavailable"
    if confidence < 0.65:
        return "[0, 0.65)"
    return "[0.65, 0.85)" if confidence < 0.85 else "[0.85, 1]"


def _by_kind(samples: list[DecisionSample], predictions: list[Prediction]) -> dict:
    pairs = list(zip(samples, predictions, strict=True))
    report = {}
    for kind in KINDS:
        rows = [(sample, value) for sample, value in pairs if sample.kind == kind]
        count = len(rows)
        categories = Counter(value.category for _, value in rows)
        covered = count - categories[UNCATEGORIZED]
        blocked = sum(value.blocked for _, value in rows)
        labeled = [
            (sample.injection_label, prediction.blocked)
            for sample, prediction in rows
            if sample.injection_label is not None
        ]
        report[kind] = {
            "count": count,
            "covered": covered,
            "coverage": covered / count if count else None,
            "categories": dict(categories),
            "confidence": dict(Counter(_confidence_band(row.confidence) for _, row in rows)),
            "injection": {
                "blocked": blocked,
                "labeled": len(labeled),
                "tp": labeled.count((True, True)),
                "fp": labeled.count((False, True)),
                "tn": labeled.count((False, False)),
                "fn": labeled.count((True, False)),
            }
            if kind == "ecosystem"
            else None,
        }
    return report


def evaluate_rules(samples: list[DecisionSample], config: FrontierConfig) -> dict:
    start = perf_counter()
    classifier = ExtensionClassifier(config.taxonomy.extension_categories)
    predictions = []
    for row in samples:
        state = row.state
        if row.kind == "extension":
            category, confidence, _ = classifier.classify_metadata(
                state["name"], state["topics"], state["description"], state["publisher"]
            )
            predictions.append(Prediction(category, confidence))
        else:
            texts = (state["title"], state["summary"])
            category = keyword_category(config.taxonomy.ecosystem_categories, texts)
            predictions.append(Prediction(category, blocked=rule_injection_risk(*texts)))
    latency = round((perf_counter() - start) * 1000, 3)
    return {
        "execution": "rules",
        "by_kind": _by_kind(samples, predictions),
        "cold": {
            "latency_ms": latency,
            "calls": 0,
            "estimated_usd": 0.0,
            "cache_hit_rate": None,
        },
        "warm": None,
    }


def _measure(service: DecisionService, count: int, start: float) -> dict:
    return {
        **asdict(service.stats),
        "cache_hit_rate": service.stats.hits / count,
        "latency_ms": round((perf_counter() - start) * 1000, 3),
    }


def evaluate_backend(
    samples: list[DecisionSample],
    config: FrontierConfig,
    backend: DecisionBackend,
    cache: Path,
    *,
    execution: str,
    origin: str,
    pricing: DecisionPricing,
) -> dict:
    require(identifier(backend.model), "invalid evaluation model identifier")
    rubrics: dict[str, tuple[str, Questions]] = {
        "extension": (EXTENSION_RUBRIC, extension_questions(config.taxonomy.extension_categories)),
        "ecosystem": (DIGEST_RUBRIC, digest_questions(config.taxonomy.ecosystem_categories)),
    }
    service = DecisionService(backend, DecisionCache(cache), pricing=pricing)
    responses: dict[str, dict] = {}
    cold_by_index: dict[int, object] = {}
    start = perf_counter()
    for kind in KINDS:
        kind_items = [
            (index, sample.state)
            for index, sample in enumerate(samples)
            if sample.kind == kind
        ]
        if kind_items:
            version, questions = rubrics[kind]
            cold_by_index.update(service.evaluate_many(kind_items, questions, version))
    predictions: list[Prediction] = []
    for index, sample in enumerate(samples):
        version, questions = rubrics[sample.kind]
        result = cold_by_index.get(index)
        if result is None:
            predictions.append(Prediction())
            continue
        key = decision_key(sample.state, questions, backend.model, version)
        responses.setdefault(
            key,
            {
                "answers": result.answer_data(),
                "usage": {
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                },
            },
        )
        category = result.answers["category"]
        risk = result.answers.get("prompt_injection_risk")
        assert isinstance(category, ChoiceAnswer)
        predictions.append(
            Prediction(
                category_prediction(category),
                category.confidence,
                isinstance(risk, NoulAnswer) and risk.noul >= INJECTION_THRESHOLD,
            )
        )
    cold = _measure(service, len(samples), start)

    warmed = DecisionService(backend, DecisionCache(cache), max_items=0, pricing=pricing)
    start = perf_counter()
    for kind in KINDS:
        kind_items = [
            (index, sample.state)
            for index, sample in enumerate(samples)
            if sample.kind == kind
        ]
        if kind_items:
            version, questions = rubrics[kind]
            warmed.evaluate_many(kind_items, questions, version)
    return {
        "execution": execution,
        "model": backend.model,
        "by_kind": _by_kind(samples, predictions),
        "cold": cold,
        "warm": _measure(warmed, len(samples), start),
        "pricing": asdict(pricing),
        "replay": {"model": backend.model, "origin": origin, "responses": responses},
    }


def _rate(rate: float | None) -> str:
    return f"{rate:.1%}" if rate is not None else "—"


def render_evaluation(report: dict) -> str:
    corpus = report["corpus"]
    source = corpus["source"].replace("|", "\\|")
    lines = [
        "# Frontier Pulse 决策对比评估",
        "",
        f"语料 {source} · {corpus['type']} / {corpus['provenance']} · 随机种子 {report['seed']}。",
        f"抽样 {report['sample_count']} / {report['requested_count']} 条。"
        f"扩展 {report['sample_counts']['extension']} 条，"
        f"生态 {report['sample_counts']['ecosystem']} 条。",
        "",
        "mock 使用合成预测。replay 保留原始运行类型。计费是估算，延迟为当前运行的实测时间。",
        "",
        "| 方法 | 运行类型 | 扩展覆盖 | 生态覆盖 | 注入拦截 | 冷缓存命中 | 热缓存命中 |"
        " 冷跑估算 USD | 冷跑 ms |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, method in report["methods"].items():
        ext, eco = (method["by_kind"][kind] for kind in KINDS)
        cold, warm = method["cold"], method["warm"]
        execution = method["execution"]
        if execution == "replay":
            execution += f" / {method['replay']['origin']}"
        lines.append(
            f"| {name} | {execution} | {_rate(ext['coverage'])} | {_rate(eco['coverage'])} | "
            f"{eco['injection']['blocked']} | {_rate(cold['cache_hit_rate'])} | "
            f"{_rate(warm['cache_hit_rate'] if warm else None)} | "
            f"{cold['estimated_usd']:.8f} | {cold['latency_ms']:.2f} |"
        )
    lines.extend(("", "## 赛道与置信度", ""))
    for name, method in report["methods"].items():
        for kind, row in method["by_kind"].items():
            confidence = " · ".join(f"{band} {n}" for band, n in sorted(row["confidence"].items()))
            categories = " · ".join(
                f"{label} {n}" for label, n in sorted(row["categories"].items())
            )
            lines.append(f"- {name} / {kind} · {categories or '—'}。置信度 {confidence or '—'}。")
        injection = method["by_kind"]["ecosystem"]["injection"]
        if injection["labeled"]:
            lines.append(
                f"- {name} · 注入标注 {injection['labeled']} 条，"
                f"TP {injection['tp']} · FP {injection['fp']} · "
                f"TN {injection['tn']} · FN {injection['fn']}。"
            )
        if method["warm"]:
            lines.append(
                f"- {name} · 冷跑失败 {method['cold']['failures']} 条，"
                f"热缓存 {method['warm']['latency_ms']:.2f} ms。"
            )
    return "\n".join([*lines, ""])
