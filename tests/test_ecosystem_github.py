import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from frontier_pulse.collectors.ecosystem.discovery import collect_discovery
from frontier_pulse.collectors.ecosystem.github import collect_repository, verify_repository
from frontier_pulse.collectors.ecosystem.models import Signal, SourceResult
from frontier_pulse.config import load_config
from frontier_pulse.pipeline.ecosystem import build_ecosystem, collect_ecosystem
from frontier_pulse.public_data import utc_time
from frontier_pulse.publication.schema import EcosystemFile, Evidence
from frontier_pulse.storage.ecosystem_store import EcosystemStore

AT = datetime(2026, 11, 29, tzinfo=UTC)
SLUG = "lab/context-stack"
REPO_URL = f"https://github.com/{SLUG}"


def listing(delta: str) -> str:
    return f"""
    <article class="Box-row">
      <h2><a href="/{SLUG}">{SLUG}</a></h2><p>Python RAG framework for LLM workflows</p>
      <span itemprop="programmingLanguage">Python</span>
      <a href="/{SLUG}/stargazers">18,450</a><a href="/{SLUG}/forks">1,201</a>
      <span class="float-sm-right">{delta}</span>
    </article>
    <article class="Box-row">
      <h2><a href="/games/orion">games/orion</a></h2><p>Modern game launcher</p>
      <a href="/games/orion/stargazers">990</a><span>132 stars today</span>
    </article>
    <article class="Box-row">
      <h2><a href="/lab/awesome-agents">lab/awesome-agents</a></h2>
      <p>A curated list of great AI coding agents</p><span>500 stars today</span>
    </article>"""


def trending_source():
    return next(row for row in load_config().sources.sources if row.id == "github_trending")


@pytest.mark.parametrize("weekly_ok", [True, False])
def test_trending_keeps_real_growth_windows_when_search_or_weekly_is_unavailable(weekly_ok):
    def respond(request):
        if request.url.path == "/search/repositories":
            return httpx.Response(429)
        assert request.url.path == "/trending"
        if request.url.params["since"] == "weekly":
            return (
                httpx.Response(200, text=listing("4,567 stars this week"))
                if weekly_ok
                else (httpx.Response(500))
            )
        return httpx.Response(200, text=listing("1,234 stars today"))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        rows = collect_discovery(trending_source(), AT, client, [], frozenset())

    assert {row.repository for row in rows} == {SLUG}
    assert [(row.delta_window, row.stars_delta) for row in rows] == (
        [("day", 1234), ("week", 4567)] if weekly_ok else [("day", 1234)]
    )
    assert all((row.stars, row.forks, row.language) == (18450, 1201, "Python") for row in rows)
    assert {httpx.URL(row.evidence.source_url).params["since"] for row in rows} == (
        {"daily", "weekly"} if weekly_ok else {"daily"}
    )


def test_trending_single_page_without_window_metrics_is_not_counted_twice():
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: (
                httpx.Response(403)
                if request.url.host == "api.github.com"
                else httpx.Response(200, text=listing(""))
            ),
        )
    ) as client:
        rows = collect_discovery(trending_source(), AT, client, [], frozenset())

    assert [(row.repository, row.stars, row.stars_delta) for row in rows] == [(SLUG, 18450, None)]


def test_trending_keeps_coding_plugins_and_reads_description_with_inline_links():
    page = """
    <article class="Box-row"><h2><a href="/cursor/plugins">Plugins</a></h2>
      <p>Cursor plugin specification and official plugins</p><span>210 stars today</span>
    </article>
    <article class="Box-row"><h2><a href="/lab/sandbox">Sandbox</a></h2>
      <p>A runtime for <a href="/topics/llm">LLM</a> sandbox workloads</p>
      <span>90 stars today</span>
    </article>"""
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: (
                httpx.Response(200, text=page)
                if request.url.params.get("since") == "daily"
                else httpx.Response(403)
            ),
        )
    ) as client:
        rows = collect_discovery(trending_source(), AT, client, [], frozenset())

    assert [(row.repository, row.summary) for row in rows] == [
        ("cursor/plugins", "Cursor plugin specification and official plugins"),
        ("lab/sandbox", "A runtime for LLM sandbox workloads"),
    ]


