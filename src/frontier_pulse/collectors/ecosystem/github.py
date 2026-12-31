"""Watch releases or the default branch, and verify discovery repository metadata."""

import re
from base64 import b64decode
from urllib.parse import quote

import httpx

from ...config.models import ModuleName, Repository
from ...public_data import clean_text, public_url, upstream_time, utc_time
from ...publication.schema import Evidence
from ..extensions.common import count
from .discovery import repo_topics, repository_slug, software_repository
from .http import CollectionError, fetch
from .models import Signal
from .notes import note_lines, release_highlights

_API = "https://api.github.com/repos/"
_RAW = "https://raw.githubusercontent.com/"
_VERIFY_TIMEOUT = 6.0
_README_BYTES = 24 * 1024
_RELEASE_PAGE_SIZE = 15
_PRERELEASE = re.compile(
    r"(?:^|[.+_-])(?:alpha|beta|rc|preview|nightly|canary|dev|pre)(?:[.+_\d-]|$)", re.I,
)


def prerelease(version: str) -> bool:
    return bool(_PRERELEASE.search(version))


def _github_page(value: object, slug: str, path_type: str) -> str | None:
    url = public_url(value)
    if url and url.casefold().startswith(f"https://github.com/{slug.casefold()}/{path_type}/"):
        return url
    return None


def _release_signal(
    repo: Repository, record: dict, at, root: str, category: str | None
) -> Signal | None:
    version = clean_text(record.get("tag_name"), 160)
    if record.get("draft") is True or record.get("prerelease") is True or prerelease(version):
        return None
    highlights = release_highlights(record.get("body"))
    if not highlights:
        return None
    external_id = str(record["id"]) if type(record.get("id")) is int else version
    url = _github_page(record.get("html_url"), repo.repo, "releases/tag")
    if not version or not url:
        raise CollectionError("parse_error")
    published = upstream_time(record.get("published_at"))
    title = clean_text(record.get("name"), 240) or f"{repo.repo} {version}"
    return Signal(
        url=url,
        tool_url=root,
        repository=repo.repo.casefold(),
        name=repo.repo,
        title=title,
        summary=highlights[0],
        highlights=highlights,
        category_id=category,
        version=version,
        event_kind="release",
        evidence=Evidence(
            source_id=repo.id,
            source_url=url,
            observed_at=utc_time(at),
            published_at=published,
            external_id=external_id,
            kind="primary",
        ),
    )


def collect_repository(repo: Repository, at, client) -> tuple[Signal, ...]:
    path = "releases" if repo.track_releases else "commits"
    data = fetch(
        client,
        f"{_API}{repo.repo}/{path}",
        params={
            "per_page": _RELEASE_PAGE_SIZE if repo.track_releases else 1,
        },
    ).json()
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise CollectionError("parse_error")
    root = f"https://github.com/{repo.repo.casefold()}"
    category = repo.category if repo.module == ModuleName.ECOSYSTEM else None
    if repo.track_releases:
        rows = []
        saw_stable = False
        for record in data:
            version = clean_text(record.get("tag_name"), 160)
            if not (
                record.get("draft") is True
                or record.get("prerelease") is True
                or prerelease(version)
            ):
                saw_stable = True
            if signal := _release_signal(repo, record, at, root, category):
                rows.append(signal)
        if not rows and not saw_stable and len(data) >= _RELEASE_PAGE_SIZE:
            try:
                latest = fetch(client, f"{_API}{repo.repo}/releases/latest").json()
            except CollectionError as error:
                if error.code != "upstream_unavailable":
                    raise
                latest = None
            if latest is not None:
                if not isinstance(latest, dict):
                    raise CollectionError("parse_error")
                if signal := _release_signal(repo, latest, at, root, category):
                    rows.append(signal)
        return tuple(rows)
    rows = []
    for record in data:
        commit = record.get("commit")
        if not isinstance(commit, dict):
            raise CollectionError("parse_error")
        version = clean_text(record.get("sha"), 64)
        if not re.fullmatch(r"[a-f0-9]{40,64}", version):
            raise CollectionError("parse_error")
        external_id = version
        url = _github_page(record.get("html_url"), repo.repo, "commit")
        committer = commit.get("committer")
        published = (
            upstream_time(committer.get("date")) if isinstance(committer, dict) else None
        )
        message = commit.get("message")
        heading, _, body = message.partition("\n") if isinstance(message, str) else ("", "", "")
        title = clean_text(heading, 240)
        highlights = release_highlights(body)
        summary = highlights[0] if highlights else title
        if not version or not url:
            raise CollectionError("parse_error")
        rows.append(
            Signal(
                url=url,
                tool_url=root,
                repository=repo.repo.casefold(),
                name=repo.repo,
                title=title,
                summary=summary,
                highlights=highlights,
                category_id=category,
                version=version,
                event_kind="capability",
                evidence=Evidence(
                    source_id=repo.id,
                    source_url=url,
                    observed_at=utc_time(at),
                    published_at=published,
                    external_id=external_id,
                    kind="primary",
                ),
            )
        )
    return tuple(rows)


