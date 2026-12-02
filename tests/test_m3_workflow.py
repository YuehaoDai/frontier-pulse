import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from hashlib import sha256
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


@pytest.mark.parametrize(
    ("workflow", "cron"),
    [("daily-pulse.yml", "17 1 * * *"), ("weekly-pulse.yml", "43 1 * * 1")],
)
def test_pulse_workflows_are_scheduled_after_midnight_utc(workflow, cron):
    assert _workflow(workflow)["on"]["schedule"] == [{"cron": cron}]


def test_collect_and_publish_have_separate_workflow_permissions():
    daily = _workflow("daily-pulse.yml")
    jobs = daily["jobs"]
    assert jobs["collect_and_stage"]["permissions"] == {"contents": "read"}
    assert jobs["publish_data"]["permissions"] == {"contents": "write"}
    assert jobs["publish_data"]["needs"] == "collect_and_stage"
    weekly = _workflow("weekly-pulse.yml")
    assert weekly["jobs"]["archive"]["uses"].endswith("/daily-pulse.yml")
    assert "PAGES_DISPATCH_TOKEN" in weekly["jobs"]["archive"]["secrets"]


def test_pages_subscribes_to_completed_pulse_runs_on_main():
    triggers = _workflow("pages.yml")["on"]
    assert triggers["workflow_run"] == {
        "workflows": ["Daily Pulse", "Weekly Pulse"],
        "types": ["completed"],
        "branches": ["main"],
    }
    assert "workflow_dispatch" in triggers
    assert triggers["repository_dispatch"]["types"] == ["frontier-pulse-data-published"]
    assert triggers["push"]["branches"] == ["main"]


def test_pages_build_requires_main_and_successful_upstream_runs():
    condition = _workflow("pages.yml")["jobs"]["build"]["if"]
    assert " ".join(condition.split()) == (
        "github.ref == 'refs/heads/main' && "
        "(github.event_name != 'workflow_run' || "
        "(github.event.workflow_run.conclusion == 'success' && "
        "github.event.workflow_run.head_branch == 'main'))"
    )


def test_pages_deploy_uses_separate_permissions_and_requires_build():
    pages = _workflow("pages.yml")
    assert pages["permissions"] == {}
    assert pages["jobs"]["build"]["permissions"] == {"contents": "read", "pages": "read"}
    deploy = pages["jobs"]["deploy"]
    assert deploy["needs"] == "build"
    assert deploy["permissions"] == {"pages": "write", "id-token": "write"}


def test_jev_credentials_reach_only_the_read_only_collection_step():
    daily = _workflow("daily-pulse.yml")
    weekly = _workflow("weekly-pulse.yml")
    keys = ("TYPESAFE_API_KEY", "OPENROUTER_API_KEY")
    variables = ("JEV_BASE_URL", "JEV_MODEL", "JEV_OPENROUTER_MODEL")
    staging = next(
        step for step in daily["jobs"]["collect_and_stage"]["steps"] if step.get("id") == "stage"
    )
    for key in keys:
        assert daily["on"]["workflow_call"]["secrets"][key] == {"required": False}
        assert weekly["jobs"]["archive"]["secrets"][key] == "${{ secrets." + key + " }}"
        assert staging["env"][key] == "${{ secrets." + key + " }}"
    for variable in variables:
        assert staging["env"][variable] == "${{ vars." + variable + " }}"
    for name in (*keys, *variables):
        assert name not in str(daily["jobs"]["publish_data"])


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


def test_restored_legacy_archive_does_not_stage_a_second_publication(tmp_path):
    from test_m3_publication import NOW, seed_batch

    from frontier_pulse.config import load_config
    from frontier_pulse.pipeline.publish import publish
    from frontier_pulse.storage.state_archive import archive_state

    bash, git = _bash(), shutil.which("git")
    if not bash or not git:
        pytest.skip("Bash and Git are required to exercise the workflow")

    config_dir = WORKFLOWS.parents[1] / "config"
    config = load_config(config_dir)
    legacy, initial = tmp_path / "legacy.sqlite3", tmp_path / "initial"
    state_path = Path("state/frontier-pulse.sqlite3")
    seed_batch(legacy, config, NOW, ok=True)
    with closing(sqlite3.connect(legacy)) as db, db:
        row = json.loads(db.execute("SELECT item_json FROM extension_items").fetchone()[0])
        row["description"] = "Request access from qa@example.invalid."
        db.execute("UPDATE extension_items SET item_json=?", (json.dumps(row),))
    publish([config], legacy, initial)
    archive_state(legacy, initial / state_path)
    first = (initial / state_path).read_bytes()
    assert b"[redacted-email]" in first and b"qa@example.invalid" not in first

    def run_git(cwd, *args):
        return subprocess.run(
            [git, *map(str, args)],
            cwd=cwd,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    run_git(initial, "init", "--quiet", "--initial-branch=data")
    run_git(initial, "config", "core.autocrlf", "false")
    run_git(initial, "add", ".")
    run_git(
        initial,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=qa@example.invalid",
        "commit",
        "--quiet",
        "-m",
        "Archive migrated state",
    )
    head = run_git(initial, "rev-parse", "HEAD")
    code, checkout = tmp_path / "code", tmp_path / "archive"
    code.mkdir()
    shutil.copytree(config_dir, code / "config")
    run_git(tmp_path, "clone", "--quiet", "-c", "core.autocrlf=false", initial, checkout)
    assert (checkout / state_path).read_bytes() == first

    steps = _workflow("daily-pulse.yml")["jobs"]["collect_and_stage"]["steps"]
    stage = next(step["run"] for step in steps if step.get("id") == "stage")
    collect = 'uv run --locked frontier-pulse collect-pulse --cadence "$CADENCE" --db "$state"'
    assert collect in stage
    script = tmp_path / "stage.sh"
    # Freeze source observations after the workflow restores its committed SQLite.
    script.write_text(stage.replace(collect, 'test -f "$state"'), encoding="utf-8", newline="\n")
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    uv = mock_bin / "uv"
    uv.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        'test "$1 $2 $3" = "run --locked frontier-pulse"\nshift 3\n'
        'exec "$FIXTURE_PYTHON" -c "from frontier_pulse.cli import main; '
        'raise SystemExit(main())" "$@"\n',
        encoding="utf-8",
        newline="\n",
    )
    uv.chmod(0o755)
    runner, output = tmp_path / "runner", tmp_path / "outputs.txt"
    runner.mkdir()
    env = {
        **os.environ,
        "PATH": os.pathsep.join((str(mock_bin), os.environ["PATH"])),
        "RUNNER_TEMP": runner.as_posix(),
        "GITHUB_OUTPUT": output.as_posix(),
        "FIXTURE_PYTHON": Path(sys.executable).as_posix(),
        "CADENCE": "weekly",
        "LLM_API_KEY": "",
        "GITHUB_RUN_ID": "1",
        "GITHUB_RUN_ATTEMPT": "1",
    }
    result = subprocess.run(
        [bash, str(script)],
        cwd=code,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    second = (checkout / state_path).read_bytes()
    assert sha256(first).hexdigest() == sha256(second).hexdigest()
    assert first == second
    assert output.read_text(encoding="utf-8").splitlines() == ["changed=false"]
    assert not any(path.is_file() for path in (runner / "pulse-data").rglob("*"))
    assert run_git(checkout, "status", "--porcelain") == ""
    assert run_git(checkout, "rev-parse", "HEAD") == head
    assert run_git(initial, "rev-parse", "HEAD") == head
