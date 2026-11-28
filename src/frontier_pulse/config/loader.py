"""Read a configuration bundle without contacting any configured source."""

import re
from pathlib import Path

import yaml
from pydantic import BaseModel, ValidationError

from .models import FrontierConfig, Preferences, SourcesConfig, TaxonomyConfig, WatchlistConfig

_WEIGHT_FIELDS = {
    "前沿性": "frontier",
    "实用性": "usefulness",
    "信源权威性": "authority",
    "性价比": "value",
    "安全性": "safety",
}
_PREFERENCE_SECTIONS = ("关注重点", "降噪规则", "评分权重", "每日简报")
_HEADING = re.compile(r"^ {0,3}##[ \t]+(.*)$")
_CODE_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_WEIGHT_LINE = re.compile(r"-[ \t]+(\S+)[ \t]+([0-9]{1,3})%")
_LIMIT_LINE = re.compile(r"-[ \t]+每日条目上限[ \t]+([0-9]{1,3})")


class ConfigError(ValueError):
    """A configuration file is missing, invalid, or inconsistent."""


class _DuplicateKey(yaml.MarkedYAMLError):
    pass


class _UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        seen = set()
        if isinstance(node, yaml.MappingNode):
            for key_node, _ in node.value:
                key = self.construct_object(key_node, deep=deep)
                if not isinstance(key, str):
                    raise yaml.MarkedYAMLError(problem_mark=key_node.start_mark)
                if key in seen:
                    raise _DuplicateKey(problem_mark=key_node.start_mark)
                seen.add(key)
        return super().construct_mapping(node, deep=deep)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise ConfigError(f"{path.name}: file not found") from None
    except UnicodeError:
        raise ConfigError(f"{path.name}: expected UTF-8 text") from None
    except OSError:
        raise ConfigError(f"{path.name}: could not read file") from None


def _validate[Model: BaseModel](model: type[Model], data: object, filename: str = "") -> Model:
    try:
        return model.model_validate(data)
    except ValidationError as error:
        messages = []
        for issue in error.errors(include_url=False, include_context=False, include_input=False):
            location = ""
            for field in issue["loc"]:
                if isinstance(field, int):
                    location += f"[{field}]"
                else:
                    location = f"{location}.{field}" if location else field
            prefix = ":".join(part for part in (filename, location) if part)
            message = issue["msg"].removeprefix("Value error, ")
            messages.append(f"{prefix}: {message}" if prefix else message)
        raise ConfigError("\n".join(messages)) from None


def _load_yaml[Model: BaseModel](path: Path, model: type[Model]) -> Model:
    try:
        data = yaml.load(_read(path), Loader=_UniqueKeyLoader)
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        location = f":{mark.line + 1}:{mark.column + 1}" if mark is not None else ""
        message = "duplicate YAML key" if isinstance(error, _DuplicateKey) else "invalid YAML"
        raise ConfigError(f"{path.name}{location}: {message}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name}: expected a YAML mapping")
    return _validate(model, data, path.name)


def _preference_sections(path: Path) -> dict[str, str]:
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    fence = ""
    for line in _COMMENT.sub("", _read(path)).splitlines():
        if marker := _CODE_FENCE.match(line):
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        heading = _HEADING.match(line) if not fence else None
        if heading:
            title = re.sub(r"[ \t]+#+$", "", heading[1].strip())
            if title in sections:
                raise ConfigError(f"{path.name}:{title}: duplicate section")
            current = sections.setdefault(title, []) if title in _PREFERENCE_SECTIONS else None
        elif current is not None:
            current.append(line)
    result = {}
    for title in _PREFERENCE_SECTIONS:
        if title not in sections:
            raise ConfigError(f"{path.name}: missing section '{title}'")
        content = "\n".join(sections[title]).strip()
        if not content:
            raise ConfigError(f"{path.name}:{title}: empty section")
        result[title] = content
    return result


def _load_preferences(path: Path) -> Preferences:
    sections = _preference_sections(path)
    weights: dict[str, int] = {}
    location = f"{path.name}:评分权重"
    for line in sections["评分权重"].splitlines():
        if not line.strip():
            continue
        match = _WEIGHT_LINE.fullmatch(line.strip())
        if not match or match[1] not in _WEIGHT_FIELDS:
            raise ConfigError(f"{location}: expected '- <维度> <整数>%' with a known dimension")
        label, amount = match.groups()
        field = _WEIGHT_FIELDS[label]
        if field in weights:
            raise ConfigError(f"{location}: duplicate weight '{label}'")
        weights[field] = int(amount)
    limit = _LIMIT_LINE.fullmatch(sections["每日简报"])
    if not limit:
        raise ConfigError(f"{path.name}:每日简报: expected '- 每日条目上限 <整数>'")
    return _validate(
        Preferences,
        {
            "focus": sections["关注重点"],
            "exclusions": sections["降噪规则"],
            "weights": weights,
            "daily_limit": int(limit[1]),
        },
        path.name,
    )


def load_config(config_dir: Path | str = "config") -> FrontierConfig:
    """Load the four UTF-8 configuration files from a directory."""
    directory = Path(config_dir)
    return _validate(
        FrontierConfig,
        {
            "sources": _load_yaml(directory / "sources.yaml", SourcesConfig),
            "watchlist": _load_yaml(directory / "watchlist.yaml", WatchlistConfig),
            "taxonomy": _load_yaml(directory / "taxonomy.yaml", TaxonomyConfig),
            "preferences": _load_preferences(directory / "preferences.md"),
        },
    )
