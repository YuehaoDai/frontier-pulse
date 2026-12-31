import re
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

from frontier_pulse.config import Cadence, ConfigError, ModuleName, SourceTier, load_config


def edit_document(directory: Path, filename: str, edit: Callable[[dict], None]) -> None:
    path = directory / filename
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    edit(document)
    path.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")


def test_loads_another_domain_and_inherits_source_domain(config_dir: Path) -> None:
    config = load_config(config_dir)

    assert config.domain == "quantum_computing"
    source = config.sources.sources[0]
    assert source.domain == "quantum_computing"
    assert source.tier is SourceTier.T1
    assert source.module is ModuleName.BENCHMARKS
    assert source.cadence is Cadence.WEEKLY
    assert str(source.url) == "https://example.org/evaluations"
    assert config.watchlist.repositories[0].track_releases is True
    assert config.preferences.daily_limit == 8
    assert config.preferences.weights.frontier == 30


@pytest.mark.parametrize(
    ("filename", "section", "field", "value"),
    [
        ("sources.yaml", "sources", "tier", "T3"),
        ("sources.yaml", "sources", "tier", b"T1"),
        ("sources.yaml", "sources", "cadence", "minutely"),
        ("sources.yaml", "sources", "module", "unregistered"),
        ("sources.yaml", "sources", "id", "Not an ID"),
        ("sources.yaml", "sources", "name", "  "),
        ("sources.yaml", "sources", "unknown_field", "value"),
        ("sources.yaml", "sources", "url", "not-a-url"),
        ("sources.yaml", "sources", "url", "ftp://example.org/"),
        ("sources.yaml", "sources", "url", "https:/example.org/"),
        ("sources.yaml", "sources", "url", "https://example.org/path with space"),
        ("sources.yaml", "excluded_sources", "reason", "   "),
        ("watchlist.yaml", "sitemaps", "url", "https://"),
        ("watchlist.yaml", "sitemaps", "path_prefixes", ["relative/path"]),
        ("watchlist.yaml", "repositories", "track_releases", "true"),
        ("watchlist.yaml", "repositories", "repo", "https://github.com/sample/tool"),
        ("taxonomy.yaml", "extension_categories", "keywords", []),
    ],
)
def test_rejects_invalid_record_fields(
    config_dir: Path, filename: str, section: str, field: str, value: object
) -> None:
    def change_field(document):
        document[section][0][field] = value

    edit_document(config_dir, filename, change_field)

    with pytest.raises(ConfigError, match=re.escape(f"{filename}:{section}[0].{field}")):
        load_config(config_dir)


@pytest.mark.parametrize("version", [True, 1.0, "1", 2])
def test_requires_integer_schema_version_one(config_dir: Path, version: object) -> None:
    edit_document(config_dir, "sources.yaml", lambda doc: doc.update(schema_version=version))

    with pytest.raises(ConfigError, match="sources.yaml:schema_version"):
        load_config(config_dir)


def test_reports_missing_file(config_dir: Path) -> None:
    (config_dir / "watchlist.yaml").unlink()

    with pytest.raises(ConfigError, match=r"watchlist\.yaml: file not found"):
        load_config(config_dir)


def test_reports_yaml_syntax_location(config_dir: Path) -> None:
    (config_dir / "taxonomy.yaml").write_text("domain: ]\n", encoding="utf-8")

    with pytest.raises(ConfigError, match=r"taxonomy\.yaml:1:9: invalid YAML"):
        load_config(config_dir)


def test_reports_yaml_duplicate_key_location(config_dir: Path) -> None:
    path = config_dir / "sources.yaml"
    path.write_text("schema_version: 1\nschema_version: 1\n", encoding="utf-8")

    with pytest.raises(ConfigError, match=r"sources\.yaml:2:1: duplicate YAML key"):
        load_config(config_dir)


@pytest.mark.parametrize("content", ["", "[]\n"])
def test_requires_yaml_mapping(config_dir: Path, content: str) -> None:
    (config_dir / "sources.yaml").write_text(content, encoding="utf-8")

    with pytest.raises(ConfigError, match=r"sources\.yaml: expected a YAML mapping"):
        load_config(config_dir)


