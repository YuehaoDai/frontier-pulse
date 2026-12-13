"""Independent read-side checks for the published version-1 data contract."""

import json
import math
import re
from datetime import date, datetime
from pathlib import Path

from ..public_data import cached_env_secrets, contains_email, public_url, safe_text
from .local_files import ReadError, read_local, stat_local, unsafe_path

MODULE_FIELDS = {
    "benchmarks": ("cohorts", "composites"),
    "extensions": ("extensions", "ranking_groups"),
    "ecosystem": ("tools", "events"),
    "digest": ("items", "alerts"),
}
SOURCE_STATUSES = ("ok", "degraded", "failed", "not_run")
MODULE_STATUSES = ("fresh", "partial", "stale", "unavailable")
SECURITY_STATUSES = ("reviewed", "needs_review", "unreviewed", "blocked")
DOMAIN_PATTERN = r"[a-z][a-z0-9_]*"
ID_PATTERN = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
_RELATIVE_PATH = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*")
_UTC_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z")
_PRIVATE_KEY = re.compile(
    r"(?:^|[_-])(?:password|credentials?|secret|api[_-]?key|"
    r"(?:access|auth|refresh)[_-]?token|authorization)(?:$|[_-])",
    re.IGNORECASE,
)
_MAX_JSON_BYTES = 32 * 1024 * 1024
_MAX_JSON_DEPTH = 64


