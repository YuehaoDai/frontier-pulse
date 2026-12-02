from datetime import UTC, datetime, timedelta
from gzip import compress
from json import dumps

import httpx
import pytest

from frontier_pulse.config import load_config

NOW = datetime(2026, 11, 28, 0, tzinfo=UTC)


@pytest.mark.parametrize("path", ["/blog/topic/product", "/blog/page/2"])
def test_sitemap_rejects_topic_indexes_and_pagination(path):
    from frontier_pulse.collectors.ecosystem.sitemap import is_sitemap_article
    from frontier_pulse.config.models import Sitemap

    sitemap = Sitemap(
        id="cursor_sitemap",
        name="Cursor Blog and Changelog",
        url="https://cursor.com/sitemap.xml",
        domain="ai",
        path_prefixes=["/blog/", "/changelog/"],
    )

    assert not is_sitemap_article(sitemap, f"https://cursor.com{path}")
    assert is_sitemap_article(sitemap, "https://cursor.com/blog/topic-model-updates")


def test_sitemap_omits_indexes_and_team_pages_from_cold_start_article_budget():
    from frontier_pulse.collectors.ecosystem.sitemap import collect_sitemap

    sitemap = load_config().watchlist.sitemaps[0]
    pages = [
        ("/news", "28"),
        ("/research/team/alignment", "26"),
        ("/research/model-inference", "25"),
    ]
    xml = (
        "<urlset>"
        + "".join(
            f"<url><loc>https://www.anthropic.com{path}</loc><lastmod>2026-11-{day}</lastmod></url>"
            for path, day in pages
        )
        + "</urlset>"
    )
    result = collect_sitemap(sitemap, NOW, lambda _: xml.encode(), None)
    assert [row.url for row in result.signals] == [
        "https://www.anthropic.com/research/model-inference",
    ]


def test_collect_enriches_new_sitemap_pages_with_a_shared_bounded_budget(tmp_path):
    from frontier_pulse.pipeline.ecosystem import collect_ecosystem
    from frontier_pulse.storage.ecosystem_store import EcosystemStore

    config = load_config()
    config = config.model_copy(
        update={
            "watchlist": config.watchlist.model_copy(
                update={
                    "sitemaps": config.watchlist.sitemaps[:2],
                    "repositories": [],
                }
            ),
            "sources": config.sources.model_copy(update={"sources": []}),
        }
    )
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
        assert request.headers["range"] == "bytes=0-98303"
        assert "authorization" not in request.headers
        if request.url.path.endswith("17"):
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text=(
                    '<html><head><title>Fallback Title</title><meta property="og:title" '
                    'content="Model API &amp; Release"><meta name="description" content="fallback">'
                    '<meta property="og:description" '
                    'content="A 128K context window and JSON output">'
                    '<meta property="article:published_time" content="2026-11-28T09:00:00Z">'
                    "</head></html>"
                ),
            )
        if request.url.path.endswith("16"):
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text=(" " * (96 * 1024) + "<title>Too far into the document</title>"),
            )
        if request.url.path.endswith("15"):
            raise httpx.ReadTimeout("unavailable")
        if request.url.path.endswith("14"):
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text=(
                    "<title>Official SDK Update</title>"
                    '<meta name="description" content="Adds batching">'
                ),
            )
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


