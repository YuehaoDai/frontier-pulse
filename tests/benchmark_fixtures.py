"""Small offline examples matching the observed November 2026 HTTP formats."""

import json


def flight_html(payload, label="", *, leading_records=None):
    stream = "".join(
        f"{record_id}:{json.dumps(value, separators=(',', ':'))}\n"
        for record_id, value in {**(leading_records or {}), "3": payload}.items()
    )
    # Next.js can split a Flight record across multiple script chunks.
    mid = len(stream) // 2
    scripts = "".join(
        f"<script>self.__next_f.push({json.dumps([1, fragment])})</script>"
        for fragment in (stream[:mid], stream[mid:])
    )
    return f"<html><h1>{label}</h1>{scripts}</html>"


EVAL = """\
<h1>FrontierHarness Eval</h1>
<a href="https://frontierharness.org/leaderboard/v1.1/">Explore</a>

### Full results

| Harness | Cost per pass | Pass rate | Cache hit rate | Time per pass | Version |
| --- | --- | --- | --- | --- | --- |
| Pi | $0.876 | 57.7% | 94.5% | 54m 01s | 1.4.0 |
| **Codex CLI** | **$0.937** | 61.1% | 93.9% | 43m 48s | 0.164.0 |
| Broken | — | — | 95% | unknown | 1 |

## Methodology

- **Models:** GLM-5.3 and Kimi-K3 on Baseten.
"""

ARENA = """\
<h1>FrontierHarness Arena</h1>
<img alt="Lite dataset v1.0.0" src="https://img.shields.io/badge/dataset-v1.0.0-222222">
A subset of FrontierHarness Eval v1.1.

## Full results

| Harness | Cost per pass | Pass rate | Cache hit rate | Time per pass | Version |
| --- | ---: | ---: | ---: | ---: | --- |
| Pi | **$0.227** | 82.4% | 89.0% | 22m 24s | 1.4.0 |
| OpenCode v2 | $0.236 | 79.6% | 90.5% | 1h 02m | 2.2.7 |
"""

COGNITION = """\
<script type="application/ld+json">
{"@type":"ItemList","name":"FrontierCode 2.0 Leaderboard"}
</script>
<table>
<tr><th>#</th><th>Model</th><th>Harness</th><th>Score<span>▼</span></th>
<th>Pass rate</th><th>Flag rate</th><th>Cost / rollout</th><th>Output tokens</th></tr>
<tr><td>1</td><td>Fable 5.2<span>xhigh</span></td><td>Claude Code</td>
<td>50.2%</td><td>54.7%</td><td>0.0%</td><td>$17.73</td><td>156.0k</td></tr>
<tr><td>2</td><td>Opus 5.5<span>max</span></td><td>Claude Code</td>
<td>47.3%</td><td>51.8%</td><td>0.0%</td><td>$12.82</td><td>201.9k</td></tr>
</table>
<p>Past results are on the FrontierCode 1.1 leaderboard.</p>
"""

COGNITION_DATA_PATH = "/data/frontier-code-2.0/data.json"
COGNITION_DATA = {
    "models": ["Claude Fable 5.2", "Claude Opus 5.5"],
    "harness": {"Claude Fable 5.2": "Claude Code", "Claude Opus 5.5": "Claude Code"},
    "efforts": {"Claude Fable 5.2": ["low", "xhigh"], "Claude Opus 5.5": ["max"]},
    "subsets": {"main": 132},
    "data": {
        "Claude Fable 5.2": {
            "low": {"main": {"new_score": 0.3526, "correct": 0.3864, "cost": 2.623,
                             "tokens": 23907, "flagged_rate": 0.0}},
            "xhigh": {"main": {"new_score": 0.5018, "correct": 0.547, "cost": 17.734,
                               "tokens": 156009, "flagged_rate": 0.0}},
        },
        "Claude Opus 5.5": {
            "max": {"main": {"new_score": 0.473, "correct": 0.518, "cost": 12.82,
                             "tokens": 201900, "flagged_rate": 0.0}},
        },
    },
}