def test_recent_search_adds_real_repositories_without_inventing_growth():
    def respond(request):
        if request.url.path == "/trending":
            return httpx.Response(502)
        assert request.url.path == "/search/repositories"
        assert "created:>=2026-11-08" in request.url.params["q"]
        assert request.url.params["sort"] == "stars"
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "full_name": "lab/retriever",
                        "html_url": "https://github.com/lab/retriever",
                        "description": "Local LLM retrieval engine",
                        "stargazers_count": 314,
                        "forks_count": 19,
                        "language": "Rust",
                        "topics": ["rag"],
                    },
                    {
                        "full_name": "lab/interview-ai",
                        "html_url": "https://github.com/lab/interview-ai",
                        "description": "AI interview questions and notes",
                        "stargazers_count": 994,
                    },
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        rows = collect_discovery(trending_source(), AT, client, [], frozenset())

    assert [(row.repository, row.stars, row.stars_delta) for row in rows] == [
        ("lab/retriever", 314, None),
    ]


def metadata(**updates):
    return {
        "html_url": REPO_URL,
        "full_name": SLUG,
        "private": False,
        "archived": False,
        "fork": False,
        "size": 1700,
        "default_branch": "main",
        "description": "Python RAG framework for LLM workflows",
        "stargazers_count": 18450,
        "forks_count": 1201,
        "language": "Python",
        "topics": ["rag", "ai"],
        "license": {"spdx_id": "Apache-2.0"},
        "pushed_at": "2026-11-28T20:00:00Z",
        "created_at": "2026-10-11T20:00:00Z",
        **updates,
    }


README = """
<a href="https://example.com"><img src="https://example.com/shiny-badge.svg"></a>
[![CI status](https://img.shields.io/ci)](https://example.com/workflow) <!-- tracking code -->
# Context Stack

Context Stack runs hybrid search for retrieval-augmented generation across local documents.

## Features

- Indexes source documents locally with incremental refresh and metadata filters.
- Streams grounded answers with links back to the exact source passages.
"""


def repo_signal():
    return Signal(
        url=REPO_URL,
        repository=SLUG,
        name=SLUG,
        title=SLUG,
        summary="RAG for LLM workflows",
        evidence=Evidence(
            source_id="github_trending",
            source_url="https://github.com/trending?since=daily",
            observed_at="2026-11-29T00:00:00Z",
            published_at=None,
            external_id=SLUG,
            kind="discovery",
        ),
    )


def test_repository_verification_reads_sanitized_bounded_readme_and_public_metadata():
    def respond(request):
        if request.url.host == "api.github.com":
            return httpx.Response(200, json=metadata())
        assert str(request.url) == f"https://raw.githubusercontent.com/{SLUG}/main/README.md"
        return httpx.Response(200, text=README + "\n" + "Documentation " * 3000)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        checked = verify_repository(repo_signal(), AT, client)

    assert checked is not None
    assert (checked.stars, checked.forks, checked.license, checked.topics) == (
        18450,
        1201,
        "Apache-2.0",
        ["rag", "ai"],
    )
    assert (checked.pushed_at, checked.created_at) == (
        "2026-11-28T20:00:00Z",
        "2026-10-11T20:00:00Z",
    )
    assert checked.evidence.kind == "primary"
    assert len(checked.readme) <= 3000
    assert "Streams grounded answers" in checked.readme
    for noise in ["shiny-badge", "tracking code", "CI status"]:
        assert noise not in checked.readme


