import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    filename = "frontier-pulse.exe" if os.name == "nt" else "frontier-pulse"
    executable = Path(sys.executable).with_name(filename)
    return subprocess.run(
        [str(executable), *args],
        cwd=cwd,
        check=False,
        capture_output=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=10,
    )


def test_validates_checked_in_config_by_default() -> None:
    result = run_cli("validate-config")

    assert result.returncode == 0, result.stderr
    assert "Configuration valid" in result.stdout
    assert "domain ai" in result.stdout
    assert result.stderr == ""


def test_summarizes_a_different_configuration_directory(config_dir: Path, tmp_path: Path) -> None:
    result = run_cli("summary-config", "--config-dir", str(config_dir), cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    for line in (
        "Domain quantum_computing (schema v1)",
        "Sources 1 active, 1 excluded",
        "By tier T1=1, T1.5=0, T2=0",
        "By module benchmarks=1, extensions=0, ecosystem=0",
        "Watchlist sitemaps=1, repositories=1, track_releases=1",
        "Taxonomy extension_types=1, extension_categories=1, "
        "ecosystem_categories=1, arsenal_statuses=2",
        "Daily digest limit 8",
        "Scoring weights frontier=30%, usefulness=25%, authority=20%, value=10%, safety=15%",
    ):
        assert line in result.stdout.splitlines()


@pytest.mark.parametrize("command", ["validate-config", "summary-config"])
def test_invalid_bundle_returns_one_and_writes_only_to_stderr(command: str, tmp_path: Path) -> None:
    result = run_cli(command, "--config-dir", str(tmp_path))

    assert result.returncode == 1
    assert result.stdout == ""
    assert "sources.yaml: file not found" in result.stderr
    assert "Traceback" not in result.stderr


def test_rejects_unknown_cli_command_with_usage_status() -> None:
    result = run_cli("collect-now")

    assert result.returncode == 2
    assert "usage: frontier-pulse" in result.stderr
    assert "invalid choice" in result.stderr