TERMINAL = flight_html(
    {
        "state": {
            "data": {
                "leaderboard": {
                    "id": "demo",
                    "name": "4-1-0",
                    "title": "Terminal-Bench 4.1",
                    "dataset_version_ids": ["public-dataset"],
                },
                "rows": [
                    {
                        "rank": 1,
                        "id": "public-row",
                        "leaderboard_id": "demo",
                        "n_trials": 10,
                        "metadata": {
                            "agent_display": {"label": "Codex", "url": "https://openai.com/"},
                            "model_display": {"label": "GPT-6.2 Astra"},
                            "reasoning_effort": "max",
                            "date": "2026-09-22",
                        },
                        "metrics": {
                            "accuracy": 71.21,
                            "total_cost_usd": 60,
                            "output_tokens": 1000,
                            "total_tokens": 11000,
                            "cached_input_tokens": 9000,
                            "uncached_input_tokens": 10000,
                            "avg_trial_duration_sec": 4000,
                        },
                        "status": "display",
                    },
                    *[
                        {
                            "rank": rank,
                            "leaderboard_id": "demo",
                            "metadata": {
                                "agent_display": {"label": "Claude Code"},
                                "model_display": {"label": model},
                                "reasoning_effort": "max",
                            },
                            "metrics": {"accuracy": score},
                            "status": "display",
                        }
                        for rank, model, score in [(2, "Opus 5.5", 65.82), (3, "Fable 5.2", 65.76)]
                    ],
                    {"rank": 4, "status": "hidden", "metrics": {"accuracy": 99}},
                ],
            }
        },
    },
    "TERMINAL-BENCH 4.1",
)

AA_FEATURED = {
    "id": "agent-one",
    "agentName": "Antigravity CLI",
    "agentSlug": "antigravity-cli",
    "display": {"agent": "Antigravity CLI", "model": "Gemini 4 Neon (Xhigh)"},
    "model": {
        "release": {"shortName": "Gemini 4 Neon"},
        "suffix": "Xhigh",
        "effort": {"slug": "xhigh"},
        "shortSuffix": "xhigh",
    },
    "indexScore": 0.586395593,
    "indexComponentCount": 3,
    "mean": {
        "costUsd": 6.86,
        "agentWallTimeSec": 1829,
        "outputTokens": 125640.25,
        "cacheHitRate": 0.9524,
    },
}

AA_CODING = flight_html(
    {
        "benchmarkRows": [
            {
                "id": "agent-two",
                "agentName": "Devin CLI",
                "agentSlug": "devin-cli",
                "display": {"agent": "Devin CLI", "model": "GPT-6 Luna (Max)"},
                "model": None,
                "indexScore": 0.53,
                "indexComponentCount": 3,
                "mean": {},
            },
            *[
                {
                    "agentName": "Claude Code",
                    "agentSlug": "claude-code",
                    "model": {
                        "release": {"shortName": model},
                        "suffix": "Max, Default Fallback",
                    },
                    "indexScore": score,
                    "indexComponentCount": 3,
                    "mean": {},
                }
                for model, score in [("Claude Fable 5.2", 0.49), ("Claude Opus 5.5", 0.47)]
            ],
            "$2:props:children:props:rows:0",
        ],
    },
    "Artificial Analysis Coding Agent Index v2.1 · Higher is better",
    leading_records={
        "1": {"rows": [{"indexScore": 0.99, "agentName": "Unrelated", "display": {"model": "X"}}]},
        "2": ["$", "section", None, {"children": ["$", "$L55", None, {"rows": [AA_FEATURED]}]}],
    },
)

