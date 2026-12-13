"""System One questions and normalized, validated answers."""

import math
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from typing import Literal, Protocol

from ..public_data import clean_text, json_bytes, secret_text

_IDENTIFIER = re.compile(r"[A-Za-z0-9~][A-Za-z0-9_.:/~-]{0,127}\Z")


class DecisionError(ValueError):
    """A safe error code, with no provider text, request data or credentials."""

    def __init__(self, kind: str = "invalid_response", *, status_code: int | None = None) -> None:
        self.kind = kind
        self.status_code = status_code
        super().__init__(f"Upstream HTTP {status_code}" if status_code is not None else kind)


@dataclass(frozen=True)
class Noul:
    instructions: str


@dataclass(frozen=True)
class Choice:
    instructions: str
    criteria: Mapping[str, str]


@dataclass(frozen=True)
class Score:
    instructions: str
    criteria: tuple[str, ...]


type Questions = Mapping[str, Noul | Choice | Score]


@dataclass(frozen=True)
class NoulAnswer:
    noul: float
    type: Literal["noul"] = field(init=False, default="noul")


@dataclass(frozen=True)
class ChoiceAnswer:
    choice: str
    confidence: float
    type: Literal["choice"] = field(init=False, default="choice")


@dataclass(frozen=True)
class ScoreAnswer:
    score: float
    confidence: float
    type: Literal["score"] = field(init=False, default="score")


type Answer = NoulAnswer | ChoiceAnswer | ScoreAnswer


@dataclass(frozen=True)
class DecisionResult:
    answers: dict[str, Answer]
    input_tokens: int
    output_tokens: int = 0

    def answer_data(self) -> dict:
        return {key: asdict(answer) for key, answer in self.answers.items()}


class DecisionBackend(Protocol):
    @property
    def model(self) -> str: ...

    def decide(self, state: dict, questions: Questions) -> DecisionResult: ...


def identifier(value: object) -> bool:
    return isinstance(value, str) and bool(_IDENTIFIER.fullmatch(value)) and not secret_text(value)


def canonical_state(value: object) -> object:
    if isinstance(value, dict):
        if not all(identifier(key) for key in value):
            raise DecisionError("invalid_state")
        return {key: canonical_state(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [canonical_state(child) for child in value]
    if isinstance(value, str):
        return clean_text(value, limit=1800)
    if (
        value is None
        or type(value) in (bool, int)
        or (isinstance(value, float) and math.isfinite(value))
    ):
        return value
    raise DecisionError("invalid_state")


def question_data(questions: Questions) -> dict:
    if not 1 <= len(questions) <= 256:
        raise DecisionError("invalid_questions")
    result = {}
    for key, question in questions.items():
        if not identifier(key):
            raise DecisionError("invalid_questions")
        entry = {"instructions": clean_text(question.instructions, limit=1800)}
        if isinstance(question, Noul):
            entry["type"] = "noul"
        elif isinstance(question, Choice):
            if not 2 <= len(question.criteria) <= 255 or not all(
                identifier(option) for option in question.criteria
            ):
                raise DecisionError("invalid_questions")
            entry.update(
                type="choice",
                criteria={option: clean_text(text) for option, text in question.criteria.items()},
            )
        else:
            if not 2 <= len(question.criteria) <= 10:
                raise DecisionError("invalid_questions")
            entry.update(type="score", criteria=[clean_text(text) for text in question.criteria])
        result[key] = entry
    return result


def decision_key(state: dict, questions: Questions, model: str, rubric_version: str) -> str:
    # The JSON array marks component boundaries and sorts every mapping recursively.
    return sha256(
        json_bytes([canonical_state(state), question_data(questions), model, rubric_version])
    ).hexdigest()


def _number(value: object, maximum: float) -> float:
    if type(value) not in (int, float) or not 0 <= value <= maximum:
        raise DecisionError()
    return float(value)


def _count(value: object) -> int:
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise DecisionError()
    return value


def parse_answers(raw: object, questions: Questions | None = None) -> dict[str, Answer]:
    """Accept only typed primitives and discard provider-supplied extra fields.

    Without a rubric, audit the exact reduced format written by the cache.
    """
    if not isinstance(raw, dict) or not 1 <= len(raw) <= 256:
        raise DecisionError()
    if questions is not None and raw.keys() != questions.keys():
        raise DecisionError()
    answers = {}
    for key, data in raw.items():
        if not identifier(key) or not isinstance(data, dict):
            raise DecisionError()
        question = questions[key] if questions is not None else None
        kind = data.get("type")
        options = None
        if kind == "noul" and (question is None or isinstance(question, Noul)):
            answer = NoulAnswer(_number(data.get("noul"), 1))
        elif kind == "choice" and (question is None or isinstance(question, Choice)):
            choice = data.get("choice")
            options = question.criteria if isinstance(question, Choice) else None
            if not identifier(choice) or (options is not None and choice not in options):
                raise DecisionError()
            answer = ChoiceAnswer(choice, _number(data.get("confidence"), 1))
        elif kind == "score" and (question is None or isinstance(question, Score)):
            size = len(question.criteria) if isinstance(question, Score) else 10
            options = dict.fromkeys(str(i) for i in range(size))
            answer = ScoreAnswer(
                _number(data.get("score"), size - 1), _number(data.get("confidence"), 1)
            )
        else:
            raise DecisionError()
        if questions is None and data.keys() != asdict(answer).keys():
            raise DecisionError()
        if "probabilities" in data:
            probabilities = data["probabilities"]
            if (
                options is None
                or not isinstance(probabilities, dict)
                or probabilities.keys() != options.keys()
            ):
                raise DecisionError()
            for value in probabilities.values():
                _number(value, 1)
        answers[key] = answer
    return answers


def parse_result(raw: object, questions: Questions) -> DecisionResult:
    if not isinstance(raw, dict) or not isinstance(usage := raw.get("usage"), dict):
        raise DecisionError()
    return DecisionResult(
        parse_answers(raw.get("answers"), questions),
        _count(usage.get("input_tokens")),
        _count(usage.get("output_tokens", 0)),
    )
