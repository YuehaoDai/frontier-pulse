"""Watch releases or the default branch, and verify discovery repository metadata."""

import re

from ...config.models import ModuleName, Repository
from ...public_data import clean_text, public_url, upstream_time, utc_time
from ...publication.schema import Evidence
from ..extensions.common import count
from .discovery import repository_slug
from .http import CollectionError, fetch
from .models import Signal

_API = "https://api.github.com/repos/"


def _github_page(value: object, slug: str, path_type: str) -> str | None:
    url = public_url(value)
    if url and url.casefold().startswith(f"https://github.com/{slug.casefold()}/{path_type}/"):
        return url
    return None


def collect_repository(repo: Repository, at, client) -> tuple[Signal, ...]:
    path = "releases" if repo.track_releases else "commits"
    data = fetch(
        client,
        f"{_API}{repo.repo}/{path}",
        params={
            "per_page": 5 if repo.track_releases else 1,
        },
    ).json()
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise CollectionError("parse_error")
    root = f"https://github.com/{repo.repo.casefold()}"
    category = repo.category if repo.module == ModuleName.ECOSYSTEM else None
    rows = []
    for record in data:
        if repo.track_releases:
            if record.get("draft") is True:
                continue
            version = clean_text(record.get("tag_name"), 160)
            external_id = str(record["id"]) if type(record.get("id")) is int else version
            url = _github_page(record.get("html_url"), repo.repo, "releases/tag")
            published = upstream_time(record.get("published_at"))
            title = clean_text(record.get("name"), 240) or f"{repo.repo} {version}"
            action = "预发布版本" if record.get("prerelease") is True else "发布版本"
            summary = f"{repo.repo} {action} {version}。"
        else:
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
            title = clean_text(message.split("\n", 1)[0]) if isinstance(message, str) else ""
            title = title or f"{repo.repo} 默认分支更新"
            summary = f"{repo.repo} 默认分支的最新提交为 {version[:12]}。"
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
                category_id=category,
                version=version,
                event_kind="release" if repo.track_releases else "capability",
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


def verify_repository(signal: Signal, at, client) -> Signal | None:
    slug = signal.repository
    data = fetch(client, f"{_API}{slug}").json()
    if not isinstance(data, dict):
        raise CollectionError("parse_error")
    url = public_url(data.get("html_url"))
    stars = count(data.get("stargazers_count"))
    if data.get("private") is not False or not url or repository_slug(url) != slug or stars is None:
        raise CollectionError("parse_error")
    return signal.model_copy(
        update={
            "url": url,
            "name": clean_text(data.get("full_name")) or slug,
            "title": f"{slug} 的公开仓库星标增长",
            "summary": clean_text(data.get("description")),
            "counter": stars,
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