AA_MODELS = flight_html(
    {
        "initialModels": [
            {
                "id": "no-index",
                "name": "An Unscored Model",
                "release": {"name": "An Unscored Model"},
                "intelligenceIndex": None,
            },
            {
                "id": "second",
                "name": "GPT-6.2 Astra (Max)",
                "release": {"name": "GPT-6.2 Astra", "slug": "gpt-6-2-astra"},
                "suffix": "Max",
                "intelligenceIndex": 62.1893,
            },
            {
                "id": "first",
                "name": "Claude Fable 5.2 (Max, Default Fallback)",
                "release": {"name": "Claude Fable 5.2", "slug": "claude-fable-5-2"},
                "suffix": "Max, Default Fallback",
                "intelligenceIndex": 64.7656159,
                "intelligenceIndexCostPerTask": 26.54,
                "intelligenceIndexTimePerTask": 2422.67,
            },
        ],
        "generalEvaluations": [
            {
                "name": "Artificial Analysis Intelligence Index v5.0.2",
                "href": "/evaluations/artificial-analysis-intelligence-index",
            }
        ],
    }
)

LIVE_FILES = {
    "/static/js/main.099aad9b.js": """\
const t=["20261025","20261106"], n=["2025-12-23","2026-06-25"];
const d={"claude-fable-5.2":{displayName:"Claude Fable 5.2 (xhigh)",effort:"xhigh"},
"gpt-6.2-astra":{displayName:"GPT-6.2 Astra",effort:"max"}};
const a="./data/"+id;fetch(a+"/table.csv");
""",
    "/data/20261106/table.csv": (
        "model,long_agentic,coding,research\n"
        "claude-fable-5.2,82.9,79.2,97.45\n"
        "gpt-6.2-astra,80.0,0.0,\n"
        "unscored-model,,-,\n"
    ),
    "/data/20261106/categories.json": json.dumps(
        {
            "Long Agentic": ["long_agentic"],
            "Coding": ["coding"],
            "Research": ["research"],
            "_overall_weights": {"Long Agentic": 2, "Coding": 1.5},
        }
    ),
    "/data/20261106/cost.csv": (
        "model,long_agentic,coding,nq_long_agentic,nq_coding,avg_output_tokens\n"
        "claude-fable-5.2,10,20,5,10,89147\n"
    ),
}

ALMANAC = """\
<p>We rank models by <a href="https://epoch.ai/eci">Epoch AI's Capabilities Index</a>.</p>
<table class="t mt" data-rows data-sort>
<thead><tr><th>Model</th><th>Lab</th><th>Released</th><th>Weights</th><th>ECI</th>
<th>AA Index</th><th>Self-reported</th><th>Benchmarks</th></tr></thead>
<tbody>
<tr><td><a href="/models/claude-fable-5-2/">Claude Fable 5.2</a></td>
<td>Anthropic</td><td>Nov 2026</td><td>Closed</td><td>173.2</td><td>64.8</td>
<td>174.9</td><td>279</td></tr>
<tr><td><a href="/models/gemini-4-neon/">Gemini 4 Neon</a></td>
<td>Google DeepMind</td><td>Nov 2026</td><td>Closed</td><td>171.8</td><td>61.5</td>
<td>174.3</td><td>207</td></tr>
<tr><td>No ECI</td><td>No Lab</td><td></td><td>Open</td><td>—</td><td>41</td>
<td>160</td><td>100</td></tr>
</tbody></table>
"""

BOARDS = {
    "frontier_harness_eval": ("/frontier-harness-eval/eval/HEAD/README.md", EVAL),
    "frontier_harness_arena": ("/frontier-harness-eval/arena/HEAD/README.md", ARENA),
    "cognition_frontiercode": ("/frontiercode", COGNITION),
    "terminal_bench": ("/", TERMINAL),
    "artificial_analysis_coding_agents": ("/agents/coding-agents", AA_CODING),
    "artificial_analysis_models": ("/leaderboards/models", AA_MODELS),
    "livebench": (
        "/",
        '<title>LiveBench 2.0</title><script defer src="./static/js/main.099aad9b.js"></script>',
    ),
    "benchmark_almanac": ("/models/", ALMANAC),
}