def _object_pairs(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return result


def _finite_number(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON number")
    return number


def decode_json(data: bytes):
    result = json.loads(
        data.decode("utf-8"),
        object_pairs_hook=_object_pairs,
        parse_float=_finite_number,
        parse_constant=_finite_number,
    )
    pending = [(result, 0)]
    while pending:
        value, depth = pending.pop()
        if depth > _MAX_JSON_DEPTH:
            raise ValueError("JSON nesting exceeds the read limit")
        if isinstance(value, dict):
            pending.extend((child, depth + 1) for child in value.values())
        elif isinstance(value, list):
            pending.extend((child, depth + 1) for child in value)
    return result


def invalid_snapshot() -> ReadError:
    return ReadError("invalid_snapshot", "A local snapshot does not satisfy the v1 data contract.")


def records(container: dict, field: str) -> list[dict]:
    value = container.get(field)
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise invalid_snapshot()
    return value


def utc_time(value: object) -> datetime:
    if isinstance(value, str) and _UTC_TIME.fullmatch(value):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            pass
    raise invalid_snapshot()


def public_payload(value: object) -> None:
    """Apply the project's public data guard before a snapshot can leave the server."""
    with cached_env_secrets():
        checked_keys: set[str] = set()
        checked_strings: set[str] = set()
        stack = [value]
        while stack:
            current = stack.pop()
            if isinstance(current, dict):
                for key, child in current.items():
                    if key not in checked_keys:
                        if _PRIVATE_KEY.search(key):
                            raise ReadError(
                                "unsafe_content", "A local snapshot contains private fields."
                            )
                        if contains_email(key) or not safe_text(key):
                            raise ReadError(
                                "unsafe_content",
                                "A local snapshot contains private or unsafe text.",
                            )
                        checked_keys.add(key)
                    if isinstance(child, str):
                        if child not in checked_strings:
                            if contains_email(child) or not safe_text(child):
                                raise ReadError(
                                    "unsafe_content",
                                    "A local snapshot contains private or unsafe text.",
                                )
                            checked_strings.add(child)
                    elif isinstance(child, (dict, list)):
                        stack.append(child)
            elif isinstance(current, list):
                for child in current:
                    if isinstance(child, str):
                        if child not in checked_strings:
                            if contains_email(child) or not safe_text(child):
                                raise ReadError(
                                    "unsafe_content",
                                    "A local snapshot contains private or unsafe text.",
                                )
                            checked_strings.add(child)
                    elif isinstance(child, (dict, list)):
                        stack.append(child)
            elif isinstance(current, str) and current not in checked_strings:
                if contains_email(current) or not safe_text(current):
                    raise ReadError(
                        "unsafe_content", "A local snapshot contains private or unsafe text."
                    )
                checked_strings.add(current)


def _decode_json_object(data: bytes) -> dict:
    try:
        value = decode_json(data)
    except (ValueError, RecursionError):
        raise ReadError("invalid_json", "A local file is not valid UTF-8 JSON.") from None
    if not isinstance(value, dict):
        raise invalid_snapshot()
    if type(value.get("schema_version")) is not int or value["schema_version"] != 1:
        raise ReadError("unsupported_schema", "Only schema_version 1 is supported.")
    return value


def _json_at(root: Path, parts: tuple[str, ...]) -> dict:
    return _decode_json_object(read_local(root, parts, _MAX_JSON_BYTES))


def _snapshot_parts(path: object, domain: str, module: str, ref: dict) -> tuple[str, ...]:
    if not isinstance(path, str) or not _RELATIVE_PATH.fullmatch(path):
        raise unsafe_path()
    parts = tuple(path.split("/"))
    if any(item in {".", ".."} for item in parts):
        raise unsafe_path()
    snapshot_id = ref.get("snapshot_id")
    if (
        len(parts) != 5
        or parts[:2] != ("snapshots", domain)
        or parts[3:] != (snapshot_id, f"{module}.json")
        or not isinstance(snapshot_id, str)
        or not re.fullmatch(ID_PATTERN, snapshot_id)
    ):
        raise ReadError("snapshot_identity", "The snapshot path does not match the manifest.")
    try:
        if date.fromisoformat(parts[2]).isoformat() != parts[2]:
            raise ValueError
    except ValueError:
        raise invalid_snapshot() from None
    return parts


def _without_install_fields(value: object):
    if isinstance(value, dict):
        return {
            key: _without_install_fields(child)
            for key, child in value.items()
            if key.casefold().replace("_", "").replace("-", "")
            not in {"install", "installcommand", "command"}
        }
    if isinstance(value, list):
        return [_without_install_fields(item) for item in value]
    return value


def _safe_install(extension: dict) -> dict | None:
    review = extension.get("security")
    if not isinstance(review, dict) or review.get("status") not in SECURITY_STATUSES:
        raise invalid_snapshot()
    install = extension.get("install")
    if review["status"] not in {"reviewed", "needs_review"} or not isinstance(install, dict):
        return None
    command, version = install.get("command"), install.get("version")
    if (
        not isinstance(command, str)
        or not command.strip()
        or "\n" in command
        or "\r" in command
        or len(command.splitlines()) != 1
        or not safe_text(command)
        or contains_email(command)
        or not isinstance(version, str)
        or not version
        or version != extension.get("version")
        or not public_url(install.get("upstream_url"))
    ):
        return None
    try:
        utc_time(install.get("verified_at"))
    except ReadError:
        return None
    return {key: install[key] for key in ("command", "version", "upstream_url", "verified_at")}


def _public_extensions(data: dict) -> dict:
    # Drop untrusted install-shaped fields on every result path, including resources.
    sanitized = _without_install_fields(data)
    for row, original in zip(sanitized["extensions"], data["extensions"], strict=True):
        row["install"] = _safe_install(original)
    return sanitized


_MAX_CACHE_ENTRIES = 16
type _FileSignature = tuple[int, int, int, int]


def _serialize_compact(value: dict) -> str:
    return json.dumps(value, allow_nan=False, separators=(",", ":"))


class Snapshots:
    def __init__(self, root: Path):
        self.root = root
        self._manifest_cache: tuple[_FileSignature, dict, str] | None = None
        self._module_cache: dict[
            tuple[str, str, str, str, str], tuple[_FileSignature, dict, str]
        ] = {}

    def _load_manifest_entry(self) -> tuple[dict, str]:
        sig = stat_local(self.root, ("manifest.json",), _MAX_JSON_BYTES)
        if self._manifest_cache is not None and self._manifest_cache[0] == sig:
            return self._manifest_cache[1], self._manifest_cache[2]
        raw = read_local(self.root, ("manifest.json",), _MAX_JSON_BYTES)
        sig = stat_local(self.root, ("manifest.json",), _MAX_JSON_BYTES)
        result = _decode_json_object(raw)
        utc_time(result.get("generated_at"))
        names = set()
        for entry in records(result, "domains"):
            name = entry.get("domain")
            if (
                not isinstance(name, str)
                or not re.fullmatch(DOMAIN_PATTERN, name)
                or name in names
                or not isinstance(entry.get("modules"), dict)
            ):
                raise invalid_snapshot()
            names.add(name)
            for source in records(entry, "source_health"):
                if source.get("status") not in SOURCE_STATUSES:
                    raise invalid_snapshot()
        default = result.get("default_domain")
        if not isinstance(default, str) or default not in names:
            raise invalid_snapshot()
        public_payload(result)
        serialized = _serialize_compact(result)
        self._manifest_cache = (sig, result, serialized)
        return result, serialized

    def manifest(self, *, readonly: bool = False) -> dict:
        data, serialized = self._load_manifest_entry()
        return data if readonly else json.loads(serialized)

    def manifest_json(self) -> str:
        return self._load_manifest_entry()[1]

    @staticmethod
    def domain(manifest: dict, domain: str | None = None) -> dict:
        wanted = domain or manifest["default_domain"]
        for entry in manifest["domains"]:
            if entry["domain"] == wanted:
                return entry
        raise ReadError("unknown_domain", "The requested domain is absent from the local manifest.")

    @staticmethod
    def reference(entry: dict, module: str) -> dict:
        ref = entry["modules"].get(module)
        if not isinstance(ref, dict) or ref.get("status") not in MODULE_STATUSES:
            raise invalid_snapshot()
        return ref

    def _load_module_entry(self, entry: dict, module: str) -> tuple[dict, str]:
        ref = self.reference(entry, module)
        if ref["status"] == "unavailable":
            raise ReadError("module_unavailable", "The manifest has no snapshot for this module.")
        parts = _snapshot_parts(ref.get("path"), entry["domain"], module, ref)
        generated_at = utc_time(ref.get("generated_at"))
        if utc_time(ref.get("stale_after")) < generated_at:
            raise invalid_snapshot()
        sig = stat_local(self.root, parts, _MAX_JSON_BYTES)
        cache_key = (
            entry["domain"],
            module,
            ref["snapshot_id"],
            parts[2],
            ref["generated_at"],
        )
        cached = self._module_cache.get(cache_key)
        if cached is not None and cached[0] == sig:
            return cached[1], cached[2]
        raw = read_local(self.root, parts, _MAX_JSON_BYTES)
        sig = stat_local(self.root, parts, _MAX_JSON_BYTES)
        data = _decode_json_object(raw)
        if (
            data.get("domain"),
            data.get("snapshot_id"),
            data.get("snapshot_date"),
            data.get("generated_at"),
        ) != (entry["domain"], ref["snapshot_id"], parts[2], ref["generated_at"]):
            raise ReadError(
                "snapshot_identity", "The snapshot identity does not match the manifest."
            )
        for field in MODULE_FIELDS[module]:
            records(data, field)
        if module == "extensions":
            data = _public_extensions(data)
        public_payload(data)
        serialized = _serialize_compact(data)
        if len(self._module_cache) >= _MAX_CACHE_ENTRIES:
            self._module_cache.pop(next(iter(self._module_cache)))
        self._module_cache[cache_key] = (sig, data, serialized)
        return data, serialized

    def module(self, entry: dict, module: str, *, readonly: bool = False) -> dict:
        data, serialized = self._load_module_entry(entry, module)
        return data if readonly else json.loads(serialized)

    def module_json(self, entry: dict, module: str) -> str:
        return self._load_module_entry(entry, module)[1]