@pytest.mark.parametrize("attributes", [{"archived": True}, {"size": 0}, {"language": "Markdown"}])
def test_repository_verification_excludes_archives_empty_repos_and_markdown_only_docs(attributes):
    def respond(request):
        if request.url.host == "api.github.com":
            return httpx.Response(200, json=metadata(**attributes))
        return httpx.Response(
            200,
            text="# LLM notes\n\nThese notes document LLM interview questions.",
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert verify_repository(repo_signal(), AT, client) is None


def test_release_notes_extract_user_facing_changes_and_skip_prereleases():
    tracked = next(row for row in load_config().watchlist.repositories if row.id == "codex_repo")
    root = f"https://github.com/{tracked.repo}"
    body = """## 3.0.0 - 2026-11-28
## What's changed
* Merge pull request #45 from a dependency bot
* Promote registry v2.1.20 to production
* Added background task replay by @dev in https://github.com/openai/codex/pull/5
* Fixed workspace settings for shared sessions (#6)
**Full Changelog**: https://github.com/openai/codex/compare/v2...v3
"""
    releases = [
        {
            "tag_name": tag,
            "html_url": f"{root}/releases/tag/{tag}",
            "body": notes,
            "prerelease": False,
            "published_at": "2026-11-28T01:00:00Z",
        }
        for tag, notes in [("v3.1.0-alpha.1", body), ("v3.0.1", "Release v3.0.1"), ("v3.0.0", body)]
    ]
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json=releases),
        )
    ) as client:
        rows = collect_repository(tracked, AT, client)

    assert [row.version for row in rows] == ["v3.0.0"]
    assert rows[0].highlights == [
        "Added background task replay",
        "Fixed workspace settings for shared sessions",
    ]
    assert "Added background task replay" in rows[0].summary


def test_ainews_mentions_reference_the_exact_repository_and_the_edition():
    config = load_config()
    source = next(row for row in config.sources.sources if row.id == "smol_ai_news")
    edition = "https://news.smol.ai/p/ainews-context-stack"

    def respond(request):
        if str(request.url) == edition:
            return httpx.Response(
                200,
                text=f'<main><a href="{REPO_URL}/tree/main">Context Stack</a></main>',
            )
        return httpx.Response(
            200,
            text=(
                f'<article class="post-card"><a href="{edition}">AINews on RAG</a>'
                '<time datetime="2026-11-28T20:00:00Z"></time></article>'
            ),
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        rows = collect_discovery(source, AT, client, [], frozenset())

    (mention,) = [row for row in rows if row.repository]
    assert mention.repository == SLUG and mention.url == REPO_URL
    assert mention.evidence.source_url == edition
    assert mention.evidence.published_at == "2026-11-28T20:00:00Z"


def test_ainews_parses_latent_space_news_issue_articles():
    config = load_config()
    source = next(row for row in config.sources.sources if row.id == "smol_ai_news")
    edition = "https://latent.space/p/ainews-context-stack"

    def respond(request):
        if request.url.host == "news.smol.ai":
            return httpx.Response(302, headers={"Location": "https://latent.space/news/"})
        if str(request.url) == edition:
            return httpx.Response(
                200,
                text=f'<main><a href="{REPO_URL}/tree/main">Context Stack</a></main>',
            )
        return httpx.Response(
            200,
            text=(
                '<article class="news-issue">'
                '<time datetime="2026-11-28T20:00:00.000Z">Nov 28</time>'
                '<div class="issue-copy"><h2><a href="/p/ainews-context-stack/">'
                "AINews on RAG</a></h2></div>"
                '<div class="post-meta"><span>35 min read</span></div></article>'
            ),
        )

    with httpx.Client(transport=httpx.MockTransport(respond), follow_redirects=True) as client:
        rows = collect_discovery(source, AT, client, [], frozenset())

    editions = [row for row in rows if not row.repository]
    mentions = [row for row in rows if row.repository]
    assert len(editions) == 1 and editions[0].url == edition
    assert editions[0].title == "AINews on RAG"
    assert len(mentions) == 1 and mentions[0].repository == SLUG
    assert mentions[0].evidence.published_at == "2026-11-28T20:00:00Z"


def test_collect_repository_falls_back_to_latest_release_when_first_page_is_all_prereleases():
    tracked = next(row for row in load_config().watchlist.repositories if row.id == "codex_repo")
    root = f"https://github.com/{tracked.repo}"
    alphas = [
        {
            "tag_name": f"rust-v0.181.0-alpha.{index}",
            "html_url": f"{root}/releases/tag/rust-v0.181.0-alpha.{index}",
            "body": "- Experimental alpha build",
            "prerelease": True,
            "published_at": "2026-11-28T12:00:00Z",
        }
        for index in range(15)
    ]
    stable = {
        "tag_name": "rust-v0.180.0",
        "html_url": f"{root}/releases/tag/rust-v0.180.0",
        "body": "- Added background worktree sandboxing for CLI sessions",
        "prerelease": False,
        "published_at": "2026-11-26T12:00:00Z",
    }
    requested_paths = []

    def respond_fallback(request):
        requested_paths.append((request.url.path, request.url.params.get("per_page")))
        if request.url.path.endswith("/releases"):
            return httpx.Response(200, json=alphas)
        if request.url.path.endswith("/releases/latest"):
            return httpx.Response(200, json=stable)
        pytest.fail(f"Unexpected request {request.url}")

    with httpx.Client(transport=httpx.MockTransport(respond_fallback)) as client:
        rows = collect_repository(tracked, AT, client)

    assert requested_paths == [
        (f"/repos/{tracked.repo}/releases", "15"),
        (f"/repos/{tracked.repo}/releases/latest", None),
    ]
    assert [row.version for row in rows] == ["rust-v0.180.0"]

    def respond_404_latest(request):
        if request.url.path.endswith("/releases"):
            return httpx.Response(200, json=alphas)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(respond_404_latest)) as client:
        assert collect_repository(tracked, AT, client) == ()


