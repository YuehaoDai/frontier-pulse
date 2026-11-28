from datetime import UTC, datetime, timedelta
from gzip import compress

import httpx
import pytest

from frontier_pulse.config import load_config

NOW = datetime(2026, 11, 28, 0, tzinfo=UTC)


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
    assert by_id["codex_repo"].signals[0].evidence.kind == "primary"
    assert "预发布" in by_id["codex_repo"].signals[0].summary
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
                    f'<p>Project engine</p><a href="/team/astro/stargazers">{stars}</a></article>'
                ),
            )
        rescans += 1
        return httpx.Response(
            200,
            json={
                "full_name": "team/astro",
                "html_url": "https://github.com/team/astro",
                "private": False,
                "description": "A container isolation runtime",
                "stargazers_count": stars,
                "created_at": "2026-11-26T00:00:00Z",
            },
        )

    store = EcosystemStore(tmp_path / "state.sqlite")
    transport = httpx.MockTransport(public)
    first = collect_ecosystem(config, store, NOW, transport=transport)
    initial = build_ecosystem(config, first)
    assert initial["tools"][0]["category_id"] == "uncategorized"
    assert initial["events"] == []
    collect_ecosystem(config, store, NOW + timedelta(hours=1), transport=transport)
    assert rescans == 0
    flat = collect_ecosystem(config, store, NOW + timedelta(days=1), transport=transport)
    assert build_ecosystem(config, flat)["events"] == []
    stars = 180
    later = collect_ecosystem(config, store, NOW + timedelta(days=2), transport=transport)
    refreshed = build_ecosystem(config, later)
    assert rescans == 2
    assert refreshed["tools"][0]["category_id"] == "local_runtime_sandbox"
    assert len(refreshed["events"]) == 1
    assert {e["kind"] for e in refreshed["events"][0]["evidence"]} == {"discovery", "primary"}
    observation = store.observations(config.domain)[0]
    assert observation.first_seen_at == NOW
    assert observation.status == "confirmed"


@pytest.mark.parametrize("threshold,expected", [(0, 2), (64, 1)])
def test_simhash_threshold_controls_nonidentical_text_matches(threshold, expected):
    from frontier_pulse.pipeline.ecosystem import build_ecosystem

    results = (
        _result("github_trending", "https://github.com/team/astro", "Fresh workspace accelerator"),
        _result("smol_ai_news", "https://latent.space/p/astro", "Workspace accelerator launches"),
    )
    assert (
        len(build_ecosystem(load_config(), results, simhash_distance=threshold)["tools"])
        == expected
    )


def test_cross_source_canonical_url_and_release_identity_merge_all_evidence():
    from frontier_pulse.pipeline.ecosystem import build_ecosystem

    trailing = _result("github_trending", "https://github.com/Team/Stack/?utm_source=feed", "Stack")
    other = _result("smol_ai_news", "https://github.com/team/stack", "New build engine")
    assert len(build_ecosystem(load_config(), (trailing, other))["tools"]) == 1
    assert len(build_ecosystem(load_config(), (trailing, other))["tools"][0]["evidence"]) == 2


def test_official_page_and_discovery_share_provenance_even_with_different_titles():
    from frontier_pulse.pipeline.ecosystem import build_ecosystem

    url = "https://www.anthropic.com/news/runtime-engine"
    source = _result("anthropic_sitemap", url, "Runtime engine")
    official = source.signals[0]
    official = official.model_copy(
        update={
            "tool_url": "https://www.anthropic.com/",
            "event_kind": "capability",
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