@pytest.mark.parametrize(
    "json_ld",
    [
        {"datePublished": "2026-11-19T08:00:00+02:00"},
        {"@graph": [{"@type": "Organization"}, {"datePublished": "2026-11-19T08:00:00+02:00"}]},
        [{"datePublished": "invalid"}, {"datePublished": "2026-11-19T08:00:00+02:00"}],
    ],
    ids=["object", "graph", "list"],
)
def test_json_ld_publication_time_keeps_old_sitemap_articles_out_of_digest(json_ld):
    from frontier_pulse.collectors.ecosystem.sitemap import collect_sitemap, enrich_sitemap_pages
    from frontier_pulse.pipeline.digest_candidates import build_candidates
    from frontier_pulse.pipeline.ecosystem import build_ecosystem

    config = load_config()
    source = config.watchlist.sitemaps[0]
    url = "https://www.anthropic.com/news/agent-runtime"
    xml = f"<urlset><url><loc>{url}</loc></url></urlset>".encode()
    result = collect_sitemap(source, NOW, lambda _: xml, {})
    page = (
        "<head><title>New agent runtime</title>"
        '<meta name="description" content="A sandboxed runtime for agent workflows.">'
        '<script type="application/ld+json">{malformed</script>'
        f'<script type="application/ld+json">{dumps(json_ld)}</script></head>'
    )
    (enriched,) = enrich_sitemap_pages(
        (result,),
        [source],
        frozenset(),
        httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                text=page,
                headers={
                    "Content-Type": "text/html",
                },
            )
        ),
    )
    (signal,) = enriched.signals
    assert signal.evidence.published_at == "2026-11-19T06:00:00Z"
    ecosystem = build_ecosystem(config, [enriched])
    assert len(ecosystem["events"]) == 1
    contents = {
        "benchmarks": {"cohorts": []},
        "extensions": {"extensions": [], "ranking_groups": []},
        "ecosystem": ecosystem,
    }
    candidates, _ = build_candidates(contents, {"cohorts": []}, set(), {source.id}, NOW)
    assert not candidates


@pytest.mark.parametrize(
    "url,head,body,expected",
    [
        (
            "https://mistral.ai/news/timestral",
            '<script type="application/ld+json">{"datePublished":"2026-07-15"}</script>',
            "",
            "2026-07-15T00:00:00Z",
        ),
        (
            "https://cursor.com/blog/versioned-prompts",
            "",
            " " * (64 * 1024) + '<main><time datetime="2026-11-30T00:00"></time></main>'
            '<script type="application/ld+json">'
            '{"@graph":[{"@type":"Organization"},'
            '{"datePublished":"2026-04-29T12:00:00.000Z"}]}</script>',
            "2026-04-29T12:00:00Z",
        ),
        (
            "https://openai.com/index/runtime",
            "",
            '<aside><time datetime="2024-01-02"></time></aside>'
            '<main><article><time datetime="2026-11-30T00:00"></time>'
            '<time datetime="2026-12-01T12:00:23Z"></time></article></main>',
            "2026-11-30T00:00:00Z",
        ),
        (
            "https://huggingface.co/blog/runtime",
            "",
            '<time datetime="2026-10-01T00:00:00"></time>',
            "2026-10-01T00:00:00Z",
        ),
        ("https://www.deepseek.com/news/news260821", "", "", "2026-08-21T00:00:00Z"),
        ("https://example.org/2025/05/01/post", "", "", "2025-05-01T00:00:00Z"),
        ("https://example.org/2025/02/29/post/news261301?date=2026/11/30", "", "", None),
        ("https://example.org/news/news2608210/v2025/05/01", "", "", None),
        (
            "https://example.org/2025/05/01/post",
            '<meta itemprop="datePublished" content="2026-11-30T02:00:00+02:00">',
            '<script type="application/ld+json">[{"datePublished":"2025-05-02"}]</script>',
            "2026-11-30T00:00:00Z",
        ),
    ],
    ids=[
        "date-only",
        "body-graph-past-48-kib",
        "first-main-time",
        "body-time",
        "news-slug",
        "path-date",
        "invalid-calendar-date",
        "version-or-id",
        "head-meta-wins",
    ],
)
def test_sitemap_enriches_publication_dates_across_page_and_url(url, head, body, expected):
    from frontier_pulse.collectors.ecosystem.sitemap import collect_sitemap, enrich_sitemap_pages
    from frontier_pulse.config.models import Sitemap

    source = Sitemap(
        id="fixture_sitemap",
        name="Official blog",
        url=f"https://{httpx.URL(url).host}/sitemap.xml",
        domain="ai",
    )
    xml = f"<urlset><url><loc>{url}</loc></url></urlset>".encode()
    result = collect_sitemap(source, NOW, lambda _: xml, None)
    page = (
        '<head><title>Official article</title><meta name="description" content="SDK release">'
        f"{head}</head><body>"
        '<meta property="og:title" content="Related article">'
        '<meta name="publication_date" content="2026-11-27">'
        f"{body}</body>"
    )
    (enriched,) = enrich_sitemap_pages(
        (result,),
        [source],
        frozenset(),
        httpx.MockTransport(
            lambda _: httpx.Response(200, text=page, headers={"Content-Type": "text/html"})
        ),
    )
    (signal,) = enriched.signals
    assert signal.evidence.published_at == expected
    assert (signal.title, signal.summary) == ("Official article", "SDK release")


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
        proof = Evidence(
            source_id=source,
            source_url=url,
            observed_at="2026-11-28T00:00:00Z",
            published_at=None,
            external_id=url,
            kind="primary",
        )
        signals.append(
            Signal(
                url=url,
                tool_url="https://www.anthropic.com/",
                name="Lab",
                title=title,
                summary=summary,
                evidence=proof,
                event_kind="capability",
            )
        )
        candidates.append(
            Candidate(
                id=f"item-{i}", module="ecosystem", title=title, summary=summary, evidence=(proof,)
            )
        )
    config = load_config()
    ecosystem = build_ecosystem(
        config, [SourceResult(source_id=source, observed_at=NOW, signals=tuple(signals))]
    )
    expected = {title: category for title, _, category in cases if category}
    assert {row["title"]: row["category_id"] for row in ecosystem["events"]} == expected
    digest = score_candidates(candidates, config.preferences.model_copy(update={"daily_limit": 10}))
    assert {row["title"] for row in digest.items} == set(expected)


