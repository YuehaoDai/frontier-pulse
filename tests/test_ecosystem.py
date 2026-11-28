from datetime import UTC, datetime, timedelta
from gzip import compress

import httpx
import pytest

from frontier_pulse.config import load_config

NOW = datetime(2026, 11, 28, 0, tzinfo=UTC)


def test_sitemap_omits_indexes_and_team_pages_from_cold_start_article_budget():
    from frontier_pulse.collectors.ecosystem.sitemap import collect_sitemap

    sitemap = load_config().watchlist.sitemaps[0]
    pages = [("/news", "28"), ("/research/team/alignment", "26"),
             ("/research/model-inference", "25")]
    xml = "<urlset>" + "".join(
        f"<url><loc>https://www.anthropic.com{path}</loc><lastmod>2026-11-{day}</lastmod></url>"
        for path, day in pages
    ) + "</urlset>"
    result = collect_sitemap(sitemap, NOW, lambda _: xml.encode(), None)
    assert [row.url for row in result.signals] == [
        "https://www.anthropic.com/research/model-inference",
    ]


def test_collect_enriches_new_sitemap_pages_with_a_shared_bounded_budget(tmp_path):
    from frontier_pulse.pipeline.ecosystem import collect_ecosystem
    from frontier_pulse.storage.ecosystem_store import EcosystemStore

    config = load_config()
    config = config.model_copy(update={
        "watchlist": config.watchlist.model_copy(update={
            "sitemaps": config.watchlist.sitemaps[:2], "repositories": [],
        }),
        "sources": config.sources.model_copy(update={"sources": []}),
    })
    requested = []
    first = True

    def respond(request):
        host = request.url.host
        if request.url.path == "/sitemap.xml":
            prefix = "news" if "anthropic" in host else "index"
            paths = [] if first else [f"entry-{i:02}" for i in range(18)]
            urls = "".join(
                f"<url><loc>https://{host}/{prefix}/{slug}</loc></url>" for slug in paths
            )
            return httpx.Response(200, text=f"<urlset>{urls}</urlset>")
        requested.append(str(request.url))
        assert all(t <= 5 for t in request.extensions["timeout"].values())
        assert request.headers["range"] == "bytes=0-49151"
        assert "authorization" not in request.headers
        if request.url.path.endswith("17"):
            return httpx.Response(200, headers={"Content-Type": "text/html"}, text=(
                '<html><head><title>Fallback Title</title><meta property="og:title" '
                'content="Model API &amp; Release"><meta name="description" content="fallback">'
                '<meta property="og:description" content="A 128K context window and JSON output">'
                '<meta property="article:published_time" content="2026-11-28T09:00:00Z">'
                '</head></html>'
            ))
        if request.url.path.endswith("16"):
            return httpx.Response(200, headers={"Content-Type": "text/html"}, text=(
                " " * 49152 + "<title>Too far into the document</title>"
            ))
        if request.url.path.endswith("15"):
            raise httpx.ReadTimeout("unavailable")
        if request.url.path.endswith("14"):
            return httpx.Response(200, headers={"Content-Type": "text/html"}, text=(
                '<title>Official SDK Update</title>'
                '<meta name="description" content="Adds batching">'
            ))
        return httpx.Response(404)

    store = EcosystemStore(tmp_path / "sitemap.sqlite3")
    transport = httpx.MockTransport(respond)
    collect_ecosystem(config, store, NOW, transport=transport)
    first = False
    results = collect_ecosystem(config, store, NOW + timedelta(days=1), transport=transport)
    assert len(requested) == 25
    assert {httpx.URL(url).host for url in requested} == {"www.anthropic.com", "openai.com"}
    assert all(result.status == "ok" for result in results)
    pages = {row.url: row for result in results for row in result.signals}
    signal = pages["https://www.anthropic.com/news/entry-17"]
    assert signal.evidence.published_at == "2026-11-28T09:00:00Z"
    assert len(pages) == 36
    for suffix, expected in {
        "17": ("Model API & Release", "A 128K context window and JSON output"),
        "14": ("Official SDK Update", "Adds batching"),
        "16": ("entry 16", "官方站点新增该页面（Sitemap）。"),
        "15": ("entry 15", "官方站点新增该页面（Sitemap）。"),
    }.items():
        signal = pages[f"https://www.anthropic.com/news/entry-{suffix}"]
        assert (signal.title, signal.summary) == expected
        assert signal.evidence.source_url == signal.url


