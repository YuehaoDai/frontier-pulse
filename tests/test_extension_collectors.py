import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import httpx
import pytest

from frontier_pulse.cli import main
from frontier_pulse.config import load_config

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"
NOW = datetime(2026, 11, 28, 12, tzinfo=UTC)
SOURCE_IDS = (
    "skills_sh_trending",
    "skills_sh_leaderboard",
    "official_mcp_registry",
    "mcp_toplist",
)
UNTRUSTED = "UNTRUSTED_INSTRUCTIONS_TEST_MARKER"


def _skills(view: str, count: int) -> str:
    row = {
        "source": "sample-org/sample-skills",
        "skillId": "debugging",
        "name": "Debugging",
        "installs": count,
        "isOfficial": True,
    }
    if view == "all-time":
        row["weeklyInstalls"] = [3, 80]
    flight = (
        "a:"
        + json.dumps(
            [
                "$",
                "$L2",
                None,
                {
                    "view": view,
                    "initialSkills": [row],
                    "totalSkills": 40,
                },
            ]
        )
        + "\n"
    )
    cut = flight.index("initialSkills") + 5
    return "".join(
        f"<script>self.__next_f.push({json.dumps([1, part])})</script>"
        for part in (flight[:cut], flight[cut:])
    )


def _audits(snyk: str) -> str:
    return f"""
    <h1>Security Audits</h1>
    <a class="group grid grid-cols-[2.5rem_1fr]" href="/sample-org/sample-skills/debugging">
      <div>1</div><div><h3>Debugging</h3><p>sample-org/sample-skills</p></div>
      <div><span>Safe</span></div><div><span>0 alerts</span></div><div><span>{snyk}</span></div>
    </a>
    """


TOPLIST = """
<table><thead><tr><th>Rank</th><th>Server</th><th>Score<a href="/methodology">i</a></th>
  <th>Organization</th>
  <th>First listed</th><th>Versions</th><th>Stars</th><th>Repository</th></tr></thead>
<tbody><tr><td># 1</td><td><a href="/server/io.github.sample-org%2Fsample-server">Sample MCP</a>
  <span>No credentials</span></td><td>73.4 /100</td><td>sample-org</td><td>Jul 25, 2026</td>
  <td>14</td><td>4,239</td><td><a href="https://github.com/sample-org/sample-server">GitHub</a>
  </td></tr>
  <tr><td># 2</td><td><a href="/server/glama%2Fsample-org%2Fother-service">Other MCP</a></td>
  <td>68.2/100</td><td>sample-org</td><td>Aug 5, 2026</td><td>2</td><td>850</td>
  <td><a href="https://github.com/sample-org/other-service">GitHub</a></td></tr>
</tbody></table><a href="/mcp-server-list?page=2">Next</a>
"""


def _public_catalog(request: httpx.Request, *, snyk: str = "Low Risk") -> httpx.Response:
    url = request.url
    path = url.path
    if url.host == "www.skills.sh":
        if path == "/audits":
            return httpx.Response(200, text=_audits(snyk))
        view, count = ("trending", 22) if path == "/trending" else ("all-time", 390)
        return httpx.Response(200, text=_skills(view, count))
    if path == "/v0.1/servers":
        cursor = url.params.get("cursor")
        name = "io.github.sample-org/sample-server" if cursor is None else "org.example/second"
        package = "@sample-org/server" if cursor is None else "second && echo unsafe"
        return httpx.Response(
            200,
            json={
                "servers": [
                    {
                        "server": {
                            "name": name,
                            "title": "Sample search service",
                            "description": "Search sample records",
                            "repository": {"url": "https://github.com/sample-org/sample-server"},
                            "packages": [
                                {
                                    "registryType": "npm",
                                    "identifier": package,
                                    "version": "1.2.3",
                                    "packageArguments": [{"value": UNTRUSTED}],
                                }
                            ],
                            "version": "1.2.3",
                        },
                        "_meta": {
                            "io.modelcontextprotocol.registry/official": {"status": "active"}
                        },
                    }
                ],
                "metadata": {
                    "count": 1,
                    **({"nextCursor": "opaque +/="} if cursor is None else {}),
                },
            },
        )
    if url.host == "registry.smithery.ai" and path == "/skills":
        return httpx.Response(
            200,
            json={
                "skills": [
                    {
                        "namespace": "sm-sample",
                        "slug": "catalog-alias",
                        "displayName": "Sample debugging",
                        "description": "Testing and debugging",
                        "gitUrl": "https://github.com/sample-org/sample-skills/tree/main/skills/debugging",
                        "categories": ["Coding", {"prompt": UNTRUSTED}],
                        "totalActivations": 34,
                        "externalStars": 9,
                        "verified": True,
                        "prompt": UNTRUSTED,
                        "servers": [{"content": UNTRUSTED}],
                        "installCommand": UNTRUSTED,
                    }
                ],
                "pagination": {"currentPage": 1, "pageSize": 100, "totalCount": 1, "totalPages": 1},
            },
        )
    if url.host == "registry.smithery.ai" and path == "/servers":
        return httpx.Response(
            200,
            json={
                "servers": [
                    {
                        "qualifiedName": "sample-org/sample-server-mcp",
                        "displayName": "Sample search",
                        "description": "Search local knowledge",
                        "homepage": "https://github.com/sample-org/sample-server#readme",
                        "verified": True,
                        "useCount": 76,
                    }
                ],
                "pagination": {"currentPage": 1, "pageSize": 100, "totalCount": 1, "totalPages": 1},
            },
        )
    if url.host == "mcptoplist.com" and path == "/mcp-server-list":
        return httpx.Response(200, text=TOPLIST)
    pytest.fail(f"Unexpected offline request to {url.host}{path}")


