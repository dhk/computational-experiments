"""The build and release checkout scripts, on throwaway git repositories (no network, no uv)."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

EXP = Path(__file__).resolve().parents[1]
SCRIPTS = ("build-snapshot.sh", "release-checkout.sh")
pytestmark = pytest.mark.skipif(not shutil.which("git") or not shutil.which("bash"), reason="needs git and bash")


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repos(tmp_path, monkeypatch):
    """origin (bare), a clone that pushes, and a detached worktree like ce-build or ce-publish."""
    for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(k, "t@t" if k.endswith("EMAIL") else "t")
    origin, dev, work = tmp_path / "origin.git", tmp_path / "dev", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(dev)], check=True, capture_output=True)
    scripts = dev / "experiments" / "001-spatial-density" / "scripts"
    scripts.mkdir(parents=True)
    for name in SCRIPTS:
        shutil.copy2(EXP / "scripts" / name, scripts / name)
    (dev / "scripts").mkdir()
    (dev / "scripts" / "ce-run").write_text("#!/bin/sh\nexit 0\n")
    git(dev, "add", ".")
    git(dev, "commit", "-q", "-m", "one")
    git(dev, "push", "-q", "origin", "HEAD:main")
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)
    git(work, "checkout", "-q", "--detach", "origin/main")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text("#!/bin/sh\nexit 0\n")  # uv sync is not under test
    (bin_dir / "uv").chmod(0o755)
    data = tmp_path / "data"
    for raw in (data / "raw" / "2026-12-27", data / "uls" / "raw" / "2026-12-27"):
        raw.mkdir(parents=True)
        (raw / "manifest.json").write_text("{}")
    return {"dev": dev, "work": work, "data": data, "path": f"{bin_dir}:{os.environ['PATH']}"}


def run(repos, script, *args):
    path = repos["work"] / "experiments" / "001-spatial-density" / "scripts" / script
    env = {**os.environ, "DATA": str(repos["data"]), "PATH": repos["path"]}
    env.pop("CE_BUILD_SYNCED", None)
    return subprocess.run(["bash", str(path), *args], capture_output=True, text=True, env=env)


def advance_main(repos, message="two"):
    (repos["dev"] / "notes.txt").write_text(message)
    git(repos["dev"], "add", "notes.txt")
    git(repos["dev"], "commit", "-q", "-m", message)
    git(repos["dev"], "push", "-q", "origin", "HEAD:main")
    return git(repos["dev"], "rev-parse", "HEAD")


def write_reports(repos, asr, uls=None, dirty=False):
    for folder, commit in ((repos["data"] / "reports", asr), (repos["data"] / "uls" / "reports", uls or asr)):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "2026-12-27.json").write_text(json.dumps({"code": {"commit": commit, "dirty": dirty}}))


# build-snapshot.sh

def test_build_moves_to_the_latest_main_before_building(repos):
    new = advance_main(repos)
    r = run(repos, "build-snapshot.sh", "--dry-run", "2026-12-27")
    assert r.returncode == 0, r.stderr
    assert git(repos["work"], "rev-parse", "HEAD") == new
    assert "dry run" in r.stdout and "uls-build 2026-12-27" in r.stdout


def test_build_refuses_uncommitted_changes(repos):
    script = repos["work"] / "experiments" / "001-spatial-density" / "scripts" / "build-snapshot.sh"
    script.write_text(script.read_text() + "\n# local edit\n")
    r = run(repos, "build-snapshot.sh", "--dry-run", "2026-12-27")
    assert r.returncode == 1 and "uncommitted changes" in r.stderr


def test_build_refuses_a_branch_checkout(repos):
    git(repos["work"], "checkout", "-q", "-b", "someones-work")
    advance_main(repos)
    r = run(repos, "build-snapshot.sh", "--dry-run", "2026-12-27")
    assert r.returncode == 1 and "on branch someones-work" in r.stderr
    assert git(repos["work"], "symbolic-ref", "--short", "HEAD") == "someones-work"  # left where it was


def test_build_needs_both_raw_snapshots(repos):
    shutil.rmtree(repos["data"] / "uls" / "raw" / "2026-12-27")
    r = run(repos, "build-snapshot.sh", "--dry-run", "2026-12-27")
    assert r.returncode == 1 and "uls/raw/2026-12-27/manifest.json" in r.stderr


def test_build_needs_a_date(repos):
    assert run(repos, "build-snapshot.sh", "--dry-run").returncode == 2


# release-checkout.sh

def test_release_checks_out_the_commit_that_built_the_snapshot(repos):
    built = git(repos["work"], "rev-parse", "HEAD")
    advance_main(repos)
    git(repos["work"], "fetch", "-q", "origin")
    git(repos["work"], "checkout", "-q", "--detach", "origin/main")
    write_reports(repos, built)
    r = run(repos, "release-checkout.sh", "2026-12-27")
    assert r.returncode == 0, r.stderr
    assert git(repos["work"], "rev-parse", "HEAD") == built


@pytest.mark.parametrize("case, message", [
    ("mixed", "different commits"),
    ("dirty", "uncommitted changes; rebuild"),
    ("tag", "tag snapshot-2026-12-27 is at"),
    ("missing", "no build report"),
    ("later", "has been built for 2027-01-03 since 2026-12-27"),
])
def test_release_refuses(repos, case, message):
    built = git(repos["work"], "rev-parse", "HEAD")
    other = advance_main(repos)
    git(repos["work"], "fetch", "-q", "origin")
    if case == "mixed":
        write_reports(repos, built, other)
    elif case == "dirty":
        write_reports(repos, built, dirty=True)
    elif case == "later":
        write_reports(repos, built)
        (repos["data"] / "uls" / "reports" / "2027-01-03.json").write_text(
            json.dumps({"code": {"commit": other, "dirty": False}}))
    elif case == "tag":
        write_reports(repos, built)
        git(repos["dev"], "tag", "snapshot-2026-12-27", other)
        git(repos["dev"], "push", "-q", "origin", "snapshot-2026-12-27")
    before = git(repos["work"], "rev-parse", "HEAD")
    r = run(repos, "release-checkout.sh", "2026-12-27")
    assert r.returncode != 0 and message in r.stderr, r.stderr
    assert git(repos["work"], "rev-parse", "HEAD") == before


def test_release_accepts_a_tag_on_the_build_commit(repos):
    built = git(repos["work"], "rev-parse", "HEAD")
    write_reports(repos, built)
    git(repos["dev"], "tag", "snapshot-2026-12-27", built)
    git(repos["dev"], "push", "-q", "origin", "snapshot-2026-12-27")
    r = run(repos, "release-checkout.sh", "--dry-run", "2026-12-27")
    assert r.returncode == 0 and "would detach" in r.stdout, r.stderr


# site-release.sh and weekly-release.sh: the weekly site release (DHK, 2026-12-27: it deploys by itself).

def _site_repos(repos):
    """Add the two weekly scripts to main and move the worktree onto it."""
    scripts = repos["dev"] / "experiments" / "001-spatial-density" / "scripts"
    for name in ("site-release.sh", "weekly-release.sh", "dataset-release.sh"):
        shutil.copy2(EXP / "scripts" / name, scripts / name)
    git(repos["dev"], "add", ".")
    git(repos["dev"], "commit", "-q", "-m", "site scripts")
    git(repos["dev"], "push", "-q", "origin", "HEAD:main")
    git(repos["work"], "fetch", "-q", "origin")
    git(repos["work"], "checkout", "-q", "--detach", "origin/main")


def _built(data, week, commit=None):
    for d in (data / "reports", data / "uls" / "reports"):
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{week}.json").write_text(json.dumps({"code": {"commit": commit, "dirty": False}}) if commit else "{}")


def run_site(repos, script, *args):
    path = repos["work"] / "experiments" / "001-spatial-density" / "scripts" / script
    env = {**os.environ, "DATA": str(repos["data"]), "PATH": repos["path"],
           "FCC_SITE_URL": "http://127.0.0.1:9", "CE_BUILD": str(repos["work"]), "CE_SITE": str(repos["work"]), "CE_PUBLISH": str(repos["work"])}
    for k in ("CE_BUILD_SYNCED", "CE_SITE_SYNCED"):
        env.pop(k, None)
    return subprocess.run(["bash", str(path), *args], capture_output=True, text=True, env=env)


def test_site_release_dry_run_takes_the_newest_built_week_and_pins_both_sources(repos):
    _site_repos(repos)
    _built(repos["data"], "2026-12-20")
    _built(repos["data"], "2026-12-27")
    (repos["data"] / "reports" / "2027-01-03.json").write_text("{}")  # ASR built, ULS not yet
    r = run_site(repos, "site-release.sh", "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "week 2026-12-27" in r.stdout
    assert "site-export --snapshot-date 2026-12-27 --uls-snapshot-date 2026-12-27" in r.stdout
    assert "render --snapshot-date 2026-12-27 --uls-snapshot-date 2026-12-27 --canonical http://127.0.0.1:9/ --site-links" in r.stdout
    assert "pack-site.py" in r.stdout and "--map" in r.stdout
    assert "deploy-renderer.sh" in r.stdout and "--execute" in r.stdout
    assert "ce-run --heavy" in r.stdout


def test_site_release_refuses_a_branch_and_an_unbuilt_week(repos):
    _site_repos(repos)
    r = run_site(repos, "site-release.sh", "--dry-run")
    assert r.returncode == 1 and "no week has both" in r.stderr
    r = run_site(repos, "site-release.sh", "2026-12-27", "--dry-run")
    assert r.returncode == 1 and "build 2026-12-27 first" in r.stderr
    git(repos["work"], "switch", "-q", "-c", "someones-work")
    r = run_site(repos, "site-release.sh", "--dry-run")
    assert r.returncode == 1 and "on branch someones-work" in r.stderr


def test_weekly_release_builds_an_unbuilt_week_then_releases(repos):
    _site_repos(repos)
    r = run_site(repos, "weekly-release.sh", "--dry-run")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "newest downloaded week 2026-12-27" in r.stdout
    assert "building 2026-12-27" in r.stdout and "build-snapshot: dry run" in r.stdout
    _built(repos["data"], "2026-12-27", git(repos["work"], "rev-parse", "HEAD"))
    r = run_site(repos, "weekly-release.sh", "--dry-run")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "2026-12-27 is already built" in r.stdout and "site-release: dry run" in r.stdout
    assert r.stdout.index("site-release: dry run") < r.stdout.index("dataset-release: week 2026-12-27; dry run")
    assert (repos["data"] / "logs" / "weekly-release.log").read_text().count("weekly-release") >= 2


# dataset-release.sh: the weekly BigQuery load and Hugging Face release (merging it is DHK's standing yes).

def test_dataset_release_dry_run_lists_every_step_in_order(repos):
    _site_repos(repos)
    _built(repos["data"], "2026-12-27", git(repos["work"], "rev-parse", "HEAD"))
    r = run_site(repos, "dataset-release.sh", "--dry-run")
    assert r.returncode == 0, r.stdout + r.stderr
    steps = ["release-checkout.sh\" 2026-12-27", "release 2026-12-27", "check_tables 2026-12-27",
             "ddl --apply --execute", "bq-load 2026-12-27 --layers bronze,silver,gold --execute",
             "describe --layers bronze,silver,gold --execute", "publish-uls.sh --include-public --execute",
             "release-mark 2026-12-27 --execute", "parity 2026-12-27 --expect-public --execute --no-hf",
             "hf-stage --out", "release-stage 2026-12-27", "hf upload davehk/fcc-wireless-towers-and-links",
             "hf repos tag create davehk/fcc-wireless-towers-and-links snapshot-2026-12-27",
             "parity 2026-12-27 --no-bigquery --hf-repo davehk/fcc-wireless-towers-and-links --hf-revision snapshot-2026-12-27", "mark_released 2026-12-27"]
    at = [r.stdout.index(s) for s in steps]
    assert at == sorted(at), dict(zip(steps, at))
    assert "ce-run\" --heavy" in r.stdout or "ce-run --heavy" in r.stdout
    for never in ("bq-public", "datasets --create", "--public", "suppressions"):
        assert never not in r.stdout, never


def test_dataset_release_refuses_a_branch_an_unbuilt_week_and_a_released_one(repos):
    _site_repos(repos)
    r = run_site(repos, "dataset-release.sh", "2026-12-27", "--dry-run")
    assert r.returncode == 1 and "build 2026-12-27 first" in r.stderr
    _built(repos["data"], "2026-12-27", git(repos["work"], "rev-parse", "HEAD"))
    git(repos["work"], "switch", "-q", "-c", "someones-work")
    r = run_site(repos, "dataset-release.sh", "--dry-run")
    assert r.returncode == 1 and "on branch someones-work" in r.stderr
    marker = repos["data"] / "release" / "2026-12-27" / "published.json"
    marker.parent.mkdir(parents=True)
    marker.write_text("{}")
    r = run_site(repos, "dataset-release.sh", "--dry-run")
    assert r.returncode == 0 and "already released" in r.stdout
