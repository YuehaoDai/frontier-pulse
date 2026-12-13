"""CLI wiring for reproducible decision evaluation."""

import argparse
import math
import tempfile
from collections import Counter
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path

from .config import load_config
from .decision import DecisionPricing, configured_jev
from .pipeline.decision_corpus import KINDS, fixture_corpus, select_samples, sqlite_corpus
from .pipeline.decision_eval import evaluate_backend, evaluate_rules, render_evaluation
from .pipeline.decision_eval_backends import BaselineBackend, MockBackend, ReplayBackend
from .pipeline.llm import configured_llm
from .public_data import json_bytes
from .publication.validate import PublishError, require

_ROOT = Path(".frontier-pulse")


def _price(argument: str) -> float:
    price = float(argument)
    if not math.isfinite(price) or not 0 <= price <= 1_000_000:
        raise argparse.ArgumentTypeError("enter a non-negative USD rate per million tokens")
    return price


def _evaluate(args: argparse.Namespace) -> None:
    config = load_config(args.config_dir)
    database = args.db or _ROOT / "radar.db"
    source = args.fixture or database
    json_out = args.json_out or args.out.with_suffix(".json")
    paths = [
        path.resolve() for path in (source, args.jev_replay, args.llm_replay) if path is not None
    ]
    require(
        args.out.resolve() != json_out.resolve()
        and args.out.resolve() not in paths
        and json_out.resolve() not in paths,
        "evaluation inputs, Markdown and JSON require distinct output paths",
    )

    corpus_loader = fixture_corpus if args.fixture else sqlite_corpus
    pool, corpus = corpus_loader(source, config)
    samples = select_samples(pool, args.count, args.seed)
    counts = Counter(row.kind for row in samples)
    report = {
        "schema_version": 1,
        "domain": config.domain,
        "seed": args.seed,
        "requested_count": args.count,
        "pool_count": len(pool),
        "sample_count": len(samples),
        "sample_counts": {kind: counts[kind] for kind in KINDS},
        "sample_ids": [row.id for row in samples],
        "corpus": corpus,
        "methods": {"rules": evaluate_rules(samples, config)},
    }
    with (
        configured_jev() if args.live_jev else nullcontext() as jev,
        configured_llm(args.live_llm) as llm,
        tempfile.TemporaryDirectory(prefix="frontier-pulse-eval-") as directory,
    ):
        require(not args.live_jev or jev is not None, "live Jev requires a configured API key")
        baseline = None
        if args.live_llm:
            require(llm is not None, "live LLM baseline requires a configured endpoint and model")
            model = args.llm_baseline_model or llm.filter_model
            require(bool(model), "set LLM_FILTER_MODEL or --llm-baseline-model for the baseline")
            baseline = BaselineBackend(
                replace(llm, model=model, filter_model=model, fallback_models=()),
                model,
            )
        providers = (
            ("jev", jev, args.jev_replay, MockBackend("mock-jev"), DecisionPricing.from_env()),
            (
                "llm",
                baseline,
                args.llm_replay,
                MockBackend("mock-cheap-llm", output_tokens=80),
                DecisionPricing(args.llm_input_usd_per_million, args.llm_output_usd_per_million),
            ),
        )
        for method, live, replay_path, mock, pricing in providers:
            if replay_path:
                try:
                    backend = ReplayBackend.load(replay_path, method)
                except (KeyError, TypeError):
                    raise PublishError("invalid evaluation replay data") from None
                execution, origin = "replay", backend.origin
            elif live:
                backend, execution, origin = live, "live", "live"
            else:
                backend, execution, origin = mock, "mock", "mock"
            report["methods"][method] = evaluate_backend(
                samples,
                config,
                backend,
                Path(directory) / f"{method}.sqlite3",
                execution=execution,
                origin=origin,
                pricing=pricing,
            )

    for path, content in (
        (args.out, render_evaluation(report).encode()),
        (json_out, json_bytes(report)),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    methods = report["methods"]
    print(
        f"Evaluated {len(samples)} samples (Jev {methods['jev']['execution']}, "
        f"LLM {methods['llm']['execution']})"
    )
    print(f"Wrote {args.out} and {json_out}")


def register_decision_command(commands: argparse._SubParsersAction) -> None:
    command = commands.add_parser("eval-decision", help="compare rules, Jev and a cheap LLM")
    inputs = command.add_mutually_exclusive_group()
    inputs.add_argument("--db", type=Path, help="M2/M3 SQLite (default .frontier-pulse/radar.db)")
    inputs.add_argument("--fixture", type=Path, help="offline JSON sample corpus")
    command.add_argument("--config-dir", type=Path, default=Path("config"))
    command.add_argument("--count", "--samples", type=int, default=100)
    command.add_argument("--seed", type=int, default=42)
    command.add_argument("--out", type=Path, default=_ROOT / "decision-eval.md")
    command.add_argument("--json-out", type=Path, help="defaults to the Markdown path with .json")
    jev = command.add_mutually_exclusive_group()
    jev.add_argument("--live-jev", action="store_true", help="enable billed Jev API requests")
    jev.add_argument("--jev-replay", type=Path, help="replay captured Jev decisions")
    llm = command.add_mutually_exclusive_group()
    llm.add_argument("--live-llm", action="store_true", help="enable billed LLM baseline requests")
    llm.add_argument("--llm-replay", type=Path, help="replay captured baseline decisions")
    command.add_argument("--llm-baseline-model", help="defaults to LLM_FILTER_MODEL")
    command.add_argument("--llm-input-usd-per-million", type=_price, default=0.15)
    command.add_argument("--llm-output-usd-per-million", type=_price, default=0.6)
    command.set_defaults(m3_handler=_evaluate)