def _collect(ids: tuple[str, ...], handler=_public_catalog, *, config=None):
    from frontier_pulse.collectors.extensions import collect_extensions

    return collect_extensions(
        config or load_config(CONFIG_DIR),
        ids,
        transport=httpx.MockTransport(handler),
        observed_at=NOW,
    )


def _config_with_smithery():
    from frontier_pulse.config.models import Cadence, ModuleName, Source, SourceTier

    base = load_config(CONFIG_DIR)
    existing = {row.id for row in base.sources.sources}
    extra = [
        row
        for row in (
            Source(
                id="smithery_skills",
                name="Smithery Skills Registry",
                url="https://registry.smithery.ai/skills",
                tier=SourceTier.T1_5,
                module=ModuleName.EXTENSIONS,
                cadence=Cadence.WEEKLY,
                domain="ai",
                description="Legacy Smithery skills JSON fixture.",
            ),
            Source(
                id="smithery_servers",
                name="Smithery MCP Servers",
                url="https://www.smithery.ai/servers",
                tier=SourceTier.T1_5,
                module=ModuleName.EXTENSIONS,
                cadence=Cadence.WEEKLY,
                domain="ai",
                description="Legacy Smithery servers JSON fixture.",
            ),
        )
        if row.id not in existing
    ]
    return base.model_copy(
        update={
            "sources": base.sources.model_copy(
                update={"sources": [*base.sources.sources, *extra]}
            )
        }
    )


