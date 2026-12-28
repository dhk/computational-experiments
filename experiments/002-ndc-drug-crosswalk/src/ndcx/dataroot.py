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

The marker alone only stops accidents: anyone can mark a second folder. So marking a folder shared
also writes ``~/.config/ndcx/shared-data.json`` (``$NDCX_CONFIG`` overrides the path) with the
folder's resolved path and an id that is also in its marker, and a second folder cannot be marked
shared while that one still is. Every command that needs the shared folder checks both: the
folder must be the configured path and carry the configured id. One account on one machine
therefore has one shared folder; this does not stop someone editing the config by hand.

Commands that write to a data folder, or publish from it, hold ``<folder>/.ndcx.lock`` (``lock``)
while they run, so two of them never work on one folder at once. A command started by the one
holding the lock (the weekly refresh runs ``ndcx bq-load``) goes ahead.
"""

from __future__ import annotations

import fcntl
import json
import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

MARKER = ".ndcx-data-root.json"
LOCK = ".ndcx.lock"
ENV = "NDCX_DATA"
CONFIG_ENV = "NDCX_CONFIG"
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


def _marker(root: Path) -> dict | None:
    marker = Path(root) / MARKER
    return json.loads(marker.read_text()) if marker.exists() else None


def role(root: Path) -> str | None:
    """The folder's role from its marker, or None when it has none."""
    body = _marker(root)
    if body is None:
        return None
    found = body.get("role")
    if found not in ROLES:
        raise DataRootError(f"{Path(root) / MARKER} names role {found!r}; expected one of {ROLES}")
    return found


def config_path(environ=os.environ) -> Path:
    """Where the shared folder's path and id are kept, outside every data folder and worktree."""
    return Path(environ.get(CONFIG_ENV) or Path.home() / ".config" / "ndcx" / "shared-data.json")


def shared_config() -> dict | None:
    path = config_path()
    return json.loads(path.read_text()) if path.exists() else None


def _is_the_shared_one(root: Path, config: dict | None) -> bool:
    body = _marker(root) or {}
    return (config is not None and config.get("path") == str(Path(root).resolve())
            and body.get("role") == "shared" and body.get("root_id") == config.get("root_id"))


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
    if found == "shared":
        config = shared_config()
        if not _is_the_shared_one(root, config):
            named = config.get("path") if config else None
            raise DataRootError(f"{command}: {root} is marked shared but is not the shared data folder in "
                                f"{config_path()} ({named or 'none configured'}). Run "
                                f"`ndcx --data <folder> data-root shared --execute` on the one shared folder")
    return found


@contextmanager
def lock(root: Path, command: str) -> Iterator[None]:
    """Hold ``<root>/.ndcx.lock`` for one command; refuse at once if another command holds it."""
    path = Path(root) / LOCK
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            try:
                holder = json.loads(path.read_text() or "{}")
            except json.JSONDecodeError:
                holder = {}
            if holder.get("pid") != os.getppid():  # a command the holder started may go ahead
                raise DataRootError(f"{command}: another ndcx command is using {root}: {holder.get('command')} "
                                    f"(pid {holder.get('pid')}, since {holder.get('since')}). Let it finish "
                                    "first") from None
        else:
            os.ftruncate(fd, 0)
            os.write(fd, json.dumps({"command": command, "pid": os.getpid(),
                                     "since": datetime.now(UTC).isoformat(timespec="seconds")}).encode())
        yield
    finally:
        os.close(fd)  # releases the lock


def mark(root: Path, new_role: str, execute: bool = False, out=print) -> Path:
    """Write the marker, and for ``shared`` the config that names this folder as the one shared folder.
    Refuses to change a folder's role, or to mark a second folder shared while the first still is."""
    if new_role not in ROLES:
        raise DataRootError(f"data-root: role must be one of {ROLES}")
    root = Path(root).resolve()
    if not root.is_dir():
        raise DataRootError(f"data-root: {root} is not a folder")
    current = role(root)
    if current is not None and current != new_role:
        raise DataRootError(f"data-root: {root} is marked {current}; change it by hand only if you mean to")
    config = shared_config()
    if new_role == "shared" and config and config.get("path") != str(root) \
            and _is_the_shared_one(Path(config["path"]), config):
        raise DataRootError(f"data-root: {config['path']} is already the shared data folder ({config_path()}); "
                            "there is only one")
    if current == new_role and (new_role == "trial" or _is_the_shared_one(root, config)):
        out(f"{root} is already marked {new_role}")
        return root / MARKER
    body = _marker(root) or {"role": new_role, "marked_at": datetime.now(UTC).isoformat(timespec="seconds")}
    if new_role == "shared":
        body.setdefault("root_id", uuid.uuid4().hex)
    if not execute:
        extra = f" and {config_path()}" if new_role == "shared" else ""
        out(f"would write {root / MARKER}{extra}: {json.dumps(body)}  (run again with --execute)")
        return root / MARKER
    (root / MARKER).write_text(json.dumps(body, indent=2) + "\n")
    if new_role == "shared":
        path = config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"path": str(root), "root_id": body["root_id"], "marked_at": body["marked_at"]},
                                   indent=2) + "\n")
    out(f"marked {root} as {new_role}")
    return root / MARKER