def test_ecosystem_topics_and_digest_drop_noise_even_with_primary_evidence():
    from frontier_pulse.collectors.ecosystem.models import Signal, SourceResult
    from frontier_pulse.pipeline.digest import Candidate, score_candidates
    from frontier_pulse.pipeline.ecosystem import build_ecosystem
    from frontier_pulse.publication.schema import Evidence

    cases = [
        ("GPT-6 API expands to 128K context", "New reasoning model", "frontier_models"),
        ("Claude Code adds background agents", "Release notes", "coding_agents"),
        ("Open-source inference framework released", "Dynamic batching", "open_source_frameworks"),
        ("FrontierCode 2.0 benchmarks coding agents", "Protocol", "benchmarks_evaluation"),
        ("MCP Registry adds signed Skills", "Registry release", "mcp_skills"),
        ("Migrating our Messages API to Rust", "API reimplementation", "engineering_architecture"),
        ("Alignment research update", "Safety evaluations", "safety_alignment"),
        ("Our 2026 partner summit", "Events calendar", "industry_updates"),
        ("Mercor $750m Series D", "AI hiring site", None),
        ("Startup raises $8M at larger valuation", "It uses AI models for hiring", None),
        ("某公司宣布获融资", "估值上涨", None),
        ("Custom Beard Design", "Find your Face Shape", None),
        ("Lab raises $8M and releases open-weight model", "Weights now public", "frontier_models"),
    ]
    signals, candidates = [], []
    source = "anthropic_sitemap"
    for i, (title, summary, _) in enumerate(cases):
        url = f"https://www.anthropic.com/news/topic-{i}"
        proof = Evidence(source_id=source, source_url=url, observed_at="2026-11-28T00:00:00Z",
                         published_at=None, external_id=url, kind="primary")
        signals.append(Signal(
            url=url, tool_url="https://www.anthropic.com/", name="Lab", title=title,
            summary=summary, evidence=proof, event_kind="capability",
        ))
        candidates.append(Candidate(id=f"item-{i}", module="ecosystem", title=title,
                                    summary=summary, evidence=(proof,)))
    config = load_config()
    ecosystem = build_ecosystem(config, [SourceResult(source_id=source, observed_at=NOW,
                                                      signals=tuple(signals))])
    expected = {title: category for title, _, category in cases if category}
    assert {row["title"]: row["category_id"] for row in ecosystem["events"]} == expected
    digest = score_candidates(candidates, config.preferences.model_copy(update={"daily_limit": 10}))
    assert {row["title"] for row in digest.items} == set(expected)


def test_verified_watchlist_tools_use_topic_and_news_is_not_a_tool():
    from frontier_pulse.pipeline.ecosystem import build_ecosystem

    result = _result(
        "vercel_skills_repo", "https://github.com/vercel-labs/skills/releases/tag/v1.7.6", "v1.7.6",
    )
    release = result.signals[0]
    release = release.model_copy(update={
        "name": "vercel-labs/skills", "event_kind": "release", "version": "v1.7.6",
        "summary": "Installer skips missing project directories in copy mode.",
        "evidence": release.evidence.model_copy(update={"kind": "primary"}),
    })
    signals = [result.model_copy(update={"signals": (release,)}),
               _result("smol_ai_news", "https://www.latent.space/p/ai-news", "Week in review")]
    tools = build_ecosystem(load_config(), signals)["tools"]
    tool, = tools
    assert (tool["name"], tool["category_id"]) == ("vercel-labs/skills", "mcp_skills")


