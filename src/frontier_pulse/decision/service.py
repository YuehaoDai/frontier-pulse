"""Cache-first inference, per-run budgets and aggregate counters."""

import math
import os
import sqlite3
from collections.abc import Hashable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from threading import Lock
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

_DEFAULT_CONCURRENCY = 6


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

    def summary(self) -> str:
        return (
            f"calls={self.calls} hits={self.hits} batch_hits={self.batch_hits} "
            f"failures={self.failures} budget_skips={self.budget_skips} "
            f"unavailable_skips={self.unavailable_skips} cache_errors={self.cache_errors} "
            f"input_tokens={self.input_tokens} estimated_usd={self.estimated_usd:.8f}"
        )


@dataclass
class DecisionService:
    backend: DecisionBackend
    cache: "DecisionCache"
    max_items: int | None = None
    pricing: DecisionPricing = field(default_factory=DecisionPricing.from_env)
    stats: DecisionStats = field(default_factory=DecisionStats, init=False)
    _unavailable: bool = field(default=False, init=False)
    _consecutive_transient_failures: int = field(default=0, init=False)

    def _record_failure(self, error: DecisionError) -> None:
        self.stats.failures += 1
        transient = error.kind in ("network", "rate_limited", "overloaded")
        self._consecutive_transient_failures = (
            self._consecutive_transient_failures + 1 if transient else 0
        )
        self._unavailable = (
            error.kind in ("authorization", "invalid_endpoint", "invalid_request")
            or self._consecutive_transient_failures >= 3
        )

    def _decide_and_validate(self, canonical: object, questions: Questions) -> DecisionResult:
        assert isinstance(canonical, dict)
        result = self.backend.decide(canonical, questions)
        return parse_result(
            {
                "answers": result.answer_data(),
                "usage": {
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                },
            },
            questions,
        )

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
            result = self._decide_and_validate(canonical_state(state), questions)
        except DecisionError as error:
            self._record_failure(error)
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

    def evaluate_many[K: Hashable](
        self,
        items: Sequence[tuple[K, dict]],
        questions: Questions,
        rubric_version: str,
        *,
        max_workers: int = _DEFAULT_CONCURRENCY,
    ) -> dict[K, DecisionResult | None]:
        if not items:
            return {}
        if not hasattr(self.cache, "read_raw_many") or not hasattr(self.cache, "save_many"):
            return {
                item_id: self.evaluate(state, questions, rubric_version)
                for item_id, state in items
            }
        model = self.backend.model
        if not identifier(model) or not identifier(rubric_version):
            self.stats.failures += len(items)
            return {item_id: None for item_id, _ in items}

        results: dict[K, DecisionResult | None] = {}
        prepared: list[tuple[K, str, dict]] = []
        for item_id, state in items:
            try:
                canonical = canonical_state(state)
                assert isinstance(canonical, dict)
                key = decision_key(canonical, questions, model, rubric_version)
                prepared.append((item_id, key, canonical))
            except (ValueError, RecursionError):
                self.stats.failures += 1
                results[item_id] = None

        if not prepared:
            return results

        try:
            raw_cached = self.cache.read_raw_many([key for _, key, _ in prepared])
        except (OSError, sqlite3.Error):
            self.stats.cache_errors += len(prepared)
            for item_id, _, _ in prepared:
                results[item_id] = None
            return results

        pending: list[tuple[K, str, dict]] = []
        seen_pending_keys: set[str] = set()
        duplicate_waiters: list[tuple[K, str]] = []
        for item_id, key, canonical in prepared:
            if key in raw_cached:
                raw_json, tokens = raw_cached[key]
                try:
                    decoded = self.cache.decode_row(raw_json, tokens, questions)
                except (ValueError, RecursionError):
                    self.stats.failures += 1
                    results[item_id] = None
                else:
                    self.stats.hits += 1
                    results[item_id] = decoded
                continue
            if self._unavailable:
                self.stats.unavailable_skips += 1
                results[item_id] = None
                continue
            if key in seen_pending_keys:
                duplicate_waiters.append((item_id, key))
                continue
            if self.max_items is not None and (self.stats.calls + len(pending)) >= self.max_items:
                self.stats.budget_skips += 1
                results[item_id] = None
                continue
            seen_pending_keys.add(key)
            pending.append((item_id, key, canonical))

        if not pending:
            return results

        lock = Lock()

        def invoke(entry: tuple[K, str, dict]) -> tuple[str, DecisionResult | DecisionError | None]:
            _, _, canonical = entry
            with lock:
                if self._unavailable:
                    return "skipped", None
            try:
                outcome = self._decide_and_validate(canonical, questions)
            except DecisionError as error:
                with lock:
                    transient = error.kind in ("network", "rate_limited", "overloaded")
                    self._consecutive_transient_failures = (
                        self._consecutive_transient_failures + 1 if transient else 0
                    )
                    if (
                        error.kind in ("authorization", "invalid_endpoint", "invalid_request")
                        or self._consecutive_transient_failures >= 3
                    ):
                        self._unavailable = True
                return "error", error
            with lock:
                self._consecutive_transient_failures = 0
            return "ok", outcome

        workers = min(max(1, max_workers), len(pending))
        if workers == 1:
            outcomes = [invoke(entry) for entry in pending]
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                outcomes = list(pool.map(invoke, pending))

        to_save: list[tuple[str, str, str, Questions, DecisionResult, float]] = []
        resolved_by_key: dict[str, DecisionResult | None] = {}
        for (item_id, key, _), (status, payload) in zip(pending, outcomes, strict=True):
            if status == "skipped":
                self.stats.unavailable_skips += 1
                results[item_id] = None
                resolved_by_key[key] = None
            elif status == "error":
                self.stats.calls += 1
                self.stats.failures += 1
                results[item_id] = None
                resolved_by_key[key] = None
            else:
                assert isinstance(payload, DecisionResult)
                self.stats.calls += 1
                cost = self.pricing.estimate(payload)
                self.stats.input_tokens += payload.input_tokens
                self.stats.output_tokens += payload.output_tokens
                self.stats.estimated_usd += cost
                to_save.append((key, model, rubric_version, questions, payload, cost))
                results[item_id] = payload
                resolved_by_key[key] = payload

        if to_save:
            try:
                saved = self.cache.save_many(to_save)
            except (OSError, sqlite3.Error, ValueError):
                self.stats.cache_errors += 1
            else:
                for item_id, key, _ in pending:
                    if key in saved:
                        results[item_id] = saved[key]
                        resolved_by_key[key] = saved[key]

        for item_id, key in duplicate_waiters:
            resolved = resolved_by_key.get(key)
            if resolved is not None:
                self.stats.hits += 1
                results[item_id] = resolved
            else:
                results[item_id] = None

        return results
