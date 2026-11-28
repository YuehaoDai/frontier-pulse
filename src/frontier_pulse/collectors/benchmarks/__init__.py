"""Three-layer public benchmark collection."""

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import httpx
from pydantic import ValidationError

from ...config.models import Source
from . import adapters
from .http import Fetch, FetchError, create_client, public_url
from .livebench import livebench
from .models import BenchmarkEntry, BenchmarkLayer, SourceFetchResult
from .parsing import Board, ParseError, entity_key

__all__ = [
    "BenchmarkEntry",
    "BenchmarkLayer",
    "SourceFetchResult",
    "collect_sources",
    "create_client",
]

_ADAPTERS: dict[str, tuple[BenchmarkLayer, Callable[[Fetch, str], Board]]] = {
    "frontier_harness_eval": (BenchmarkLayer.HARNESS, adapters.frontier_harness_eval),
    "frontier_harness_arena": (BenchmarkLayer.HARNESS, adapters.frontier_harness_arena),
    "cognition_frontiercode": (BenchmarkLayer.CODING_AGENT, adapters.cognition_frontiercode),
    "terminal_bench": (BenchmarkLayer.CODING_AGENT, adapters.terminal_bench),
    "artificial_analysis_coding_agents": (
        BenchmarkLayer.CODING_AGENT,
        adapters.artificial_analysis_coding_agents,
    ),
    "artificial_analysis_models": (BenchmarkLayer.MODEL, adapters.artificial_analysis_models),
    "livebench": (BenchmarkLayer.MODEL, livebench),
    "benchmark_almanac": (BenchmarkLayer.MODEL, adapters.benchmark_almanac),
}


def _entries(
    board: Board, source: Source, layer: BenchmarkLayer, observed_at: datetime
) -> list[BenchmarkEntry]:
    if not board.rows:
        raise ParseError("leaderboard contained no valid scored rows")
    ordered = sorted(
        board.rows, key=lambda row: (row.rank or 0, -row.score, entity_key(layer, row))
    )
    entries = []
    last_score, computed_rank = None, 0
    for position, row in enumerate(ordered, start=1):
        if row.score != last_score:
            last_score, computed_rank = row.score, position
        entries.append(
            BenchmarkEntry(
                **row.model_dump(exclude={"rank", "raw_metadata"}),
                rank=row.rank or computed_rank,
                domain=source.domain,
                source_id=source.id,
                source_url=public_url(str(source.url)),
                observed_at=observed_at,
                board_version=board.version,
                layer=layer,
                entity_key=entity_key(layer, row),
                raw_metadata={**row.raw_metadata, "data_url": board.data_url},
            )
        )
    return entries


def _collect_one(
    source: Source, *, observed_at: datetime, client: httpx.Client
) -> SourceFetchResult:
    layer, adapter = _ADAPTERS[source.id]
    url = str(source.url)
    fetch = Fetch(client)
    common = {
        "source_id": source.id,
        "source_url": public_url(url),
        "layer": layer,
        "observed_at": observed_at,
    }
    board_version = None
    try:
        board = adapter(fetch, url)
        board_version = board.version
        return SourceFetchResult(
            **common,
            status="ok",
            board_version=board_version,
            http_status=fetch.status,
            entries=_entries(board, source, layer, observed_at),
        )
    except (FetchError, ParseError) as error:
        detail = str(error)
    except ValidationError as error:
        fields = ", ".join(
            ".".join(map(str, item["loc"])) or item["type"]
            for item in error.errors(include_input=False, include_context=False)[:4]
        )
        detail = f"invalid benchmark data ({fields})"
    except Exception as error:
        detail = f"unexpected {type(error).__name__} during leaderboard collection"
    if fetch.url and fetch.url not in detail:
        detail = f"{detail} at {fetch.url}"
    return SourceFetchResult(
        **common,
        status="failed",
        http_status=fetch.status,
        board_version=board_version,
        error=detail,
    )


def collect_sources(
    sources: Sequence[Source], observed_at: datetime, *, client: httpx.Client | None = None,
    allow_unsupported: bool = False,
) -> list[SourceFetchResult]:
    unsupported = [source.id for source in sources if source.id not in _ADAPTERS]
    if unsupported and not allow_unsupported:
        raise ValueError(f"no benchmark adapters for {', '.join(unsupported)}")
    if not sources:
        return []
    if client is None:
        with create_client() as shared:
            return collect_sources(
                sources, observed_at, client=shared, allow_unsupported=allow_unsupported,
            )

    def collect(source: Source) -> SourceFetchResult:
        if source.id not in _ADAPTERS:
            return SourceFetchResult(
                source_id=source.id, source_url=source.url, layer=BenchmarkLayer.MODEL,
                status="failed", observed_at=observed_at, error="No benchmark adapter",
            )
        return _collect_one(source, observed_at=observed_at, client=client)

    with ThreadPoolExecutor(max_workers=4) as workers:
        return list(workers.map(collect, sources))