def test_index_gzip_lastmod_diff_and_cold_start_cap():
    from frontier_pulse.collectors.ecosystem.sitemap import collect_sitemap

    sitemap = load_config().watchlist.sitemaps[0]
    index = '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><sitemap>'
    index += "<loc>https://www.anthropic.com/articles.xml.gz</loc></sitemap></sitemapindex>"
    pages = {
        f"https://www.anthropic.com/news/article-{day}": f"2026-11-{day:02d}"
        for day in range(1, 14)
    }
    pages["https://www.anthropic.com/legal/article"] = "2026-11-27"

    def get(url):
        if url.endswith("sitemap.xml"):
            return index.encode()
        return compress(
            (
                "<urlset>"
                + "".join(
                    f"<url><loc>{url}</loc><lastmod>{date}</lastmod></url>"
                    for url, date in pages.items()
                )
                + "</urlset>"
            ).encode()
        )

    cold = collect_sitemap(sitemap, NOW, get, None)
    assert len(cold.sitemap) == 13
    assert len(cold.signals) == 5
    assert cold.signals[0].url.endswith("article-13")
    assert all(s.evidence.kind == "primary" for s in cold.signals)
    pages["https://www.anthropic.com/news/article-1"] = "2026-11-28"
    pages["https://www.anthropic.com/research/new-paper"] = "2026-11-28"
    changed = collect_sitemap(sitemap, NOW + timedelta(days=1), get, cold.sitemap)
    assert {s.url.rsplit("/", 1)[-1] for s in changed.signals} == {"article-1", "new-paper"}
    assert collect_sitemap(sitemap, NOW, get, changed.sitemap).signals == ()


def test_discovery_and_watchlists_are_isolated_and_keep_provenance(tmp_path, monkeypatch):
    from frontier_pulse.pipeline.ecosystem import collect_ecosystem
    from frontier_pulse.storage.ecosystem_store import EcosystemStore

    monkeypatch.setenv("GITHUB_TOKEN", "test-header")
    config = load_config()
    seen = []

    def public(request):
        seen.append((request.url.host, "authorization" in request.headers))
        path = request.url.path
        if path == "/trending":
            return httpx.Response(
                200,
                text=(
                    '<article class="Box-row"><a href="/sponsors/getpaseo">Sponsor</a>'
                    '<h2><a href="/getpaseo/paseo">getpaseo/paseo</a>'
                    "</h2><p>Agent workspace orchestration</p>"
                    '<a href="/getpaseo/paseo/stargazers">1,350</a></article>'
                ),
            )
        if request.url.host == "hn.algolia.com":
            return httpx.Response(429)
        if path == "/search/repositories":
            return httpx.Response(403)
        if request.url.host == "news.smol.ai":
            return httpx.Response(302, headers={"location": "https://latent.space/news/"})
        if request.url.host == "latent.space":
            return httpx.Response(
                200,
                text=(
                    '<article class="post-card news"><a href="/p/ainews-example/">'
                    "AINews Example</a></article>"
                ),
            )
        if path.endswith("/releases"):
            parent = path.removeprefix("/repos/").removesuffix("/releases")
            return httpx.Response(
                200,
                json=[
                    {
                        "tag_name": "v2.0",
                        "name": "Workspace engine release",
                        "id": 42,
                        "html_url": f"https://github.com/{parent}/releases/tag/v2.0",
                        "published_at": "2026-11-27T12:00:00Z",
                        "draft": False,
                        "prerelease": parent == "openai/codex",
                        "body": "- Persists workspace layout when opening another project",
                    }
                ],
            )
        if path.endswith("/commits"):
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": "a" * 40,
                        "html_url": "https://github.com/frontier-harness-eval/eval/commit/"
                        + "a" * 40,
                        "commit": {
                            "message": "Update benchmark results",
                            "committer": {"date": "2026-11-27T14:00:00Z"},
                        },
                    }
                ],
            )
        assert path == "/sitemap.xml"
        return httpx.Response(200, text="<urlset/>")

    store = EcosystemStore(tmp_path / "radar.db")
    results = collect_ecosystem(config, store, NOW, transport=httpx.MockTransport(public))
    assert len(results) == 14
    by_id = {result.source_id: result for result in results}
    assert by_id["hacker_news_algolia"].issue_code == "rate_limited"
    assert by_id["github_trending"].signals[0].repository == "getpaseo/paseo"
    assert by_id["smol_ai_news"].signals[0].evidence.kind == "discovery"
    assert by_id["frontier_harness_eval_repo"].signals[0].version == "a" * 40
    assert by_id["codex_repo"].signals == ()
    assert by_id["paseo_repo"].signals[0].evidence.kind == "primary"
    assert set(seen) >= {("api.github.com", True), ("latent.space", False), ("github.com", False)}
    assert all(attached == (host == "api.github.com") for host, attached in seen)