def _readme(client, slug: str, branch: object) -> str:
    raw = b""
    if isinstance(branch, str) and 0 < len(branch) <= 240:
        try:
            raw = fetch(
                client, f"{_RAW}{slug}/{quote(branch, safe='')}/README.md",
                timeout=_VERIFY_TIMEOUT, limit=_README_BYTES, truncate=True,
            ).body
        except (httpx.HTTPError, CollectionError):
            pass
    if not raw:
        data = fetch(
            client, f"{_API}{slug}/readme", timeout=_VERIFY_TIMEOUT, limit=512 * 1024,
        ).json()
        content = data.get("content") if isinstance(data, dict) else None
        if isinstance(content, str) and data.get("encoding") == "base64":
            raw = b64decode(content)[:_README_BYTES]
    return "\n".join(note_lines(raw.decode("utf-8-sig", errors="replace")))[:3000].strip()


def verify_repository(signal: Signal, at, client, *, require_ai: bool = True) -> Signal | None:
    slug = signal.repository
    if not slug:
        return None
    data = fetch(client, f"{_API}{slug}", timeout=_VERIFY_TIMEOUT, limit=512 * 1024).json()
    if not isinstance(data, dict):
        raise CollectionError("parse_error")
    url = public_url(data.get("html_url"))
    stars = count(data.get("stargazers_count"))
    if data.get("private") is not False or not url or repository_slug(url) != slug or stars is None:
        raise CollectionError("parse_error")
    if data.get("archived") is True or not count(data.get("size")):
        return None
    description = clean_text(data.get("description"))
    language = clean_text(data.get("language"), 55) or None
    topics = repo_topics(data.get("topics"))
    readme = _readme(client, slug, data.get("default_branch"))
    if len(readme) < 80 or (
        (not language or language.casefold() in {"markdown", "text", "restructuredtext"})
        and not re.search(r"\bskills add\b", readme, re.I)
    ):
        return None
    if require_ai and not (
        software_repository(slug, description, topics)
        or not description and software_repository(slug, readme[:500], topics)
    ):
        return None
    license_info = data.get("license")
    license_id = (
        clean_text(license_info.get("spdx_id"), 65) if isinstance(license_info, dict) else ""
    )
    return signal.model_copy(
        update={
            "url": url,
            "tool_url": f"https://github.com/{slug}",
            "name": clean_text(data.get("full_name")) or slug,
            "title": f"{slug} 的 GitHub 热点异动",
            "summary": description or signal.summary,
            "counter": stars,
            "stars": stars,
            "forks": count(data.get("forks_count")),
            "language": language,
            "license": license_id if license_id and license_id != "NOASSERTION" else None,
            "topics": topics,
            "created_at": upstream_time(data.get("created_at")),
            "pushed_at": upstream_time(data.get("pushed_at")),
            "fork": data["fork"] if isinstance(data.get("fork"), bool) else None,
            "readme": readme,
            "event_kind": "capability",
            "rescan": False,
            "evidence": Evidence(
                source_id=signal.evidence.source_id,
                source_url=url,
                observed_at=utc_time(at),
                published_at=None,
                external_id=slug,
                kind="primary",
            ),
        }
    )
