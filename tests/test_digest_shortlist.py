import json
from contextlib import nullcontext

import httpx
import pytest
from test_m3_publication import NOW, seed_batch

from frontier_pulse.collectors.ecosystem.models import Signal, SourceResult
from frontier_pulse.config import load_config
from frontier_pulse.decision import DecisionResult, DecisionService
from frontier_pulse.decision.models import ChoiceAnswer, NoulAnswer, ScoreAnswer
from frontier_pulse.pipeline import publish as publisher
from frontier_pulse.pipeline.digest import Candidate, evaluate_candidates
from frontier_pulse.pipeline.llm import LLM
from frontier_pulse.public_data import utc_time
from frontier_pulse.publication.schema import Evidence
from frontier_pulse.storage.decision_cache import DecisionCache
from frontier_pulse.storage.ecosystem_store import EcosystemStore


class FixedJev:
    model = "jev-fixture"

    def __init__(self, scores):
        self.scores = scores

    def decide(self, state, questions):
        relevance, score = self.scores[state["title"]]
        return DecisionResult(
            {
                "relevance": NoulAnswer(relevance),
                "category": ChoiceAnswer("uncategorized", 1),
                "information_gain": ScoreAnswer(score / 25, 1),
                "importance": ScoreAnswer(score / 25, 1),
                "prompt_injection_risk": NoulAnswer(0),
            },
            input_tokens=1,
        )


@pytest.fixture
def editorial_llm():
    batches = []

    def respond(request):
        messages = json.loads(request.content)["messages"]
        rows = json.loads(messages[-1]["content"])["candidates"]
        if "keep_ids" in messages[0]["content"]:
            result = {"keep_ids": [row["id"] for row in rows]}
        else:
            batches.append(rows)
            result = {
                "executive_summary": "今天有可核验的技术变化。可以参照发布说明复核。",
                "items": [
                    {
                        "id": row["id"],
                        "title_zh": "技术进展",
                        "summary_zh": "一手来源记录了本次变化。",
                        "why_it_matters": "可对照原文验证受影响的用例。",
                        "scores": dict.fromkeys(
                            ("novelty", "utility", "authority", "value", "safety"),
                            100 if row["change"] == "observation" else 75,
                        ),
                    }
                    for row in rows
                ],
            }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        yield LLM(client, "https://llm.example.org/v1", "fixture", "editorial-fixture"), batches


def evidence(identifier):
    return Evidence(
        source_id="openai_sitemap",
        source_url=f"https://openai.com/index/{identifier}",
        observed_at=utc_time(NOW),
        published_at=utc_time(NOW),
        external_id=identifier,
        kind="primary",
    )


@pytest.mark.parametrize(
    ("limit", "strict_relevance", "expected"),
    [
        (3, 0.70, ["measured-delta", "strict", "top-score"]),
        (
            10,
            0.70,
            [
                "measured-delta",
                "strict",
                "top-score",
                "tie-b",
                "tie-c",
                "tie-a",
                "boundary",
                "static",
            ],
        ),
        (
            10,
            0.69,
            [
                "low-relevance",
                "measured-delta",
                "strict",
                "top-score",
                "tie-b",
                "tie-c",
                "tie-a",
                "boundary",
                "low-score",
                "static",
            ],
        ),
    ],
    ids=["limited", "spare-slots", "no-strict-match"],
)
def test_jev_shortlist_fills_spare_slots_before_static_observations(
    tmp_path, editorial_llm, limit, strict_relevance, expected
):
    scores = {
        "strict": (strict_relevance, 65),
        "top-score": (0.65, 63),
        "tie-c": (0.90, 60),
        "tie-b": (0.90, 60),
        "tie-a": (0.85, 60),
        "boundary": (0.65, 50),
        "low-relevance": (0.64, 100),
        "low-score": (0.95, 49),
    }
    candidates = [
        Candidate(
            id=identifier,
            title=identifier,
            summary="Documented runtime improvement",
            evidence=(evidence(identifier),),
            module="ecosystem",
            change="capability",
        )
        for identifier in scores
    ]
    for identifier, change in (("static", "observation"), ("measured-delta", "rising_extension")):
        candidates.append(
            Candidate(
                id=identifier,
                title=identifier,
                summary="Catalog measurement",
                evidence=(evidence(identifier),),
                module="extensions",
                change=change,
                measured=True,
                categorized=change == "observation",
            )
        )
    config = load_config()
    preferences = config.preferences.model_copy(update={"daily_limit": limit})
    decision = DecisionService(FixedJev(scores), DecisionCache(tmp_path / "state.db"))
    llm, batches = editorial_llm

    result = evaluate_candidates(
        candidates,
        preferences,
        llm,
        decision=decision,
        categories=config.taxonomy.ecosystem_categories,
    )

    assert [[row["id"] for row in batch] for batch in batches] == [expected]
    assert result.mode == "jev_plus_llm"
    assert result.decision_stats["stage2_evaluated"] == len(expected)


@pytest.mark.parametrize("news_count", [2, 3])
def test_publish_uses_static_observations_only_to_fill_a_news_shortfall(
    tmp_path, monkeypatch, editorial_llm, news_count
):
    config = load_config()
    db, root = tmp_path / "state.db", tmp_path / "published"
    seed_batch(db, config, NOW, ok=True)
    articles = [
        ("workflow", "Agent execution changes", "Parallel jobs report isolated task results."),
        ("permissions", "Fine-grained tool permissions", "Read-only scopes constrain access."),
    ][: news_count - 1]
    signals = []
    for identifier, title, summary in articles:
        proof = evidence(identifier)
        signals.append(
            Signal(
                url=proof.source_url,
                name="OpenAI",
                title=title,
                summary=summary,
                event_kind="capability",
                evidence=proof,
            )
        )
    EcosystemStore(db).save(
        config.domain,
        NOW,
        [SourceResult(source_id="openai_sitemap", observed_at=NOW, signals=tuple(signals))],
    )
    scores = {title: (0.85, 55) for _, title, _ in articles}
    scores["Public simulation engine"] = (0.9, 80)
    llm, batches = editorial_llm
    monkeypatch.setattr(publisher, "configured_jev", lambda: nullcontext(FixedJev(scores)))
    monkeypatch.setattr(publisher, "configured_llm", lambda enabled: nullcontext(llm))

    publisher.publish([config], db, root, use_llm=True)

    digest = json.loads((root / "digest/latest.json").read_bytes())
    assert digest["analysis_mode"] == "jev_plus_llm"
    assert len(digest["items"]) == 3
    actual_titles = {row["title"] for row in digest["items"] if row["module"] == "ecosystem"}
    assert actual_titles == set(scores)
    assert [{row["title"] for row in batch} for batch in batches] == [set(scores)]