def test_new_repository_requires_delay_and_real_growth_before_promotion(tmp_path):
    from frontier_pulse.pipeline.ecosystem import build_ecosystem, collect_ecosystem
    from frontier_pulse.storage.ecosystem_store import EcosystemStore

    config = load_config()
    config = config.model_copy(
        update={
            "watchlist": config.watchlist.model_copy(update={"repositories": [], "sitemaps": []}),
            "sources": config.sources.model_copy(
                update={
                    "sources": [
                        source
                        for source in config.sources.sources
                        if source.id == "github_trending"
                    ]
                }
            ),
        }
    )
    stars = 150
    rescans = 0

    def public(request):
        nonlocal rescans
        if request.url.host == "github.com":
            return httpx.Response(
                200,
                text=(
                    '<article class="Box-row"><h2><a href="/team/astro">Astro</a></h2>'
                    "<p>Local inference and sandbox engine for LLM apps</p>"
                    f'<a href="/team/astro/stargazers">{stars}</a></article>'
                ),
            )
        if request.url.path == "/search/repositories":
            return httpx.Response(403)
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, text=(
                "# Astro\n\nIsolates LLM inference in reproducible containers for local workflows."
                "\nRuns tasks with filesystem isolation and configurable process limits."
            ))
        rescans += 1
        return httpx.Response(
            200,
            json={
                "full_name": "team/astro",
                "html_url": "https://github.com/team/astro",
                "private": False,
                "description": "A container isolation runtime for local LLM inference",
                "stargazers_count": stars,
                "created_at": "2026-11-26T00:00:00Z",
                "language": "Rust",
                "default_branch": "main",
                "size": 100,
            },
        )

    store = EcosystemStore(tmp_path / "state.sqlite")
    transport = httpx.MockTransport(public)
    first = collect_ecosystem(config, store, NOW, transport=transport)
    initial = build_ecosystem(config, first)
    assert initial == {"tools": [], "events": []}
    collect_ecosystem(config, store, NOW + timedelta(hours=1), transport=transport)
    assert rescans == 0
    flat = collect_ecosystem(config, store, NOW + timedelta(days=1), transport=transport)
    assert build_ecosystem(config, flat)["events"] == []
    stars = 240
    later = collect_ecosystem(config, store, NOW + timedelta(days=2), transport=transport)
    refreshed = build_ecosystem(config, later)
    assert rescans == 1
    assert refreshed["tools"][0]["category_id"] == "local_runtime_sandbox"
    assert refreshed["tools"][0]["stars_delta"] == 90
    assert refreshed["tools"][0]["delta_window"] == "snapshot"
    assert len(refreshed["events"]) == 1
    assert {e["kind"] for e in refreshed["events"][0]["evidence"]} == {"discovery", "primary"}
    observation = store.observations(config.domain)[0]
    assert observation.first_seen_at == NOW
    assert observation.status == "confirmed"