def test_hot_repo_is_promoted_immediately_and_hn_discussion_counts_as_evidence(tmp_path):
    config = load_config()
    config = config.model_copy(
        update={
            "watchlist": config.watchlist.model_copy(update={"sitemaps": [], "repositories": []}),
            "sources": config.sources.model_copy(
                update={
                    "sources": [
                        source
                        for source in config.sources.sources
                        if source.id in {"github_trending", "hacker_news_algolia"}
                    ]
                }
            ),
        }
    )
    hn_story = {
        "url": REPO_URL,
        "title": "Show HN: RAG for LLM workflows",
        "objectID": "123",
        "points": 150,
        "num_comments": 56,
    }
    unrelated = {
        "url": "https://example.org/ceo",
        "title": "Tech CEO resignation and AI",
        "objectID": "456",
        "points": 260,
        "num_comments": 56,
    }

    def respond(request):
        if request.url.path == "/trending":
            if request.url.params.get("since") == "weekly":
                return httpx.Response(200, text=listing("1,080 stars this week"))
            return httpx.Response(200, text=listing("1,234 stars today"))
        if request.url.host == "hn.algolia.com":
            return httpx.Response(200, json={"hits": [hn_story, unrelated]})
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, text=README)
        if request.url.path == "/search/repositories":
            return httpx.Response(403)
        assert request.url.path == f"/repos/{SLUG}"
        return httpx.Response(200, json=metadata())

    store = EcosystemStore(tmp_path / "state.db")
    rows = collect_ecosystem(config, store, AT, transport=httpx.MockTransport(respond))
    snapshot = build_ecosystem(config, rows)
    only_github = build_ecosystem(
        config,
        [row for row in rows if row.source_id == "github_trending"],
    )
    (tool,) = snapshot["tools"]
    (event,) = snapshot["events"]
    assert tool["repository"] == SLUG and tool["verification_status"] == "verified_hot"
    assert tool["stars_delta"] == 1234 and tool["delta_window"] == "day"
    assert "HN 共振" in tool["why_trending"] and "56 条评论" in tool["why_trending"]
    assert tool["momentum_score"] > only_github["tools"][0]["momentum_score"]
    assert len(tool["highlights"]) >= 2 and "readme" not in tool
    assert event["signal_kind"] == "trending_surge" and event["tool_id"] == tool["id"]
    assert {proof["source_url"] for proof in event["evidence"]} >= {
        REPO_URL,
        "https://news.ycombinator.com/item?id=123",
        "https://github.com/trending?since=daily",
        "https://github.com/trending?since=weekly",
    }
    public = EcosystemFile.model_validate(
        {
            "schema_version": 1,
            "domain": "ai",
            "snapshot_id": "radar",
            "snapshot_date": str(AT.date()),
            "generated_at": utc_time(AT),
            **snapshot,
        }
    )
    assert public.tools[0].stars == 18450 and public.events[0].highlights == tool["highlights"]