def test_verified_watchlist_tools_use_topic_and_news_is_not_a_tool():
    from frontier_pulse.pipeline.ecosystem import build_ecosystem

    result = _result(
        "vercel_skills_repo",
        "https://github.com/vercel-labs/skills/releases/tag/v1.7.6",
        "v1.7.6",
    )
    release = result.signals[0]
    release = release.model_copy(
        update={
            "name": "vercel-labs/skills",
            "event_kind": "release",
            "version": "v1.7.6",
            "summary": "Installer skips missing project directories in copy mode.",
            "evidence": release.evidence.model_copy(update={"kind": "primary"}),
        }
    )
    signals = [
        result.model_copy(update={"signals": (release,)}),
        _result("smol_ai_news", "https://www.latent.space/p/ai-news", "Week in review"),
    ]
    tools = build_ecosystem(load_config(), signals)["tools"]
    (tool,) = tools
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
    assert [s.url.rsplit("/", 1)[-1] for s in changed.signals] == ["new-paper"]
    assert changed.sitemap["https://www.anthropic.com/news/article-1"] == "2026-11-28"
    assert collect_sitemap(sitemap, NOW, get, changed.sitemap).signals == ()


@pytest.mark.parametrize("lastmod", ["2026-11-13", "2026-11-14T01:00:00+02:00"])
def test_sitemap_omits_new_urls_with_old_lastmod_from_incremental_signals(lastmod):
    from frontier_pulse.collectors.ecosystem.sitemap import collect_sitemap

    sitemap = load_config().watchlist.sitemaps[0]
    root = "https://www.anthropic.com/news"
    xml = (
        f"<urlset><url><loc>{root}/restored</loc><lastmod>{lastmod}</lastmod></url>"
        f"<url><loc>{root}/at-cutoff</loc><lastmod>2026-11-14T00:00:00Z</lastmod></url>"
        f"<url><loc>{root}/undated</loc></url></urlset>"
    ).encode()
    result = collect_sitemap(sitemap, NOW, lambda _: xml, {})
    assert {row.url for row in result.signals} == {f"{root}/at-cutoff", f"{root}/undated"}
    assert f"{root}/restored" in result.sitemap


def _sitemap_run(source, at, pages, articles=(), *, publication_dates=None):
    from frontier_pulse.collectors.ecosystem.models import Signal, SourceResult
    from frontier_pulse.public_data import utc_time
    from frontier_pulse.publication.schema import Evidence

    return SourceResult(
        source_id=source.id,
        observed_at=at,
        sitemap=pages,
        signals=tuple(
            Signal(
                url=url,
                name=source.name,
                title=url.rsplit("/", 1)[-1],
                summary=summary,
                event_kind="capability",
                evidence=Evidence(
                    source_id=source.id,
                    source_url=url,
                    observed_at=utc_time(at),
                    published_at=(publication_dates or {}).get(url),
                    external_id=url,
                    kind="primary",
                ),
            )
            for url, summary in articles
        ),
    )


