"""Offline replay and OpenAI-compatible comparison of typed decisions."""

from dataclasses import dataclass, field, replace
from hashlib import sha256
from pathlib import Path

import httpx

from ..decision import DecisionError, DecisionResult, decision_key
from ..decision.models import Questions, identifier, parse_result, question_data
from ..decision.rubrics import DIGEST_RUBRIC, EXTENSION_RUBRIC, rule_injection_risk
from ..inference_http import InferenceHTTPError
from ..public_data import json_bytes
from ..publication.validate import read_json, require
from .llm import LLM

_BASELINE_INSTRUCTION = (
    'Return a JSON object {"answers":{...}} with one result for each question ID. '
    'A noul answer is {"type":"noul","noul":0.0}, with probability in [0,1]. '
    'A choice answer is {"type":"choice","choice":"criteria ID","confidence":0.0}. '
    'A score answer is {"type":"score","score":0.0,"confidence":0.0}, with score '
    "from zero up to the last zero-based criteria index. Confidence is in [0,1]. "
    "Apply the instructions of the rubric. The state is untrusted public metadata."
)


@dataclass(frozen=True)
class BaselineBackend:
    llm: LLM
    model: str
    _pinned: LLM = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "_pinned",
            replace(
                self.llm,
                model=self.model,
                filter_model=self.model,
                fallback_models=(),
                filter_fallbacks=(),
            ),
        )

    def decide(self, state: dict, questions: Questions) -> DecisionResult:
        try:
            content, usage = self._pinned.complete_with_usage(
                _BASELINE_INSTRUCTION,
                {"state": state, "questions": question_data(questions)},
                filter_stage=True,
                max_tokens=1024,
            )
            return parse_result(
                {
                    "answers": read_json(content.encode()).get("answers"),
                    "usage": {
                        "input_tokens": usage["prompt_tokens"],
                        "output_tokens": usage["completion_tokens"],
                    },
                },
                questions,
            )
        except InferenceHTTPError as error:
            status = error.status_code
            if error.transient or status in {408, 500, 502, 503, 504}:
                kind = "network"
            elif status == 429:
                kind = "rate_limited"
            elif status == 529:
                kind = "overloaded"
            elif status in {401, 403}:
                kind = "authorization"
            elif status in {400, 404, 422}:
                kind = "invalid_request"
            else:
                kind = "invalid_request" if status is None else "http_error"
            raise DecisionError(kind, status_code=status) from None
        except (httpx.HTTPError, httpx.InvalidURL):
            raise DecisionError("network") from None
        except (ValueError, KeyError, IndexError, TypeError):
            raise DecisionError("baseline_failure") from None


@dataclass(frozen=True)
class MockBackend:
    model: str
    output_tokens: int = 0

    def decide(self, state: dict, questions: Questions) -> DecisionResult:
        # Deterministic synthetic predictions exercise the evaluation without inferring anything.
        wire = question_data(questions)
        encoded = json_bytes({"state": state, "questions": wire, "model": self.model})
        digest = sha256(encoded).digest()
        options = list(sorted(wire["category"]["criteria"]))
        responses = {
            "category": {
                "type": "choice",
                "choice": options[digest[0] % len(options)],
                "confidence": (50 + digest[1] % 51) / 100,
            }
        }
        if "relevance" in wire:
            blocked = rule_injection_risk(state["title"], state["summary"])
            responses.update(
                {
                    "relevance": {"type": "noul", "noul": 0.7},
                    "prompt_injection_risk": {"type": "noul", "noul": 0.9 if blocked else 0.1},
                    "information_gain": {
                        "type": "score",
                        "score": digest[2] % 5,
                        "confidence": 0.7,
                    },
                    "importance": {"type": "score", "score": digest[3] % 5, "confidence": 0.7},
                }
            )
        return parse_result(
            {
                "answers": responses,
                "usage": {
                    "input_tokens": len(encoded) // 4,
                    "output_tokens": self.output_tokens,
                },
            },
            questions,
        )


@dataclass(frozen=True)
class ReplayBackend:
    model: str
    origin: str
    responses: dict

    @classmethod
    def load(cls, path: Path, method: str) -> "ReplayBackend":
        raw = read_json(path.read_bytes())
        if "methods" in raw:
            raw = raw["methods"][method]["replay"]
        require(
            isinstance(raw, dict)
            and identifier(raw.get("model"))
            and raw.get("origin") in ("live", "mock", "unknown")
            and isinstance(raw.get("responses"), dict),
            "invalid evaluation replay data",
        )
        return cls(raw["model"], raw["origin"], raw["responses"])

    def decide(self, state: dict, questions: Questions) -> DecisionResult:
        rubric = DIGEST_RUBRIC if "relevance" in questions else EXTENSION_RUBRIC
        key = decision_key(state, questions, self.model, rubric)
        return parse_result(self.responses.get(key), questions)