def test_verification_quota_failure_preserves_trending_as_degraded_discovery(tmp_path):
    config = load_config()
    config = config.model_copy(
        update={
            "watchlist": config.watchlist.model_copy(update={"sitemaps": [], "repositories": []}),
            "sources": config.sources.model_copy(update={"sources": [trending_source()]}),
        }
    )

    def respond(request):
        if request.url.path == "/trending":
            return httpx.Response(200, text=listing("1,234 stars today"))
        return httpx.Response(403, headers={"X-RateLimit-Remaining": "0"})

    store = EcosystemStore(tmp_path / "state.db")
    (result,) = collect_ecosystem(config, store, AT, transport=httpx.MockTransport(respond))
    assert (result.status, result.issue_code) == ("degraded", "rate_limited")
    assert result.signals[0].stars_delta == 1234
    assert not build_ecosystem(config, [result])["events"]


def test_llm_veto_is_cached_across_publications_and_does_not_hide_rules_only(tmp_path):
    from frontier_pulse.pipeline.llm import LLM

    checked = repo_signal().model_copy(
        update={
            "stars": 18450,
            "stars_delta": 300,
            "delta_window": "day",
            "readme": README,
            "tool_url": REPO_URL,
            "event_kind": "capability",
            "evidence": repo_signal().evidence.model_copy(update={"kind": "primary"}),
        }
    )
    config = load_config()
    rows = (SourceResult(source_id="github_trending", observed_at=AT, signals=(checked,)),)
    store = EcosystemStore(tmp_path / "state.db")
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": (
                                '{"items":[{"repository":"lab/context-stack","keep":false}]}'
                            )
                        }
                    }
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        llm = LLM(client, "https://llm.example.com/v1", "test-key", "test-model")
        assert build_ecosystem(config, rows, llm=llm, store=store) == {"tools": [], "events": []}
        assert build_ecosystem(config, rows, llm=llm, store=store) == {"tools": [], "events": []}
    assert len(calls) == 1
    assert build_ecosystem(config, rows)["tools"][0]["verification_status"] == "verified_hot"


def test_publication_uses_configured_llm_but_measured_numbers_stay_authoritative(
    tmp_path,
    monkeypatch,
):
    from contextlib import contextmanager

    from frontier_pulse.pipeline import publish as publisher
    from frontier_pulse.pipeline.llm import LLM

    source = repo_signal()
    checked = source.model_copy(
        update={
            "stars": 18450,
            "stars_delta": 640,
            "delta_window": "week",
            "readme": README,
            "tool_url": REPO_URL,
            "event_kind": "capability",
            "evidence": source.evidence.model_copy(update={"kind": "primary"}),
        }
    )
    db = tmp_path / "state.db"
    store = EcosystemStore(db)
    store.save(
        "ai", AT, [SourceResult(source_id="github_trending", observed_at=AT, signals=(checked,))]
    )
    reviews = []

    def respond(request):
        payload = json.loads(request.content)
        inputs = json.loads(payload["messages"][1]["content"])
        if "items" not in inputs:
            return httpx.Response(503)
        reviews.append(inputs["items"][0]["repository"])
        assert "max_tokens" not in payload
        assert "Streams grounded answers" in inputs["items"][0]["readme"]
        reply = {
            "items": [
                {
                    "repository": SLUG,
                    "keep": True,
                    "summary_zh": "为模型应用构建本地文档检索",
                    "verdict": "适合需要原文定位的知识库",
                    "why_trending": "本周 +100,000 ★",
                    "highlights": ["支持本地增量索引", "答案可链接原文段落"],
                    "category_id": "open_source_frameworks",
                    "value_score": 90,
                }
            ]
        }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}]})

    @contextmanager
    def configured(enabled):
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            llm = LLM(client, "https://llm.example.com/v1", "fixture-key", "fixture")
            yield llm if enabled else None

    monkeypatch.setattr(publisher, "configured_llm", configured)
    root = tmp_path / "published"
    publisher.publish([load_config()], db, root, use_llm=True)
    payload = json.loads((root / "ecosystem/latest.json").read_bytes())
    (tool,) = payload["tools"]
    assert reviews == [SLUG]
    assert tool["summary"] == "为模型应用构建本地文档检索"
    assert tool["highlights"] == ["支持本地增量索引", "答案可链接原文段落"]
    assert tool["why_trending"] == "总星标 18,450 · 本周 +640 ★"
    assert "readme" not in tool


