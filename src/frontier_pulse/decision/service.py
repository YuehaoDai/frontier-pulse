"""Cache-first inference, per-run budgets and aggregate counters."""

import math
import os
import sqlite3
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .models import (
    DecisionBackend,
    DecisionError,
    DecisionResult,
    Questions,
    canonical_state,
    decision_key,
    identifier,
    parse_result,
)

if TYPE_CHECKING:
    from ..storage.decision_cache import DecisionCache


@dataclass(frozen=True)
class DecisionPricing:
    input_usd_per_million: float = 0.042
    output_usd_per_million: float = 0.0

    @classmethod
    def from_env(cls) -> "DecisionPricing":
        def rate(name: str, fallback: float) -> float:
            try:
                value = float(os.getenv(name, str(fallback)))
            except ValueError:
                return fallback
            return value if math.isfinite(value) and 0 <= value <= 1_000_000 else fallback

        return cls(rate("JEV_INPUT_USD_PER_MILLION", 0.042), rate("JEV_OUTPUT_USD_PER_MILLION", 0))

    def estimate(self, result: DecisionResult) -> float:
        return (
            result.input_tokens * self.input_usd_per_million
            + result.output_tokens * self.output_usd_per_million
        ) / 1_000_000


@dataclass
class DecisionStats:
    calls: int = 0
    hits: int = 0
    failures: int = 0
    budget_skips: int = 0
    unavailable_skips: int = 0
    cache_errors: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_usd: float = 0.0
    batch_hits: int = 0
    last_http_status: int | None = None

    def summary(self) -> str:
        text = (
            f"calls={self.calls} hits={self.hits} batch_hits={self.batch_hits} "
            f"failures={self.failures} budget_skips={self.budget_skips} "
            f"unavailable_skips={self.unavailable_skips} cache_errors={self.cache_errors} "
            f"input_tokens={self.input_tokens} estimated_usd={self.estimated_usd:.8f}"
        )
        if self.last_http_status is not None:
            text += f" last_http_status={self.last_http_status}"
        return text


@dataclass
class DecisionService:
    backend: DecisionBackend
    cache: "DecisionCache"
    max_items: int | None = None
    pricing: DecisionPricing = field(default_factory=DecisionPricing.from_env)
    stats: DecisionStats = field(default_factory=DecisionStats, init=False)
    _unavailable: bool = field(default=False, init=False)
    _consecutive_transient_failures: int = field(default=0, init=False)

    def evaluate(
        self, state: dict, questions: Questions, rubric_version: str
    ) -> DecisionResult | None:
        model = self.backend.model
        try:
            if not identifier(model) or not identifier(rubric_version):
                raise DecisionError("invalid_configuration")
            key = decision_key(state, questions, model, rubric_version)
            cached = self.cache.read(key, questions)
        except (OSError, sqlite3.Error):
            self.stats.cache_errors += 1
            return None
        except (ValueError, RecursionError):
            self.stats.failures += 1
            return None
        if cached is not None:
            self.stats.hits += 1
            return cached
        if self._unavailable:
            self.stats.unavailable_skips += 1
            return None
        if self.max_items is not None and self.stats.calls >= self.max_items:
            self.stats.budget_skips += 1
            return None

        self.stats.calls += 1
        try:
            result = self.backend.decide(canonical_state(state), questions)
            result = parse_result(
                {
                    "answers": result.answer_data(),
                    "usage": {
                        "input_tokens": result.input_tokens,
                        "output_tokens": result.output_tokens,
                    },
                },
                questions,
            )
        except DecisionError as error:
            self.stats.failures += 1
            status_code = getattr(error, "status_code", None)
            if type(status_code) is int:
                self.stats.last_http_status = status_code
            countable = error.kind in ("network", "rate_limited", "overloaded", "http_error")
            self._consecutive_transient_failures = (
                self._consecutive_transient_failures + 1 if countable else 0
            )
            self._unavailable = (
                error.kind
                in ("authorization", "invalid_endpoint", "invalid_model", "invalid_request")
                or status_code in (401, 402, 403, 404)
                or self._consecutive_transient_failures >= 3
            )
            return None
        self._consecutive_transient_failures = 0
        cost = self.pricing.estimate(result)
        self.stats.input_tokens += result.input_tokens
        self.stats.output_tokens += result.output_tokens
        self.stats.estimated_usd += cost
        try:
            return self.cache.save(key, model, rubric_version, questions, result, cost)
        except (OSError, sqlite3.Error, ValueError):
            self.stats.cache_errors += 1
            return result