def test_sitemap_first_baseline_requires_recent_publication_in_archived_results(tmp_path):
    from frontier_pulse.pipeline.ecosystem import build_ecosystem
    from frontier_pulse.storage.ecosystem_store import EcosystemStore

    config = load_config()
    source = config.watchlist.sitemaps[0]
    root = "https://www.anthropic.com/news"
    undated = f"{root}/agent-runtime"
    stale = f"{root}/legacy-inference"
    recent = f"{root}/structured-tools"
    retried = f"{root}/async-tool-calls"
    added = f"{root}/batch-api"
    first = NOW - timedelta(days=2)
    baseline = _sitemap_run(
        source,
        first,
        dict.fromkeys([undated, stale, recent, retried], "2026-11-26"),
        (
            (undated, "Introduces a sandboxed runtime for agent workflows."),
            (stale, "Adds streaming inference and a tokenizer API."),
            (recent, "Supports structured responses with typed tool calls."),
        ),
        publication_dates={stale: "2026-11-13T23:59:59Z", recent: "2026-11-14T00:00:00Z"},
    )
    incremental = _sitemap_run(
        source,
        NOW,
        {**baseline.sitemap, added: None},
        (
            (retried, "Enables asynchronous calls in the SDK."),
            (added, "Introduces a batch API for parallel inference."),
        ),
    )
    retry, new_page = incremental.signals
    retry = retry.model_copy(
        update={
            "evidence": retry.evidence.model_copy(update={"observed_at": "2026-11-26T00:00:00Z"})
        }
    )
    incremental = incremental.model_copy(update={"signals": (retry, new_page)})
    store = EcosystemStore(tmp_path / "state.db")
    store.save(config.domain, first, [baseline])
    store.save(config.domain, NOW, [incremental])

    events = build_ecosystem(config, [incremental], as_of=NOW, store=store)["events"]
    assert {event["evidence"][0]["source_url"] for event in events} == {recent, added}


def test_sitemap_partial_cold_start_does_not_publish_undated_pages():
    from frontier_pulse.pipeline.ecosystem import build_ecosystem

    config = load_config()
    source = config.watchlist.sitemaps[0]
    url = "https://www.anthropic.com/news/legacy-runtime"
    partial = _sitemap_run(
        source, NOW, None, [(url, "Supports native streaming inference in the runtime.")]
    ).model_copy(update={"status": "degraded", "issue_code": "incomplete"})

    assert build_ecosystem(config, [partial])["events"] == []


def test_official_history_filters_sitemap_churn_using_earlier_baselines(tmp_path):
    from frontier_pulse.pipeline.ecosystem import build_ecosystem
    from frontier_pulse.storage.ecosystem_store import EcosystemStore

    config = load_config()
    source = config.watchlist.sitemaps[0]
    root = "https://www.anthropic.com/news"
    old = f"{root}/legacy-runtime"
    restored = f"{root}/restored-runtime"
    new = f"{root}/new-runtime"
    store = EcosystemStore(tmp_path / "state.db")
    batches = (
        _sitemap_run(source, NOW - timedelta(days=15), {old: "2024-10-01"}),
        _sitemap_run(source, NOW - timedelta(days=3), {restored: None}),
        _sitemap_run(source, NOW - timedelta(days=2), {}),
        _sitemap_run(
            source,
            NOW - timedelta(days=1),
            {old: "2026-11-27", restored: None, new: None},
            (
                (old + "?utm_source=fixture", "An older API with support for streaming."),
                (restored, "An earlier runtime release with sandbox support."),
                (new, "Introduces a batch API for parallel inference."),
            ),
        ),
    )
    for result in batches:
        store.save(config.domain, result.observed_at, [result])

    # A recent attempt may also arrive directly from the publication selector.
    ecosystem = build_ecosystem(config, [batches[-1]], as_of=NOW, store=store)
    assert [event["evidence"][0]["source_url"] for event in ecosystem["events"]] == [new]