def test_recent_official_articles_survive_empty_sitemap_diff_and_age_out(tmp_path):
    from frontier_pulse.storage.state_archive import archive_state

    source = load_config().watchlist.sitemaps[0]
    url = "https://www.anthropic.com/news/runtime"
    proof = Evidence(
        source_id=source.id,
        source_url=url,
        observed_at=utc_time(AT),
        published_at=utc_time(AT),
        external_id=url,
        kind="primary",
    )
    official = Signal(
        url=url,
        tool_url="https://www.anthropic.com/",
        name=source.name,
        title="New agent runtime",
        summary="A new sandboxed runtime for executing agent workflows.",
        event_kind="capability",
        evidence=proof,
    )
    placeholder = official.model_copy(
        update={
            "url": url + "-placeholder",
            "summary": "官方站点新增该页面（Sitemap）。",
            "evidence": proof.model_copy(update={"source_url": url + "-placeholder"}),
        }
    )
    store = EcosystemStore(tmp_path / "state.db")
    store.save(
        "ai",
        AT,
        [
            SourceResult(
                source_id=source.id,
                observed_at=AT,
                signals=(official, placeholder),
            )
        ],
    )
    for elapsed in (11, 12, 13):
        day = AT + timedelta(days=elapsed)
        store.save("ai", day, [SourceResult(source_id=source.id, observed_at=day)])
    archive = tmp_path / "archived.db"
    archive_state(store.path, archive)
    store = EcosystemStore(archive)
    config = load_config()
    for elapsed, expected in [(13, [url]), (15, [])]:
        after = AT + timedelta(days=elapsed)
        current = [SourceResult(source_id=source.id, observed_at=after)]
        events = build_ecosystem(config, current, store=store)["events"]
        assert [row["evidence"][0]["source_url"] for row in events] == expected
        assert all(row["signal_kind"] == "official_update" for row in events)


def test_watchlist_collapses_stable_patches_into_last_substantive_release():
    config = load_config()
    tracked = next(row for row in config.watchlist.repositories if row.id == "codex_repo")
    root = f"https://github.com/{tracked.repo}"

    def release(version, days, body):
        url = f"{root}/releases/tag/{version}"
        return {
            "tag_name": version,
            "html_url": url,
            "published_at": utc_time(AT - timedelta(days=days)),
            "body": body,
        }

    records = [
        release("v2.2.0-rc.1", 0, "- Experimental process reuse for worktrees"),
        release("v2.1.3", 0, ""),
        release("v2.1.2", 1, "- Fixes session restore on shared worktrees"),
        release("v2.1.1", 2, "- Adds support for opening the log from the worktree"),
        release("v2.0.8", 2, "- Fixes a bug with resume timeouts"),
        release("v2.1.0", 9, "- Introduces working directory reuse"),
    ]
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=records))
    ) as client:
        rows = collect_repository(tracked, AT, client)
    built = build_ecosystem(
        config,
        [
            SourceResult(
                source_id=tracked.id,
                observed_at=AT,
                signals=rows,
            )
        ],
    )
    (event,) = built["events"]
    assert event["version"] == "v2.1.2" and event["signal_kind"] == "release_highlight"
    assert event["metrics_summary"] == "合并同周 1 个小补丁"
    assert event["highlights"] == [
        "Fixes session restore on shared worktrees",
        "Adds support for opening the log from the worktree",
    ]
    assert {proof["source_url"] for proof in event["evidence"]} == {
        f"{root}/releases/tag/v2.1.2",
        f"{root}/releases/tag/v2.1.1",
    }