def test_rejects_url_credentials_without_echoing(config_dir: Path) -> None:
    marker = "fixture-userinfo-marker"

    def add_userinfo(document):
        document["sources"][0]["url"] = f"https://{marker}@example.org/"

    edit_document(config_dir, "sources.yaml", add_userinfo)

    with pytest.raises(ConfigError, match=r"sources\[0\]\.url: .*credentials") as error:
        load_config(config_dir)

    assert marker not in str(error.value)


def test_reports_duplicate_source_id_and_original_location(config_dir: Path) -> None:
    def duplicate_source(document):
        document["sources"].append(document["sources"][0].copy())

    edit_document(config_dir, "sources.yaml", duplicate_source)

    with pytest.raises(ConfigError, match=r"sources\.yaml:sources\[1\]\.id: duplicate ID") as error:
        load_config(config_dir)

    assert "sources.yaml:sources[0].id" in str(error.value)


def test_feed_id_is_shared_with_watchlist(config_dir: Path) -> None:
    def reuse_source_id(document):
        document["sitemaps"][0]["id"] = "operator_evaluations"

    edit_document(config_dir, "watchlist.yaml", reuse_source_id)

    with pytest.raises(ConfigError, match=r"watchlist\.yaml:sitemaps\[0\]\.id: duplicate ID"):
        load_config(config_dir)


def test_excluded_source_id_cannot_be_active(config_dir: Path) -> None:
    def reuse_source_id(document):
        document["excluded_sources"][0]["id"] = "operator_evaluations"

    edit_document(config_dir, "sources.yaml", reuse_source_id)

    with pytest.raises(ConfigError, match=r"sources\.yaml:excluded_sources\[0\]\.id: duplicate ID"):
        load_config(config_dir)


def test_github_repository_slug_is_case_insensitively_unique(config_dir: Path) -> None:
    def add_duplicate_repo(document):
        document["repositories"].append(
            {
                **document["repositories"][0],
                "id": "second_runtime",
                "repo": "Sample-Org/Quantum-Runtime",
            }
        )

    edit_document(config_dir, "watchlist.yaml", add_duplicate_repo)

    with pytest.raises(
        ConfigError, match=r"watchlist\.yaml:repositories\[1\]\.repo: duplicate repo"
    ):
        load_config(config_dir)


def test_duplicate_taxonomy_category_ids_are_rejected(config_dir: Path) -> None:
    def reuse_category_id(document):
        document["ecosystem_categories"][0]["id"] = "visualization"

    edit_document(config_dir, "taxonomy.yaml", reuse_category_id)

    with pytest.raises(
        ConfigError, match=r"taxonomy\.yaml:ecosystem_categories\[0\]\.id: duplicate ID"
    ):
        load_config(config_dir)


@pytest.mark.parametrize("field", ["extension_types", "arsenal_statuses"])
def test_duplicate_taxonomy_codes_are_rejected(config_dir: Path, field: str) -> None:
    edit_document(config_dir, "taxonomy.yaml", lambda doc: doc[field].append(doc[field][0]))

    with pytest.raises(ConfigError, match=rf"taxonomy\.yaml:{field}\[\d+\]: duplicate"):
        load_config(config_dir)


@pytest.mark.parametrize("category", ["missing_category", "visualization"])
def test_watchlist_category_must_exist_in_repositories_module(
    config_dir: Path, category: str
) -> None:
    def change_category(document):
        document["repositories"][0]["category"] = category

    edit_document(config_dir, "watchlist.yaml", change_category)

    with pytest.raises(
        ConfigError, match=r"watchlist\.yaml:repositories\[0\]\.category: .*ecosystem"
    ):
        load_config(config_dir)


def test_watchlist_repository_module_must_have_category_namespace(config_dir: Path) -> None:
    def change_module(document):
        document["repositories"][0]["module"] = "benchmarks"

    edit_document(config_dir, "watchlist.yaml", change_module)

    with pytest.raises(
        ConfigError, match=r"watchlist\.yaml:repositories\[0\]\.module: .*categories"
    ):
        load_config(config_dir)


