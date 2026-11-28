import re
from pathlib import Path

import pytest

from frontier_pulse.config import ConfigError, load_config


@pytest.mark.parametrize("heading", ["关注重点", "降噪规则", "评分权重", "每日简报"])
def test_requires_each_preferences_section(config_dir: Path, heading: str) -> None:
    path = config_dir / "preferences.md"
    document = path.read_text(encoding="utf-8").replace(f"## {heading}", "## 备注")
    path.write_text(document, encoding="utf-8")

    with pytest.raises(ConfigError, match=f"preferences.md: missing section .*{heading}"):
        load_config(config_dir)


@pytest.mark.parametrize("heading", ["关注重点", "降噪规则", "评分权重", "每日简报"])
def test_comments_do_not_make_section_nonempty(config_dir: Path, heading: str) -> None:
    path = config_dir / "preferences.md"
    text = re.sub(
        rf"^(## {heading}\n).*?(?=^## |\Z)",
        r"\1\n<!-- Draft content\nstill missing -->\n\n",
        path.read_text(encoding="utf-8"),
        flags=re.MULTILINE | re.DOTALL,
    )
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ConfigError, match=f"preferences.md:{heading}: empty section"):
        load_config(config_dir)


def test_rejects_duplicate_preferences_section(config_dir: Path) -> None:
    path = config_dir / "preferences.md"
    with path.open("a", encoding="utf-8") as stream:
        stream.write("\n## 关注重点\n\n- 新条目。\n")

    with pytest.raises(ConfigError, match="preferences.md:关注重点: duplicate section"):
        load_config(config_dir)


def test_ignores_headings_in_markdown_example(config_dir: Path) -> None:
    path = config_dir / "preferences.md"
    with path.open("a", encoding="utf-8") as stream:
        stream.write("\n## 备注\n\n```markdown\n## 关注重点\n```\n")

    config = load_config(config_dir)

    assert "量子计算" in config.preferences.focus


@pytest.mark.parametrize(
    ("replacement", "error"),
    [
        ("- 安全性 16%", "weights: weights must total 100%"),
        ("- 安全性 101%", "weights.safety"),
        ("- 安全性 15", "评分权重: expected"),
        ("- 其他 15%", "评分权重: expected"),
        ("- 安全性 15%\n- 安全性 15%", "评分权重: duplicate weight"),
        ("", "weights.safety"),
    ],
)
def test_validates_scoring_weights(config_dir: Path, replacement: str, error: str) -> None:
    path = config_dir / "preferences.md"
    text = path.read_text(encoding="utf-8").replace("- 安全性 15%", replacement)
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ConfigError, match=re.escape(f"preferences.md:{error}")):
        load_config(config_dir)


@pytest.mark.parametrize("limit", [0, 11])
def test_enforces_daily_digest_bounds(config_dir: Path, limit: int) -> None:
    path = config_dir / "preferences.md"
    text = path.read_text(encoding="utf-8").replace("每日条目上限 8", f"每日条目上限 {limit}")
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ConfigError, match=r"preferences\.md:daily_limit:"):
        load_config(config_dir)


def test_reports_malformed_daily_digest_rule(config_dir: Path) -> None:
    path = config_dir / "preferences.md"
    text = path.read_text(encoding="utf-8").replace("每日条目上限 8", "每日条目上限 任意")
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ConfigError, match="preferences.md:每日简报: expected"):
        load_config(config_dir)