def test_review_repositories_batches_llm_calls_handles_mixed_case_and_partial_failure(tmp_path):
    from frontier_pulse.pipeline.ecosystem_intel import (
        Community,
        HotRepository,
        review_repositories,
    )
    from frontier_pulse.pipeline.llm import LLM

    config = load_config()
    store = EcosystemStore(tmp_path / "intel.sqlite3")
    repos = []
    for index in range(5):
        slug = f"acme/agent-tool-{index}"
        signal = Signal(
            url=f"https://github.com/{slug}",
            tool_url=f"https://github.com/{slug}",
            repository=slug,
            name=slug,
            title=slug,
            summary=f"AI coding agent tool {index}",
            readme=f"# Agent Tool {index}\nRuns local agent workflows and verifies diffs.",
            stars=5000 + index * 200,
            stars_delta=400 + index * 20,
            delta_window="day",
            forks=300,
            language="Python",
            license="MIT",
            pushed_at=utc_time(AT),
            evidence=Evidence(
                source_id="github_trending",
                source_url="https://github.com/trending",
                observed_at=utc_time(AT),
                published_at=None,
                external_id=slug,
                kind="primary",
            ),
        )
        repos.append(
            HotRepository(signal=signal, community=Community(), category_id="coding_agents")
        )

    batch_sizes = []

    def fake_complete(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user = json.loads(body["messages"][1]["content"])
        items = user["items"]
        batch_sizes.append(len(items))
        if len(items) == 2:
            raise httpx.ReadTimeout("second batch timed out")
        reply = {
            "items": [
                {
                    "repository": row["repository"].upper(),
                    "keep": True,
                    "summary_zh": f"中文核实简介 {row['repository']}",
                    "verdict": "核实为真实可用的编码 Agent 工具。",
                    "why_trending": row["why_trending"],
                    "highlights": ["本地运行工作流并核验代码改动"],
                    "category_id": "coding_agents",
                    "value_score": 86,
                }
                for row in items
            ]
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": f"```json\n{json.dumps(reply)}\n```"}}]},
        )

    with httpx.Client(transport=httpx.MockTransport(fake_complete)) as client:
        llm = LLM(client, "https://llm.example/v1", "test-key", "deepseek-v4.1-flash-1017")
        reviewed = review_repositories(repos, config.taxonomy.ecosystem_categories, llm, store)

    assert sorted(batch_sizes) == [2, 3]
    chinese_hits = [
        row for row in reviewed.values() if row["summary_zh"].startswith("中文核实简介")
    ]
    assert len(chinese_hits) == 3
    assert len(reviewed) == 5


def test_collect_ecosystem_backfills_sitemap_when_baseline_has_only_placeholders(tmp_path):
    from frontier_pulse.collectors.ecosystem.sitemap import _FIRST_SEEN
    from frontier_pulse.pipeline.ecosystem import collect_ecosystem

    config = load_config()
    sitemap = config.watchlist.sitemaps[0]
    scoped = config.model_copy(
        update={
            "sources": config.sources.model_copy(update={"sources": []}),
            "watchlist": config.watchlist.model_copy(
                update={"sitemaps": [sitemap], "repositories": []}
            ),
        }
    )
    store = EcosystemStore(tmp_path / "sitemap-backfill.sqlite3")
    url = "https://www.anthropic.com/news/real-release"
    placeholder = Signal(
        url=url,
        tool_url="https://www.anthropic.com/",
        name=sitemap.name,
        title="real release",
        summary=_FIRST_SEEN,
        event_kind="capability",
        revision="2026-11-28",
        evidence=Evidence(
            source_id=sitemap.id,
            source_url=url,
            observed_at=utc_time(AT - timedelta(days=1)),
            published_at=None,
            external_id=url,
            kind="primary",
        ),
    )
    store.save(
        scoped.domain,
        AT - timedelta(days=1),
        [
            SourceResult(
                source_id=sitemap.id,
                observed_at=AT - timedelta(days=1),
                signals=(placeholder,),
                sitemap={url: "2026-11-28"},
            )
        ],
        [],
    )

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sitemap.xml":
            xml = f"<urlset><url><loc>{url}</loc><lastmod>2026-11-28</lastmod></url></urlset>"
            return httpx.Response(200, text=xml)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            text=(
                "<title>Claude Real Release</title>"
                '<meta name="description" content="Introduces verified agent tooling.">'
                '<meta name="publication_date" content="2026-11-27">'
            ),
        )

    results = collect_ecosystem(scoped, store, AT, transport=httpx.MockTransport(respond))
    built = build_ecosystem(scoped, results, as_of=AT, store=store)
    assert len(built["events"]) == 1
    assert built["events"][0]["title"] == "Claude Real Release"
    assert built["events"][0]["signal_kind"] == "official_update"
    assert built["events"][0]["evidence"][0]["published_at"] == "2026-11-27T00:00:00Z"