def test_default_domain_must_match_taxonomy(config_dir: Path) -> None:
    edit_document(config_dir, "sources.yaml", lambda doc: doc.update(default_domain="ai"))

    with pytest.raises(ConfigError, match=r"sources\.yaml:default_domain: .*taxonomy\.yaml"):
        load_config(config_dir)


@pytest.mark.parametrize(
    ("filename", "section"),
    [
        ("sources.yaml", "sources"),
        ("watchlist.yaml", "sitemaps"),
        ("watchlist.yaml", "repositories"),
    ],
)
def test_explicit_record_domain_must_match_taxonomy(
    config_dir: Path, filename: str, section: str
) -> None:
    edit_document(config_dir, filename, lambda doc: doc[section][0].update(domain="ai"))

    with pytest.raises(ConfigError, match=re.escape(f"{filename}:{section}[0].domain")):
        load_config(config_dir)


@pytest.mark.parametrize(
    ("filename", "section"), [("sources.yaml", "sources"), ("watchlist.yaml", "sitemaps")]
)
def test_excluded_host_cannot_be_reintroduced_as_a_subdomain(
    config_dir: Path, filename: str, section: str
) -> None:
    def move_to_excluded_host(document):
        document[section][0]["url"] = "https://mirror.unreviewed.example.org./feed"

    edit_document(config_dir, filename, move_to_excluded_host)

    with pytest.raises(ConfigError, match=re.escape(f"{filename}:{section}[0].url: excluded host")):
        load_config(config_dir)


def test_loads_checked_in_ai_config() -> None:
    directory = Path(__file__).resolve().parents[1] / "config"
    config = load_config(directory)

    assert config.domain == "ai"
    assert {source.module for source in config.sources.sources} == set(ModuleName)
    assert {source.tier for source in config.sources.sources} == set(SourceTier)
    assert {source.id for source in config.sources.sources}.isdisjoint(
        {"smithery_skills", "smithery_servers"}
    )
    assert {str(source.url) for source in config.sources.sources} >= {
        "https://cognition.com/frontiercode",
        "https://github.com/frontier-harness-eval/eval",
        "https://github.com/frontier-harness-eval/arena",
        "https://www.tbench.ai/",
        "https://artificialanalysis.ai/leaderboards/models",
        "https://artificialanalysis.ai/agents/coding-agents",
        "https://livebench.ai/",
        "https://www.benchmarkalmanac.com/",
        "https://www.skills.sh/trending",
        "https://www.skills.sh/",
        "https://registry.modelcontextprotocol.io/",
        "https://mcptoplist.com/mcp-server-list",
        "https://github.com/trending",
        "https://hn.algolia.com/api/v1/search_by_date",
        "https://news.smol.ai/",
    }
    assert {source.id for source in config.sources.excluded_sources} == {"clawhub"}
    assert {str(sitemap.url) for sitemap in config.watchlist.sitemaps} >= {
        "https://huggingface.co/sitemap-blog.xml",
        "https://cursor.com/sitemap.xml",
        "https://mistral.ai/sitemap.xml",
        "https://blog.modelcontextprotocol.io/sitemap.xml",
        "https://api-docs.deepseek.com/sitemap.xml",
    }
    assert {repo.repo for repo in config.watchlist.repositories} >= {
        "getpaseo/paseo",
        "frontier-harness-eval/eval",
        "vercel-labs/skills",
        "modelcontextprotocol/registry",
        "anthropics/claude-code",
        "openai/codex",
        "anomalyco/opencode",
    }
    assert {repo.repo for repo in config.watchlist.repositories if repo.track_releases} >= {
        "vllm-project/vllm",
        "sgl-project/sglang",
        "ollama/ollama",
        "google-gemini/gemini-cli",
        "cline/cline",
        "pydantic/pydantic-ai",
        "open-webui/open-webui",
        "langgenius/dify",
    }
    assert all(repo.domain == "ai" for repo in config.watchlist.repositories)
    assert config.preferences.daily_limit == 10
