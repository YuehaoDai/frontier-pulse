"""Adapters for the Official MCP Registry and Smithery public JSON catalogs."""

import re
from urllib.parse import quote, urljoin

from .common import (
    IDENTIFIER_PART,
    Catalog,
    CatalogError,
    assess_security,
    catalog_rows,
    count,
    github_repo,
    json_catalog,
    object_or_empty,
    plain_text,
    qualified_name,
    skill_install,
)
from .models import ExtensionItem, ExtensionMetrics

# The registries constrain request size. Bound a run and report remaining coverage.
OFFICIAL_PAGE_LIMIT = 20
SMITHERY_PAGE_LIMIT = 5
PAGE_SIZE = 100

_SMITHERY_SKILL_FIELDS = (
    "namespace",
    "slug",
    "displayName",
    "description",
    "gitUrl",
    "categories",
    "totalActivations",
    "externalStars",
    "verified",
)
_SMITHERY_SERVER_FIELDS = (
    "qualifiedName",
    "displayName",
    "description",
    "homepage",
    "verified",
    "inactive",
    "useCount",
)

_PACKAGE = r"[a-z0-9][a-z0-9._-]{0,99}"
_NPM_NAME = re.compile(rf"(?:@{_PACKAGE}/)?{_PACKAGE}", re.ASCII)
_PYPI_NAME = re.compile(_PACKAGE, re.ASCII)
_NPM_VERSION = re.compile(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", re.ASCII)
_PYPI_VERSION = re.compile(r"\d+(?:\.\d+)*(?:(?:a|b|rc|\.post|\.dev)\d+)*", re.ASCII)


def _install_from_packages(value: object) -> str | None:
    if not isinstance(value, list):
        return None
    for package in value:
        row = object_or_empty(package)
        identifier = row.get("identifier")
        version = row.get("version")
        base = row.get("registryBaseUrl")
        if not isinstance(identifier, str) or not isinstance(version, str) or len(version) > 60:
            continue
        match row.get("registryType"):
            case "npm" if (
                base in (None, "https://registry.npmjs.org", "https://registry.npmjs.org/")
                and _NPM_NAME.fullmatch(identifier)
                and _NPM_VERSION.fullmatch(version)
            ):
                return f"npx {identifier}@{version}"
            case "pypi" if (
                base in (None, "https://pypi.org", "https://pypi.org/", "https://pypi.org/simple")
                and _PYPI_NAME.fullmatch(identifier)
                and _PYPI_VERSION.fullmatch(version)
            ):
                return f"uvx {identifier}=={version}"
    return None


def _registry_item(catalog: Catalog, raw: object) -> ExtensionItem | None:
    wrapper = object_or_empty(raw)
    row = object_or_empty(wrapper.get("server"))
    name = qualified_name(row.get("name"))
    if not name or "/" not in name:
        return None
    publisher, short_name = name.split("/", 1)
    repo = github_repo(object_or_empty(row.get("repository")).get("url"))
    repo_url = repo.url if repo else None
    official = object_or_empty(
        object_or_empty(wrapper.get("_meta")).get("io.modelcontextprotocol.registry/official")
    )
    status = official.get("status")
    version = row.get("version")
    version = version if isinstance(version, str) and IDENTIFIER_PART.fullmatch(version) else None
    url = f"{catalog.endpoint.rstrip('/')}/{quote(name, safe='')}/versions/latest"
    return catalog.item(
        extension_type="mcp",
        canonical_id=f"mcp:{name.lower()}",
        name=plain_text(row.get("title"), 180) or short_name,
        publisher=publisher,
        description=plain_text(row.get("description")),
        repo_url=repo_url,
        source_url=url,
        version=version,
        install_command=_install_from_packages(row.get("packages")),
        security=assess_security(
            repo_url,
            verification="官方 MCP Registry 发布命名空间" if status == "active" else None,
            warnings=("官方 MCP Registry 已标记弃用",) if status == "deprecated" else (),
            withdrawn=status == "deleted",
        ),
    )


def official_registry(catalog: Catalog) -> list[ExtensionItem]:
    items = []
    cursors = set()
    params = {"limit": PAGE_SIZE, "version": "latest"}
    for _ in range(OFFICIAL_PAGE_LIMIT):
        data = json_catalog(catalog.get(params=params))
        rows = catalog_rows(data, "servers")
        page = [item for raw in rows if (item := _registry_item(catalog, raw)) is not None]
        if rows and not page:
            raise CatalogError("MCP Registry page has no recognizable server metadata")
        items.extend(page)
        metadata = data.get("metadata")
        if not isinstance(metadata, dict):
            raise CatalogError("MCP Registry pagination metadata is missing")
        cursor = metadata.get("nextCursor")
        if cursor in (None, ""):
            return items
        if not isinstance(cursor, str) or len(cursor) > 4096 or cursor in cursors:
            raise CatalogError("MCP Registry pagination cursor is invalid or repeated")
        cursors.add(cursor)
        params["cursor"] = cursor
    catalog.has_more = True
    return items


def _smithery_skill(catalog: Catalog, raw: object) -> ExtensionItem | None:
    # Construct a new metadata-only record. This drops prompt, servers and all other fields.
    source = object_or_empty(raw)
    row = {field: source.get(field) for field in _SMITHERY_SKILL_FIELDS}
    namespace, slug = row["namespace"], row["slug"]
    if not all(isinstance(x, str) and IDENTIFIER_PART.fullmatch(x) for x in (namespace, slug)):
        return None
    repo = github_repo(row["gitUrl"])
    repo_url = repo.url if repo else None
    skill_slug = (repo.skill_folder or slug) if repo else slug
    identity = f"github.com/{repo.slug}/{skill_slug}" if repo else f"smithery.ai/{namespace}/{slug}"
    topics = row["categories"]
    return catalog.item(
        extension_type="skill",
        canonical_id=f"skill:{identity.lower()}",
        name=plain_text(row["displayName"], 180) or slug,
        publisher=namespace,
        description=plain_text(row["description"]),
        source_url=urljoin(catalog.endpoint, f"/skills/{namespace}/{slug}"),
        repo_url=repo_url,
        install_command=skill_install(repo, skill_slug) if repo else None,
        topics=tuple(text for topic in topics[:16] if (text := plain_text(topic, 80)))
        if isinstance(topics, list)
        else (),
        metrics=ExtensionMetrics(
            activations=count(row["totalActivations"]),
            stars=count(row["externalStars"]),
        ),
        security=assess_security(
            repo_url,
            verification="Smithery verified" if row["verified"] is True else None,
        ),
    )


def _smithery_server(catalog: Catalog, raw: object) -> ExtensionItem | None:
    source = object_or_empty(raw)
    row = {field: source.get(field) for field in _SMITHERY_SERVER_FIELDS}
    qualified = qualified_name(row["qualifiedName"])
    if not qualified:
        return None
    publisher, _, _ = qualified.partition("/")
    repo = github_repo(row["homepage"])
    repo_url = repo.url if repo else None
    return catalog.item(
        extension_type="mcp",
        canonical_id=f"mcp:smithery.ai/{qualified.lower()}",
        name=plain_text(row["displayName"], 180) or qualified,
        publisher=publisher,
        description=plain_text(row["description"]),
        source_url=urljoin(catalog.endpoint, f"/servers/{qualified}"),
        repo_url=repo_url,
        metrics=ExtensionMetrics(activations=count(row["useCount"])),
        security=assess_security(
            repo_url,
            verification="Smithery verified" if row["verified"] is True else None,
            warnings=("Smithery 已标记不活跃",) if row["inactive"] is True else (),
        ),
    )


def smithery_catalog(catalog: Catalog) -> list[ExtensionItem]:
    key, parse_item = (
        ("skills", _smithery_skill)
        if catalog.source.id == "smithery_skills"
        else ("servers", _smithery_server)
    )
    items = []
    for page_number in range(1, SMITHERY_PAGE_LIMIT + 1):
        data = json_catalog(catalog.get(params={"page": page_number, "pageSize": PAGE_SIZE}))
        rows = catalog_rows(data, key)
        page = [item for raw in rows if (item := parse_item(catalog, raw)) is not None]
        if rows and not page:
            raise CatalogError("Smithery page has no recognizable metadata")
        items.extend(page)
        pagination = object_or_empty(data.get("pagination"))
        total_pages = count(pagination.get("totalPages"))
        catalog.upstream_total = count(pagination.get("totalCount"))
        if count(pagination.get("currentPage")) != page_number or total_pages is None:
            raise CatalogError("Smithery pagination metadata is missing or inconsistent")
        if page_number >= total_pages:
            break
    catalog.has_more = total_pages > SMITHERY_PAGE_LIMIT or (
        catalog.upstream_total is not None and catalog.upstream_total > len(items)
    )
    return items