@pytest.mark.parametrize("threshold,expected", [(0, 2), (64, 1)])
def test_simhash_threshold_controls_nonidentical_text_matches(threshold, expected):
    from frontier_pulse.pipeline.ecosystem import _groups

    results = (
        _result("github_trending", "https://github.com/team/astro", "Fresh workspace accelerator"),
        _result("smol_ai_news", "https://latent.space/p/astro", "Workspace accelerator launches"),
    )
    assert len(_groups([row.signals[0] for row in results], threshold)) == expected


def test_cross_source_canonical_repository_url_merges_exact_news_evidence():
    from frontier_pulse.pipeline.ecosystem import build_ecosystem

    trailing = _result("github_trending", "https://github.com/Team/Stack/?utm_source=feed", "Stack")
    verified = trailing.signals[0]
    verified = verified.model_copy(update={
        "repository": "team/stack", "summary": "Monitors agent workloads and test runs locally.",
        "stars": 1400, "stars_delta": 180, "delta_window": "day",
        "readme": "Runs test suites in isolated workers and summarizes failures by configuration.",
        "evidence": verified.evidence.model_copy(update={"kind": "primary"}),
    })
    trailing = trailing.model_copy(update={"signals": (verified,)})
    other = _result("smol_ai_news", "https://github.com/team/stack", "New build engine")
    tool, = build_ecosystem(load_config(), (trailing, other))["tools"]
    assert tool["upstream_url"] == "https://github.com/team/stack"
    assert len(tool["evidence"]) == 2
    assert "AINews 同步收录" in tool["why_trending"]


def test_official_page_and_discovery_share_provenance_even_with_different_titles():
    from frontier_pulse.pipeline.ecosystem import build_ecosystem

    url = "https://www.anthropic.com/news/runtime-engine"
    source = _result("anthropic_sitemap", url, "Runtime engine")
    official = source.signals[0]
    official = official.model_copy(
        update={
            "tool_url": "https://www.anthropic.com/",
            "event_kind": "capability",
            "summary": "A sandboxed runtime for building and testing agent workflows.",
            "evidence": official.evidence.model_copy(update={"kind": "primary"}),
        }
    )
    sources = (
        source.model_copy(update={"signals": (official,)}),
        _result("hacker_news_algolia", url + "?utm_source=hn", "Show HN: Workspace sandbox"),
    )
    radar = build_ecosystem(load_config(), sources)
    assert len(radar["tools"]) == 1
    assert len(radar["events"][0]["evidence"]) == 2


def _result(source_id, url, title):
    from frontier_pulse.collectors.ecosystem.models import Signal, SourceResult
    from frontier_pulse.publication.schema import Evidence

    evidence = Evidence(
        source_id=source_id,
        source_url=url,
        observed_at="2026-11-28T00:00:00Z",
        published_at=None,
        external_id=None,
        kind="discovery",
    )
    return SourceResult(
        source_id=source_id,
        observed_at=NOW,
        signals=(
            Signal(
                url=url,
                name=title,
                title=title,
                summary="",
                evidence=evidence,
            ),
        ),
    )


def test_sitemap_failed_child_does_not_reset_successful_baseline():
    from frontier_pulse.collectors.ecosystem.sitemap import collect_sitemap

    source = load_config().watchlist.sitemaps[0]

    def get(url):
        if url.endswith("sitemap.xml"):
            base = "https://www.anthropic.com"
            return (
                f"<sitemapindex><sitemap><loc>{base}/a.xml</loc></sitemap>"
                f"<sitemap><loc>{base}/b.xml</loc></sitemap></sitemapindex>"
            ).encode()
        if url.endswith("b.xml"):
            raise OSError()
        return b"<urlset><url><loc>https://www.anthropic.com/news/new</loc></url></urlset>"

    result = collect_sitemap(source, NOW, get, {"https://www.anthropic.com/news/old": None})
    assert result.status == "degraded"
    assert result.sitemap is None
    assert result.signals[0].url.endswith("/news/new")
