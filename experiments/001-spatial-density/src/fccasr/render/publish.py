"""Publish the tower map to GitHub Pages: a folder with the viewer at its root, then a push.

The site is the ``gh-pages`` branch of this repository, rebuilt as one commit on every
publish so map data never piles up in history. ``CNAME`` gives it the custom domain;
GitHub then redirects dhk.github.io/computational-experiments/ there.

GitHub refuses files over 100 MB, and a Pages site over 1 GB
(https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits),
so the build checks both before anything is pushed.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

DEFAULT_DOMAIN = "fcc-wireless.dhk.io"
BRANCH = "gh-pages"
FILE_LIMIT = 100 * 1024 * 1024
FILE_WARN = 50 * 1024 * 1024
SITE_LIMIT = 1024 * 1024 * 1024


def build_pages(site_dir: Path, pages_dir: Path, domain: str | None = DEFAULT_DOMAIN) -> list[tuple[str, int]]:
    """Copy the rendered site into ``pages_dir`` with CNAME and .nojekyll; return (file, bytes)."""
    site_dir, pages_dir = Path(site_dir), Path(pages_dir)
    if pages_dir.exists():
        shutil.rmtree(pages_dir)
    shutil.copytree(site_dir, pages_dir)
    (pages_dir / ".nojekyll").write_text("", encoding="utf-8")
    if domain:
        (pages_dir / "CNAME").write_text(domain + "\n", encoding="utf-8")
    return sorted((str(p.relative_to(pages_dir)), p.stat().st_size) for p in pages_dir.rglob("*") if p.is_file())


def check_sizes(files: list[tuple[str, int]]) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) against GitHub's limits."""
    errors, warnings = [], []
    for name, size in files:
        if size > FILE_LIMIT:
            errors.append(f"{name} is {size / 1048576:.0f} MB; GitHub refuses files over 100 MB")
        elif size > FILE_WARN:
            warnings.append(f"{name} is {size / 1048576:.0f} MB; GitHub warns above 50 MB and visitors wait for it")
    total = sum(s for _, s in files)
    if total > SITE_LIMIT:
        errors.append(f"the site is {total / 1048576:.0f} MB; GitHub Pages sites are limited to 1 GB")
    return errors, warnings


def push_commands(pages_dir: Path, repo_dir: Path, message: str, remote: str = "origin",
                  git_dir: Path | None = None) -> list[list[str]]:
    """git commands that commit ``pages_dir`` as a single parentless commit and force it onto gh-pages."""
    url = subprocess.run(["git", "-C", str(repo_dir), "remote", "get-url", remote],
                         check=True, capture_output=True, text=True).stdout.strip()
    g = ["git", f"--git-dir={git_dir}", f"--work-tree={pages_dir}"]
    ident = []
    for key in ("user.name", "user.email"):
        v = subprocess.run(["git", "-C", str(repo_dir), "config", key], capture_output=True, text=True,
                           check=False).stdout.strip()
        if v:
            ident += ["-c", f"{key}={v}"]
    return [
        ["git", "init", "-q", "--bare", str(git_dir)],
        [*g, "add", "-A"],
        [*g, *ident, "commit", "-q", "-m", message],
        [*g, "push", "--force", url, f"HEAD:refs/heads/{BRANCH}"],
    ]


def push(pages_dir: Path, repo_dir: Path, message: str, execute: bool = False) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        cmds = push_commands(Path(pages_dir).resolve(), Path(repo_dir).resolve(), message,
                             git_dir=Path(tmp) / "pages.git")
        for c in cmds:
            print(" ".join(c))
            if execute:
                subprocess.run(c, check=True)
    if not execute:
        print("(dry run: add --execute to push)")
