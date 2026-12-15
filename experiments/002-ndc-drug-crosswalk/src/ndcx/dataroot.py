"""Which data folder a command works on, and what that folder is for.

All of Experiment 002's worktrees share one data folder. Until 2026-12-15 each CLI defaulted to the
current worktree's own ``data/``, so a trial worktree downloaded MED-RT and MeSH into a folder of its
own; the shared build never saw them and published empty tables. Now:

* There is no default folder: ``--data`` or the ``NDCX_DATA`` environment variable names it.
* A data folder carries a marker file saying what it is for. ``shared`` is the one folder every
  worktree builds and publishes from; ``trial`` is a scratch build that reads raw files linked from
  the shared folder.
* Downloads and registrations go only into the shared folder, so every raw file lands in one place.
  Publishing (BigQuery loads, the site export, Hugging Face staging) reads only the shared folder.
  The made-up sample goes only into a trial folder.
* ``ndcx --data <folder> data-root shared|trial`` writes the marker (prints until ``--execute``).
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

MARKER = ".ndcx-data-root.json"
ENV = "NDCX_DATA"
ROLES = ("shared", "trial")


class DataRootError(SystemExit):
    """The data folder is missing, unmarked, or not the kind this command may use."""

    def __init__(self, message: str):
        super().__init__(f"ndcx: {message}")


def resolve(given: Path | None, environ=os.environ) -> Path:
    """The data folder: ``--data`` if given, else ``$NDCX_DATA``. There is no default."""
    if given is None and environ.get(ENV):
        given = Path(environ[ENV])
    if given is None:
        raise DataRootError(f"no data folder: pass --data <absolute path> or set {ENV}. The shared folder "
                            "is in the repo's CLAUDE.md table; a worktree's own data/ is not used by default")
    return Path(given).expanduser().resolve()


def role(root: Path) -> str | None:
    """The folder's role from its marker, or None when it has none."""
    marker = Path(root) / MARKER
    if not marker.exists():
        return None
    found = json.loads(marker.read_text()).get("role")
    if found not in ROLES:
        raise DataRootError(f"{marker} names role {found!r}; expected one of {ROLES}")
    return found


def require(root: Path, command: str, allowed: tuple[str, ...]) -> str:
    """Refuse unless ``root`` exists and is marked with one of ``allowed`` roles."""
    root = Path(root)
    if not root.is_dir():
        raise DataRootError(f"{command}: {root} is not a folder")
    found = role(root)
    if found is None:
        raise DataRootError(f"{command}: {root} has no {MARKER}. Mark the shared folder once with "
                            f"`ndcx --data {root} data-root shared --execute` (or `trial` for a scratch build)")
    if found not in allowed:
        why = {"shared": "downloads, registrations and anything published use the shared data folder only",
               "trial": "the made-up sample goes into a trial folder, never the shared one"}[allowed[0]]
        raise DataRootError(f"{command}: {root} is a {found} folder; {why}")
    return found


def mark(root: Path, new_role: str, execute: bool = False, out=print) -> Path:
    """Write the marker. Refuses to change a folder's existing role."""
    if new_role not in ROLES:
        raise DataRootError(f"data-root: role must be one of {ROLES}")
    root = Path(root)
    current = role(root) if root.is_dir() else None
    if current == new_role:
        out(f"{root} is already marked {new_role}")
        return root / MARKER
    if current is not None:
        raise DataRootError(f"data-root: {root} is marked {current}; change it by hand only if you mean to")
    if not root.is_dir():
        raise DataRootError(f"data-root: {root} is not a folder")
    body = {"role": new_role, "marked_at": datetime.now(UTC).isoformat(timespec="seconds")}
    if not execute:
        out(f"would write {root / MARKER}: {json.dumps(body)}  (run again with --execute)")
        return root / MARKER
    (root / MARKER).write_text(json.dumps(body, indent=2) + "\n")
    out(f"marked {root} as {new_role}")
    return root / MARKER
