"""The weekly Cloud Run job's scripts: the row-count guard, and setup.sh printing before it runs."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

EXP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXP / "checks"))
import rowcount_guard  # noqa: E402


def _manifest(**rows):
    tables = []
    for key, n in rows.items():
        family, layer, name = key.split("__")
        scope = "snapshot" if name.startswith("snap_") else "table"
        tables.append({"family": family, "layer": layer, "name": name, "scope": scope, "rows": n})
    return {"tables": tables}


def test_guard_passes_small_moves_and_new_tables():
    old = _manifest(asr__gold__dim_structure=1000, uls__silver__snap_hd=50)
    new = _manifest(asr__gold__dim_structure=1040, uls__silver__snap_hd=0, uls__gold__fact_new=7)
    lines, problems = rowcount_guard.compare(new, old, 0.05)
    assert problems == []  # +4%, and a per-snapshot table may be empty one week
    assert any(line.endswith("new") for line in lines)


@pytest.mark.parametrize("new_rows, expect", [(1060, "moved +6.00%"), (0, "has none"), (None, "missing")])
def test_guard_stops_big_moves_empty_and_missing_tables(new_rows, expect):
    old = _manifest(asr__gold__dim_structure=1000)
    new = _manifest() if new_rows is None else _manifest(asr__gold__dim_structure=new_rows)
    _, problems = rowcount_guard.compare(new, old, 0.05)
    assert len(problems) == 1 and expect in problems[0]


def test_guard_cli_first_release_and_exit_codes(tmp_path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(_manifest(asr__gold__dim_structure=1000)))
    b.write_text(json.dumps(_manifest(asr__gold__dim_structure=2000)))
    assert rowcount_guard.main([str(a)]) == 0  # no previous release: print and pass
    assert rowcount_guard.main([str(b), str(a)]) == 1
    assert rowcount_guard.main([str(b), str(a), "--max-change", "1.5"]) == 0


@pytest.fixture
def fake_cloud(tmp_path):
    """gcloud and bq stand-ins that log every call; only --help and --dry-run calls succeed."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    log = tmp_path / "calls.log"
    for name in ("gcloud", "bq"):
        p = bin_ / name
        p.write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\n'
                     'case " $* " in *" --help "*|*" --dry-run "*) exit 0 ;; esac\nexit 1\n')
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return bin_, log


STEPS = ["apis", "bucket", "accounts", "secret", "image", "job", "schedule", "seed", "dry-run", "go-live"]


@pytest.mark.parametrize("step", STEPS)
def test_setup_dry_run_prints_and_changes_nothing(tmp_path, fake_cloud, step):
    bin_, log = fake_cloud
    data = tmp_path / "data"
    (data / "raw").mkdir(parents=True)
    (data / "uls" / "raw").mkdir(parents=True)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "REF": "a" * 40, "DATA": str(data)}
    out = subprocess.run([str(EXP / "cloud" / "setup.sh"), step], env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().endswith("(dry run: add --execute to run these)")
    assert "+ gcloud" in out.stdout or "+ bq" in out.stdout
    calls = log.read_text().splitlines() if log.exists() else []
    assert all("--help" in c or "--dry-run" in c for c in calls), calls  # nothing that changes anything


def test_setup_job_starts_as_dry_run_and_go_live_switches_it():
    env = {**os.environ, "REF": "b" * 40}
    job = subprocess.run([str(EXP / "cloud" / "setup.sh"), "job"], env=env, capture_output=True, text=True).stdout
    assert "RUN_MODE=dry-run" in job and "--max-retries=0" in job and "type=ephemeral-disk" in job
    live = subprocess.run([str(EXP / "cloud" / "setup.sh"), "go-live"], capture_output=True, text=True).stdout
    assert "--update-env-vars=RUN_MODE=execute" in live and live.count("scheduler jobs resume") == 2


def test_setup_refuses_a_short_ref_and_unknown_steps():
    run = lambda *a, **env: subprocess.run([str(EXP / "cloud" / "setup.sh"), *a], capture_output=True,
                                           text=True, env={**os.environ, **env})
    assert run("image", REF="main").returncode == 2
    assert run("nope").returncode == 2
    assert run("apis", "--yes").returncode == 2


def test_run_weekly_parses_and_rejects_a_bad_mode():
    script = EXP / "cloud" / "run-weekly.sh"
    subprocess.run(["bash", "-n", str(script)], check=True)
    out = subprocess.run([str(script)], env={**os.environ, "RUN_MODE": "publish"}, capture_output=True, text=True)
    assert out.returncode == 2 and "RUN_MODE" in out.stderr
    out = subprocess.run([str(script), "--yes"], capture_output=True, text=True)
    assert out.returncode == 2
