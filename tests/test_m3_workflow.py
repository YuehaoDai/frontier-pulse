import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"
COMMIT = "1" * 40


def _workflow(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _bash():
    if os.name != "nt":
        return shutil.which("bash")
    if git := shutil.which("git"):
        bash = Path(git).resolve().parent.parent / "bin/bash.exe"
        if bash.is_file():
            return str(bash)
    return None


def test_collect_and_publish_have_separate_workflow_permissions():
    daily = _workflow("daily-pulse.yml")
    jobs = daily["jobs"]
    assert jobs["collect_and_stage"]["permissions"] == {"contents": "read"}
    assert jobs["publish_data"]["permissions"] == {"contents": "write"}
    assert jobs["publish_data"]["needs"] == "collect_and_stage"
    weekly = _workflow("weekly-pulse.yml")
    assert weekly["jobs"]["archive"]["uses"].endswith("/daily-pulse.yml")
    assert "PAGES_DISPATCH_TOKEN" in weekly["jobs"]["archive"]["secrets"]


@pytest.mark.parametrize(
    "with_token,snapshot_id",
    [
        (False, "pulse-verified"),
        (True, "pulse-verified"),
        (True, None),
    ],
)
def test_pages_notification_posts_only_public_metadata(tmp_path, with_token, snapshot_id):
    bash = _bash()
    if not bash:
        pytest.skip("Bash is required to exercise the workflow step")

    steps = _workflow("daily-pulse.yml")["jobs"]["publish_data"]["steps"]
    notify = next(step for step in steps if step.get("id") == "refresh_pages")
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "default_domain": "ai",
                "domains": [
                    {"domain": "other", "modules": {"digest": {"snapshot_id": "another-domain"}}},
                    {"domain": "ai", "modules": {"digest": {"snapshot_id": snapshot_id}}},
                ],
            }
        ),
        encoding="utf-8",
    )
    script = tmp_path / "notify.sh"
    script.write_text(notify["run"], encoding="utf-8", newline="\n")

    mock_bin = tmp_path / "mock-bin"
    mock_bin.mkdir()
    gh = mock_bin / "gh"
    gh.write_text(
        '#!/usr/bin/env bash\nprintf "%s\\n" "$@" > arguments.txt\ncat > request.json\n',
        encoding="utf-8",
        newline="\n",
    )
    gh.chmod(0o755)
    env = {
        **os.environ,
        "PATH": os.pathsep.join(
            (str(mock_bin), str(Path(sys.executable).parent), os.environ["PATH"])
        ),
        "GITHUB_REPOSITORY": "example/frontier-pulse",
        "CADENCE": "weekly",
        "COMMIT_SHA": COMMIT,
    }
    env.pop("GH_TOKEN", None)
    if with_token:
        env["GH_TOKEN"] = "fixture-authorization"
    result = subprocess.run(
        [bash, str(script)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    request = tmp_path / "request.json"
    if with_token:
        actual = json.loads(request.read_bytes())
        assert actual == {
            "event_type": "frontier-pulse-data-published",
            "client_payload": {
                "cadence": "weekly",
                "commit_sha": COMMIT,
                "snapshot_id": snapshot_id,
            },
        }
        args = (tmp_path / "arguments.txt").read_text(encoding="utf-8")
        assert "repos/example/frontier-pulse/dispatches" in args
        assert "POST" in args and env["GH_TOKEN"] not in args
    else:
        assert not request.exists()
        assert "PAGES_DISPATCH_TOKEN" in result.stdout