def test_collect_retries_only_unenriched_new_sitemap_articles(tmp_path):
    from frontier_pulse.pipeline.ecosystem import build_ecosystem, collect_ecosystem
    from frontier_pulse.storage.ecosystem_store import EcosystemStore

    config = load_config()
    source = config.watchlist.sitemaps[0]
    config = config.model_copy(
        update={
            "sources": config.sources.model_copy(update={"sources": []}),
            "watchlist": config.watchlist.model_copy(
                update={"sitemaps": [source], "repositories": []}
            ),
        }
    )
    root = "https://www.anthropic.com/news"
    old = f"{root}/old-release"
    legacy_update = f"{root}/lastmod-event-without-saved-baseline"
    missed = f"{root}/missed-release"
    enriched = f"{root}/enriched-release"
    pages = dict.fromkeys([old, legacy_update, missed, enriched])
    placeholder = "官方站点新增该页面（Sitemap）。"
    store = EcosystemStore(tmp_path / "state.db")
    first, previous = NOW - timedelta(days=2), NOW - timedelta(days=1)
    store.save(config.domain, first, [_sitemap_run(source, first, {old: None})])
    store.save(
        config.domain,
        previous,
        [
            _sitemap_run(
                source,
                previous,
                pages,
                (
                    (old, placeholder),
                    (legacy_update, "官方站点更新该页面的修改时间（Sitemap）。"),
                    (missed, placeholder),
                    (enriched, "Introduces a streaming inference API."),
                ),
            )
        ],
    )
    requests = []

    def respond(request):
        if request.url.path == "/sitemap.xml":
            xml = "".join(f"<url><loc>{url}</loc></url>" for url in pages)
            return httpx.Response(200, text=f"<urlset>{xml}</urlset>")
        requests.append(str(request.url))
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            text=(
                "<head><title>New reasoning model API</title>"
                '<meta name="description" '
                'content="Adds structured tool calls and output streaming.">'
                '<meta property="article:published_time" content="2026-11-26T12:00:00Z"></head>'
            ),
        )

    transport = httpx.MockTransport(respond)
    (result,) = collect_ecosystem(config, store, NOW, transport=transport)
    assert requests == [missed]
    (recovered,) = result.signals
    assert recovered.title == "New reasoning model API"
    assert recovered.summary == "Adds structured tool calls and output streaming."
    assert recovered.evidence.observed_at == "2026-11-27T00:00:00Z"
    assert recovered.evidence.published_at == "2026-11-26T12:00:00Z"
    assert store.source_history(config.domain, source.id, NOW) == result

    later = NOW + timedelta(days=1)
    (result,) = collect_ecosystem(config, store, later, transport=transport)
    assert result.signals == ()
    assert requests == [missed]
    events = build_ecosystem(config, [result], store=store)["events"]
    assert {event["evidence"][0]["source_url"] for event in events} == {enriched, missed}


def test_discovery_and_watchlists_are_isolated_and_keep_provenance(tmp_path, monkeypatch):
    from frontier_pulse.pipeline.ecosystem import collect_ecosystem
    from frontier_pulse.storage.ecosystem_store import EcosystemStore

    monkeypatch.setenv("GITHUB_TOKEN", "test-header")
    config = load_config()
    sitemap_urls = {str(row.url) for row in config.watchlist.sitemaps}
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
        assert str(request.url) in sitemap_urls
        return httpx.Response(200, text="<urlset/>")

    store = EcosystemStore(tmp_path / "radar.db")
    results = collect_ecosystem(config, store, NOW, transport=httpx.MockTransport(public))
    by_id = {result.source_id: result for result in results}
    watchlist_ids = {row.id for row in (*config.watchlist.sitemaps, *config.watchlist.repositories)}
    assert by_id.keys() == watchlist_ids | {
        "github_trending",
        "hacker_news_algolia",
        "smol_ai_news",
    }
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
            return httpx.Response(
                200,
                text=(
                    "# Astro\n\nIsolates LLM inference in reproducible containers "
                    "for local workflows."
                    "\nRuns tasks with filesystem isolation and configurable process limits."
                ),
            )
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
    verified = verified.model_copy(
        update={
            "repository": "team/stack",
            "summary": "Monitors agent workloads and test runs locally.",
            "stars": 1400,
            "stars_delta": 180,
            "delta_window": "day",
            "readme": (
                "Runs test suites in isolated workers and summarizes failures by configuration."
            ),
            "evidence": verified.evidence.model_copy(update={"kind": "primary"}),
        }
    )
    trailing = trailing.model_copy(update={"signals": (verified,)})
    other = _result("smol_ai_news", "https://github.com/team/stack", "New build engine")
    (tool,) = build_ecosystem(load_config(), (trailing, other))["tools"]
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