def test_collect_extensions_is_registered(capfd: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as result:
        main(["collect-extensions", "--help"])
    assert result.value.code == 0, capfd.readouterr().err


def test_collects_all_public_catalog_shapes_and_follows_registry_cursor() -> None:
    results = _collect(SOURCE_IDS)
    assert [(x.source_id, x.status, len(x.items)) for x in results] == [
        (source, "ok", 2 if source in {"official_mcp_registry", "mcp_toplist"} else 1)
        for source in SOURCE_IDS
    ]
    trend, all_time, official, toplist = (result.items[0] for result in results)
    assert (
        trend.canonical_id
        == all_time.canonical_id
        == ("skill:github.com/sample-org/sample-skills/debugging")
    )
    assert trend.metrics.recent_installs == 22
    assert trend.metrics.total_installs is None
    assert trend.metrics.weekly_installs is None
    assert all_time.metrics.total_installs == 390
    assert all_time.metrics.weekly_installs == 80
    assert official.canonical_id == toplist.canonical_id == "mcp:io.github.sample-org/sample-server"
    assert official.install_command == "npx @sample-org/server@1.2.3"
    assert results[2].items[1].install_command is None
    assert toplist.metrics.composite_score == 73.4
    assert toplist.metrics.stars == 4239
    assert toplist.name == "Sample MCP"
    assert results[-1].items[1].canonical_id == "mcp:glama/sample-org/other-service"


def test_skills_trending_derives_ranked_weekly_installs_after_redirect_to_all_time() -> None:
    rows = [
        {
            "source": "sample-org/sample-skills",
            "skillId": "steady",
            "name": "Steady Skill",
            "installs": 5000,
            "weeklyInstalls": [120, 90],
            "isOfficial": False,
        },
        {
            "source": "sample-org/sample-skills",
            "skillId": "dormant",
            "name": "Dormant Skill",
            "installs": 9000,
            "weeklyInstalls": [50, 0],
            "isOfficial": False,
        },
        {
            "source": "sample-org/sample-skills",
            "skillId": "debugging",
            "name": "Debugging",
            "installs": 400,
            "weeklyInstalls": [10, 250],
            "isOfficial": True,
        },
        {
            "source": "sample-org/sample-skills",
            "skillId": "tie-higher-total",
            "name": "Tie Higher Total",
            "installs": 8000,
            "weeklyInstalls": [30, 90],
            "isOfficial": False,
        },
    ]
    flight = (
        "59:"
        + json.dumps(
            ["$", "$L67", None, {"view": "all-time", "initialSkills": rows, "totalSkills": 9641}]
        )
        + "\n"
    )
    html = f"<script>self.__next_f.push({json.dumps([1, flight])})</script>"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/trending":
            return httpx.Response(307, headers={"Location": "/"})
        if request.url.path == "/":
            return httpx.Response(200, text=html)
        if request.url.path == "/audits":
            return httpx.Response(200, text=_audits("Low Risk"))
        pytest.fail(f"Unexpected request {request.url}")

    (result,) = _collect(("skills_sh_trending",), handler)
    assert result.status == "ok", result.error
    assert result.upstream_total == 9641
    assert result.has_more is True
    assert [item.name for item in result.items] == [
        "Debugging",
        "Tie Higher Total",
        "Steady Skill",
    ]
    assert [
        (
            item.metrics.rank,
            item.metrics.recent_installs,
            item.metrics.weekly_installs,
            item.metrics.total_installs,
        )
        for item in result.items
    ] == [
        (1, 250, 250, 400),
        (2, 90, 90, 8000),
        (3, 90, 90, 5000),
    ]


def test_smithery_skill_output_contains_only_allowlisted_metadata() -> None:
    cfg = _config_with_smithery()
    skill_res, server_res = _collect(("smithery_skills", "smithery_servers"), config=cfg)
    (item,) = skill_res.items
    assert item.description == "Testing and debugging"
    assert item.source_url == "https://registry.smithery.ai/skills/sm-sample/catalog-alias"
    assert item.metrics.activations == 34
    assert item.topics == ("Coding",)
    assert item.install_command == "npx skills add sample-org/sample-skills --skill debugging"
    assert item.canonical_id == "skill:github.com/sample-org/sample-skills/debugging"
    assert item.security.status == "yellow"
    assert server_res.items[0].metrics.activations == 76
    assert (
        server_res.items[0].source_url
        == "https://registry.smithery.ai/servers/sample-org/sample-server-mcp"
    )
    serialized = skill_res.model_dump_json()
    assert UNTRUSTED not in serialized
    assert '"prompt"' not in serialized


@pytest.mark.parametrize(
    ("snyk", "expected"),
    [
        ("Low Risk", "green"),
        ("Med Risk", "yellow"),
        ("Critical", "red"),
        ("Pending", "yellow"),
    ],
)
def test_security_status_uses_audit_badges_not_publisher_claims(snyk: str, expected: str) -> None:
    (result,) = _collect(("skills_sh_leaderboard",), partial(_public_catalog, snyk=snyk))
    (item,) = result.items
    assert item.security.status == expected
    assert {check.provider for check in item.security.audit_signals} == {
        "Gen Agent Trust Hub",
        "Socket",
        "Snyk",
    }
    assert item.security.risk_notes


def test_excluded_redirect_is_never_fetched_and_other_sources_survive() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host != "sub.clawhub.ai"
        if request.url.host == "mcptoplist.com":
            return httpx.Response(302, headers={"Location": "https://sub.clawhub.ai/skills"})
        return _public_catalog(request)

    failed, good = _collect(("mcp_toplist", "skills_sh_leaderboard"), handler)
    assert failed.status == "failed"
    assert "excluded host" in (failed.error or "")
    assert not failed.items
    assert good.status == "ok" and len(good.items) == 1


def test_late_page_failure_discards_partial_source_and_keeps_http_status() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("cursor") == "opaque +/=":
            return httpx.Response(503, text=UNTRUSTED)
        return _public_catalog(request)

    (result,) = _collect(("official_mcp_registry",), handler)
    assert result.status == "failed"
    assert result.http_status == 503
    assert result.items == ()
    assert result.error and UNTRUSTED not in result.error


def test_unrecognized_page_is_failed_instead_of_silently_empty() -> None:
    (result,) = _collect(("mcp_toplist",), lambda _: httpx.Response(200, text="<html>Oops</html>"))
    assert result.status == "failed"
    assert result.http_status == 200
    assert result.error


def test_skills_leaderboard_supports_verified_domain_sources_without_inventing_git_links() -> None:
    body = _skills("trending", 22)
    body = body.replace("sample-org/sample-skills", "skills.example.org")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/trending":
            return httpx.Response(200, text=body)
        if request.url.path == "/audits":
            return httpx.Response(200, text=_audits("Low Risk"))
        pytest.fail("Domain source metadata must not trigger a request to the publisher")

    (result,) = _collect(("skills_sh_trending",), handler)
    (item,) = result.items
    assert item.canonical_id == "skill:skills.example.org/debugging"
    assert item.source_url == "https://www.skills.sh/site/skills.example.org/debugging"
    assert item.repo_url is None
    assert item.install_command is None
    assert item.security.status == "yellow"


def test_skill_audit_page_unavailable_keeps_metadata_but_never_gives_green() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/audits":
            return httpx.Response(503, text=UNTRUSTED)
        return _public_catalog(request)

    (result,) = _collect(("skills_sh_leaderboard",), handler)
    assert result.status == "ok"
    assert result.http_status == 200
    assert result.warnings == ("skills.sh audit coverage unavailable (HTTP 503)",)
    assert result.items[0].security.status == "yellow"


def test_cli_exports_reports_from_database_after_an_isolated_source_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "mcptoplist.com":
            return httpx.Response(503, text=UNTRUSTED)
        if request.url.host == "www.skills.sh" and request.url.path == "/":
            rows = [
                {
                    "source": "sample-org/sample-skills",
                    "skillId": "debugging",
                    "name": "Debugging",
                    "installs": 390,
                    "weeklyInstalls": [3, 80],
                    "isOfficial": True,
                },
                *[
                    {
                        "source": "weather/stations",
                        "skillId": f"forecast-{index}",
                        "name": f"Local Weather Station {index}",
                    }
                    for index in range(7)
                ],
            ]
            flight = (
                "a:"
                + json.dumps(
                    [
                        "$",
                        "$L2",
                        None,
                        {"view": "all-time", "initialSkills": rows, "totalSkills": 8},
                    ]
                )
                + "\n"
            )
            return httpx.Response(
                200, text=f"<script>self.__next_f.push({json.dumps([1, flight])})</script>"
            )
        return _public_catalog(request)

    client_class = httpx.Client

    def offline_client(*args, **kwargs):
        return client_class(*args, **{**kwargs, "transport": httpx.MockTransport(handler)})

    monkeypatch.setattr(httpx, "Client", offline_client)
    database = tmp_path / "pulse.sqlite"
    latest = tmp_path / "extensions"
    assert (
        main(
            [
                "collect-extensions",
                "--config-dir",
                str(CONFIG_DIR),
                "--db",
                str(database),
                "--out-dir",
                str(tmp_path),
                "--sources",
                "skills_sh_leaderboard,mcp_toplist",
            ]
        )
        == 0
    )
    records = json.loads((latest / "latest.json").read_text(encoding="utf-8"))
    assert records["schema_version"] == 1
    assert records["domain"] == "ai"
    assert [(row["status"], row["item_count"]) for row in records["source_runs"]] == [
        ("ok", 8),
        ("failed", 0),
    ]
    assert records["source_runs"][1]["error"] == "HTTP 503"
    assert records["uncategorized"]["item_count"] == 7
    assert {row["category"] for row in records["items"] if row["category_confidence"] == 0} == {
        "uncategorized"
    }
    assert (
        next(row for row in records["items"] if row["category_confidence"] > 0)["category"]
        == "coding_engineering"
    )
    with closing(sqlite3.connect(database)) as connection:
        persisted = [
            json.loads(row[0])
            for row in connection.execute("SELECT item_json FROM extension_items")
        ]
    zero_confidence = [row for row in persisted if row["category_confidence"] == 0]
    assert len(zero_confidence) == 7
    assert {row["category"] for row in zero_confidence} == {"uncategorized"}
    assert UNTRUSTED not in json.dumps(records)
    markdown = (latest / "latest.md").read_text(encoding="utf-8")
    assert "本周黑马" in markdown
    categories, fallback = markdown.split("## 未归类（uncategorized）")
    assert "###" not in fallback
    assert "Local Weather Station" not in categories
    assert "7 条" in fallback
    assert fallback.count("Local Weather Station") == 5

    def forbid_http(*args, **kwargs):
        pytest.fail("report-extensions must read only the SQLite snapshot")

    monkeypatch.setattr(httpx, "Client", forbid_http)
    output = tmp_path / "offline.json"
    assert (
        main(
            [
                "report-extensions",
                "--db",
                str(database),
                "--out",
                str(tmp_path / "offline.md"),
                "--json-out",
                str(output),
            ]
        )
        == 0
    )
    assert json.loads(output.read_text(encoding="utf-8")) == records
    assert (tmp_path / "offline.md").read_text(encoding="utf-8") == markdown
