from pathlib import Path

import pytest
import yaml

PREFERENCES = """\
# 情报偏好

## 关注重点

- 追踪已发表的量子计算资源估算。

## 降噪规则

- 排除纯营销新闻。

## 评分权重

- 前沿性 30%
- 实用性 25%
- 信源权威性 20%
- 性价比 10%
- 安全性 15%

## 每日简报

- 每日条目上限 8
"""


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "config"
    directory.mkdir()
    documents = {
        "sources.yaml": {
            "schema_version": 1,
            "default_domain": "quantum_computing",
            "sources": [
                {
                    "id": "operator_evaluations",
                    "name": "Operator Evaluations",
                    "tier": "T1",
                    "module": "benchmarks",
                    "cadence": "weekly",
                    "url": "https://example.org/evaluations",
                    "description": "Resource estimation results",
                }
            ],
            "excluded_sources": [
                {
                    "id": "unreviewed_registry",
                    "name": "Unreviewed Registry",
                    "url": "https://unreviewed.example.org/",
                    "reason": "Unreviewed executable extensions",
                }
            ],
        },
        "watchlist.yaml": {
            "schema_version": 1,
            "sitemaps": [
                {
                    "id": "operator_updates",
                    "name": "Operator Updates",
                    "url": "https://example.org/sitemap.xml",
                    "domain": "quantum_computing",
                    "path_prefixes": ["/updates/"],
                }
            ],
            "repositories": [
                {
                    "id": "runtime_repository",
                    "repo": "sample-org/quantum-runtime",
                    "module": "ecosystem",
                    "category": "simulators",
                    "domain": "quantum_computing",
                    "track_releases": True,
                }
            ],
        },
        "taxonomy.yaml": {
            "schema_version": 1,
            "domain": "quantum_computing",
            "extension_types": ["cli"],
            "extension_categories": [
                {
                    "id": "visualization",
                    "name_zh": "可视化",
                    "name_en": "Visualization",
                    "description": "Circuit visualization",
                    "keywords": ["circuit", "diagram"],
                }
            ],
            "ecosystem_categories": [
                {
                    "id": "simulators",
                    "name_zh": "模拟器",
                    "name_en": "Simulators",
                    "description": "Circuit simulators",
                    "keywords": ["simulation"],
                }
            ],
            "arsenal_statuses": ["to_try", "daily_driver"],
        },
    }
    for name, document in documents.items():
        text = yaml.safe_dump(document, allow_unicode=True)
        (directory / name).write_text(text, encoding="utf-8")
    (directory / "preferences.md").write_text(PREFERENCES, encoding="utf-8")
    return directory
