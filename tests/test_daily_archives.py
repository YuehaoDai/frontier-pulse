import json
import shutil
from datetime import timedelta

import pytest
from test_m3_publication import NOW, seed_batch

from frontier_pulse.config import load_config
from frontier_pulse.pipeline.publish import apply_staged_publication, plan_publication, publish
from frontier_pulse.publication.validate import PublishError, check_archive
from frontier_pulse.storage.state_archive import archive_state


def test_each_domain_has_a_manifest_for_its_local_day(tmp_path, config_dir):
    from test_m3_publication import seed_ecosystem

    configs = [load_config(), load_config(config_dir)]
    db, root = tmp_path / "state.db", tmp_path / "data"
    at = NOW - timedelta(hours=2)
    seed_ecosystem(db, configs[0], at, ok=True)
    seed_ecosystem(db, configs[1], at - timedelta(days=1), ok=True)
    latest = publish(configs, db, root)
    for entry in latest["domains"]:
        domain = entry["domain"]
        day = "2026-11-28" if domain == "ai" else "2026-11-27"
        path = f"archives/{domain}/{day}/manifest.json"
        archived = check_archive(
            lambda name: (root / name).read_bytes(),
            verify_aliases=False,
            manifest_path=path,
        )
        assert archived.default_domain == domain
        assert archived.generated_at == latest["generated_at"]
        assert [row.model_dump() for row in archived.domains] == [entry]


def test_plan_backfills_best_history_and_apply_validates_both_dates(tmp_path):
    from frontier_pulse.pipeline.publish import validate_publish

    config = load_config()
    db, root, staged = (tmp_path / name for name in ("state.db", "data", "stage"))
    seed_batch(db, config, NOW, ok=True)
    first = publish([config], db, root)
    past = root / "archives/ai/2026-11-28/manifest.json"
    past.unlink(missing_ok=True)
    current = first["domains"][0]["modules"]
    original = root / current["digest"]["path"]
    for batch, time, mode, count in (
        ("pulse-best", "00:05", "jev_plus_llm", 2),
        ("pulse-older", "00:03", "jev_plus_llm", 2),
        ("pulse-later", "00:07", "llm_two_stage", 2),
        ("pulse-short", "00:08", "jev_plus_llm", 1),
        ("pulse-empty", "00:09", "jev_plus_llm", 0),
    ):
        path = original.parent.parent / batch / "digest.json"
        path.parent.mkdir()
        payload = json.loads(original.read_bytes())
        payload.update(snapshot_id=batch, generated_at=f"2026-11-28T{time}:00Z", analysis_mode=mode)
        payload["items"] = payload["items"][:count]
        if payload["items"]:
            payload["items"][0]["evidence"][0]["source_id"] = "retired_sitemap"
        payload["alerts"] = []
        path.write_text(json.dumps(payload), encoding="utf-8")
    (original.parent.parent / "pulse-missing").mkdir()
    empty_date = root / "snapshots/ai/2026-11-27/pulse-empty"
    empty_date.mkdir(parents=True)
    saved_bench = empty_date / "benchmarks.json"
    bench = json.loads((root / current["benchmarks"]["path"]).read_bytes())
    bench.update(
        snapshot_date="2026-11-27", snapshot_id="pulse-empty", generated_at="2026-11-27T00:00:00Z"
    )
    saved_bench.write_text(json.dumps(bench), encoding="utf-8")

    seed_batch(db, config, NOW + timedelta(days=1), ok=True)
    overlay = plan_publication([config], db, root)
    assert overlay == plan_publication([config], db, root)
    assert "archives/ai/2026-11-27/manifest.json" not in overlay
    for name, data in overlay.items():
        path = staged / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    archived = json.loads(overlay["archives/ai/2026-11-28/manifest.json"])
    assert archived["generated_at"] == "2026-11-28T00:05:00Z"
    entry = archived["domains"][0]
    assert entry["modules"]["digest"]["snapshot_id"] == "pulse-best"
    assert entry["modules"]["benchmarks"]["status"] == "stale"
    assert entry["modules"]["benchmarks"]["path"] == current["benchmarks"]["path"]
    assert {row["source_id"] for row in entry["source_health"]} >= {"retired_sitemap"}
    archive_state(db, staged / "state/frontier-pulse.sqlite3")

    bad = tmp_path / "bad"
    shutil.copytree(staged, bad)
    today = "archives/ai/2026-11-29/manifest.json"
    (bad / today).write_bytes(overlay["archives/ai/2026-11-28/manifest.json"])
    with pytest.raises(PublishError, match="archive domain or date"):
        apply_staged_publication(bad, root)
    assert not past.exists()

    apply_staged_publication(staged, root)
    validate_publish(root)
    assert (root / today).is_file()
    past.write_bytes((root / today).read_bytes())
    with pytest.raises(PublishError, match="archive domain or date"):
        validate_publish(root)
