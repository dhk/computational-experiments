"""Release notes for the people who use the data: ``CHANGELOG.md``, one entry per published snapshot.

Each entry has two parts.

* Words a person writes: what changed and why, fixes, known issues, and anything that breaks a query.
* A block between ``<!-- generated -->`` markers that nobody types. ``ndcx release-notes <date>`` builds it
  from what the pipeline already records, so the numbers come from the same place every week:

  - the weekly change report's headline counts for the snapshot (``changes.summary``);
  - the gold row counts in the snapshot's build report (``reports/<date>.json``), where the build kept them;
  - the published table definitions (``bigquery/schemas``, silver and gold) at the commit the previous
    entry was built from, against the ones in this checkout. Each entry records its commit, so the
    definitions are compared once per release and only the difference is written down.

``ndcx changelog-check`` needs no data folder and runs in CI: a pull request that changes a published
table's definition must change CHANGELOG.md too, and with ``--snapshot`` an entry must exist for that
snapshot, with its generated block and nothing left to fill in.
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import date
from pathlib import Path

from . import changes

HERE = Path(__file__).resolve().parents[2]  # experiments/002-ndc-drug-crosswalk
CHANGELOG = HERE / "CHANGELOG.md"
SCHEMA_DIR = "bigquery/schemas"
PUBLIC_LAYERS = ("silver", "gold")  # bronze is private
UNRELEASED = "## Unreleased"
TODO = "TODO"

# Files whose change alters what a published table holds or how it is described. A pull request
# that touches one must touch CHANGELOG.md, or carry the "no changelog" label (see changelog-check).
DEFINITION_PATHS = (
    "bigquery/schemas/silver.json", "bigquery/schemas/gold.json",
    "bigquery/ddl/silver.sql", "bigquery/ddl/gold.sql", "bigquery/ddl/gold_views.sql",
)

_ENTRY = re.compile(r"^## Snapshot (\d{4}-\d{2}-\d{2})\s*$", re.M)
_META = re.compile(r"<!-- release: snapshot=(\S+) code=(\S+) -->")
_BLOCK = re.compile(r"<!-- generated:begin snapshot=(\S+) -->\n.*?<!-- generated:end -->", re.S)

# Singular and plural words for each headline count, in the change report's own order.
_LABELS = {
    "new_products": ("new product", "new products"), "new_packages": ("new package", "new packages"),
    "no_longer_listed_products": ("product no longer listed", "products no longer listed"),
    "no_longer_listed_packages": ("package no longer listed", "packages no longer listed"),
    "returned_products": ("product listed again", "products listed again"),
    "changed_products": ("product changed", "products changed"),
    "changed_packages": ("package changed", "packages changed"),
    "filled_in_products": ("product with fields filled in", "products with fields filled in"),
    "filled_in_packages": ("package with fields filled in", "packages with fields filled in"),
    "labelers_renamed": ("labeler renamed", "labelers renamed"),
    "class_changes": ("pharmacologic class link added or removed", "pharmacologic class links added or removed"),
    "rxnorm_changes": ("NDC to RxCUI link added or removed", "NDC to RxCUI links added or removed"),
    "nadac_rises": ("NADAC price rise", "NADAC price rises"), "nadac_falls": ("NADAC price fall", "NADAC price falls"),
    "nadac_first_prices": ("package with a first NADAC price", "packages with a first NADAC price"),
    "nadac_prices_gone": ("package no longer priced by NADAC", "packages no longer priced by NADAC"),
    "medicaid_quarters": ("Medicaid utilization quarter loaded", "Medicaid utilization quarters loaded"),
    "condition_links_added": ("ingredient and condition link added", "ingredient and condition links added"),
    "condition_links_removed": ("ingredient and condition link removed", "ingredient and condition links removed"),
    "condition_links_renamed": ("ingredient and condition link renamed", "ingredient and condition links renamed"),
}
_BASELINE_LABELS = {"nadac_prices": ("package with a NADAC price", "packages with a NADAC price"),
                    "condition_links": ("ingredient and condition link", "ingredient and condition links")}
assert set(_LABELS) == set(changes.COUNT_KEYS)
assert set(_BASELINE_LABELS) == set(changes.BASELINE_DEFINITIONS)


class ChangelogError(Exception):
    pass


# --- definitions -----------------------------------------------------------------------------------

def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(HERE), *args], check=True, capture_output=True, text=True).stdout


def definitions_at(ref: str | None) -> dict[str, dict]:
    """``{layer: {table: {column: (type, mode)}}}`` for the public layers, at a git ref or in this checkout."""
    out = {}
    for layer in PUBLIC_LAYERS:
        rel = f"{SCHEMA_DIR}/{layer}.json"
        if ref is None:
            text = (HERE / rel).read_text()
        else:
            prefix = _git("rev-parse", "--show-prefix").strip()
            try:
                text = _git("show", f"{ref}:{prefix}{rel}")
            except subprocess.CalledProcessError as e:
                raise ChangelogError(f"cannot read {rel} at {ref}: {e.stderr.strip()}") from e
        out[layer] = {t: {f["name"]: (f["type"], f.get("mode", "NULLABLE")) for f in spec["fields"]}
                      for t, spec in json.loads(text).items()}
    return out


def definition_delta(before: dict | None, after: dict) -> dict:
    """What a user's query would notice between two sets of definitions. ``before=None`` is the first release."""
    if before is None:
        return {"first_release": {layer: sorted(tables) for layer, tables in after.items()}}
    d = {"tables_added": [], "tables_removed": [], "columns_added": [], "columns_removed": [], "columns_retyped": []}
    for layer in PUBLIC_LAYERS:
        old, new = before.get(layer, {}), after.get(layer, {})
        d["tables_added"] += [f"{layer}.{t}" for t in sorted(new.keys() - old.keys())]
        d["tables_removed"] += [f"{layer}.{t}" for t in sorted(old.keys() - new.keys())]
        for t in sorted(old.keys() & new.keys()):
            o, n = old[t], new[t]
            d["columns_added"] += [f"{layer}.{t}.{c} ({n[c][0]})" for c in n if c not in o]
            d["columns_removed"] += [f"{layer}.{t}.{c}" for c in o if c not in n]
            d["columns_retyped"] += [f"{layer}.{t}.{c} ({'/'.join(o[c])} to {'/'.join(n[c])})"
                                     for c in o if c in n and o[c] != n[c]]
    return d


def breaking(delta: dict) -> bool:
    """Removing a table or a column, or changing a column's type or mode, can break someone's query."""
    return bool(delta.get("tables_removed") or delta.get("columns_removed") or delta.get("columns_retyped"))


# --- the generated block ---------------------------------------------------------------------------

def _n(v: int) -> str:
    return f"{v:,}"


def _count(v: int, words: tuple[str, str]) -> str:
    return f"{_n(v)} {words[0] if v == 1 else words[1]}"


def render_block(snapshot: date, previous: date | None, counts: dict | None, baseline: dict | None,
                 gold_rows: dict | None, gold_changes: dict | None, delta: dict, since: str | None) -> str:
    """The generated part of an entry. Pure: every number is passed in, so a past entry can be rebuilt."""
    lines = [f"<!-- generated:begin snapshot={snapshot.isoformat()} -->",
             "Made by `ndcx release-notes`; change the words above it, not this block.", ""]
    if previous is None:
        lines.append("**Data:** first snapshot. Everything in it is the baseline, so nothing is counted as a change.")
    elif counts is None:
        lines.append(f"**Data compared with {previous.isoformat()}:** not counted.")
    else:
        shown = [f"- {_count(v, _LABELS[k])}" for k, v in counts.items() if v]
        lines.append(f"**Data compared with {previous.isoformat()}:**" + ("" if shown else " no changes counted."))
        lines += shown
    if baseline:
        lines += ["", "**Starting counts** (first load of a source, so not counted as changes above):"]
        lines += [f"- {_count(v, _BASELINE_LABELS[k])}" for k, v in sorted(baseline.items())]
    if gold_rows:
        empty = sorted(t for t, v in gold_rows.items() if not v)
        if empty:
            lines += ["", "**Empty gold tables:** " + ", ".join(f"`{t}`" for t in empty)
                      + ". Say why above before this snapshot is loaded."]
    moved = {t: c for t, c in (gold_changes or {}).items() if c.get("before") != c.get("after")}
    if moved:
        lines += ["", "**Gold tables whose row count changed since the build before** (history tables count "
                  "every version of a row):", "", "| Table | Before | After |", "|---|---:|---:|"]
        lines += [f"| `{t}` | {_n(c['before']) if c.get('before') is not None else 'new'} | "
                  f"{_n(c['after']) if c.get('after') is not None else 'removed'} |"
                  for t, c in sorted(moved.items())]
    lines.append("")
    if "first_release" in delta:
        fr = delta["first_release"]
        lines.append("**Tables:** first release: " + ", ".join(f"{len(v)} {k}" for k, v in fr.items()) + ".")
    else:
        head = f"**Table definitions since `{since}`:**" if since else "**Table definitions:**"
        parts = [("New tables", "tables_added"), ("New columns", "columns_added"),
                 ("Removed tables (breaking)", "tables_removed"), ("Removed columns (breaking)", "columns_removed"),
                 ("Changed column types (breaking)", "columns_retyped")]
        shown = [f"- {label}: " + ", ".join(f"`{x}`" for x in delta[key]) for label, key in parts if delta[key]]
        lines.append(head + ("" if shown else " no change."))
        lines += shown
    lines.append("<!-- generated:end -->")
    return "\n".join(lines)


def block_for(data_root: Path, snapshot: date, since: str | None) -> str:
    """Build the block for one snapshot from the data folder (read only) and the table definitions."""
    from .site import title_for
    gold = data_root / "gold"
    con, have = changes._con(gold)
    try:
        snaps = changes.snapshots(con, upto=snapshot)
        if snapshot not in snaps:
            raise ChangelogError(f"{snapshot} is not a snapshot in {gold}; it has {[s.isoformat() for s in snaps]}")
        previous = snaps[-2] if len(snaps) > 1 else None
        counts = baseline = None
        if previous is not None:
            # Not changes.summary: it stops at the newest snapshot with FDA package files (the site's
            # cut-off), and a snapshot that only brought Medicaid or MED-RT files needs its entry too.
            w = changes.week(con, have, changes._Lookup(con, set(), title_for), snaps[0], previous, snapshot)
            counts, baseline = w["counts"], w["baseline"]
    finally:
        con.close()
    report_path = data_root / "reports" / f"{snapshot.isoformat()}.json"
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    after = definitions_at(None)
    delta = definition_delta(definitions_at(since) if since else None, after)
    return render_block(snapshot, previous, counts, baseline, report.get("gold"), report.get("gold_changes"),
                        delta, since)


# --- CHANGELOG.md ----------------------------------------------------------------------------------

def entries(text: str) -> dict[str, dict]:
    """``{snapshot: {"code": ref or None, "body": text}}`` for each ``## Snapshot`` entry, newest first."""
    heads = list(_ENTRY.finditer(text))
    out = {}
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        body = text[m.start():end]
        next_h2 = re.search(r"^## (?!Snapshot)", body[3:], re.M)  # e.g. a trailing "## About" section
        if next_h2:
            body = body[:next_h2.start() + 3]
        meta = _META.search(body)
        out[m.group(1)] = {"code": meta.group(2) if meta else None, "body": body}
    return out


def previous_code(text: str, snapshot: date) -> str | None:
    """The commit the newest entry before ``snapshot`` was built from: what the definitions are compared with."""
    older = [(s, e["code"]) for s, e in entries(text).items() if s < snapshot.isoformat() and e["code"]]
    return max(older)[1].split("+")[0] if older else None  # "+dirty" marks a checkout with local changes


def write_entry(text: str, snapshot: date, block: str, code: str) -> str:
    """Put ``block`` into the entry for ``snapshot``, adding the entry if there is none.

    A new entry goes just below Unreleased, with the Unreleased notes moved into it as its words, so
    what was written while the work was under way becomes the release's notes. The words of an
    existing entry are never changed; only its block and its commit line are.
    """
    s = snapshot.isoformat()
    meta = f"<!-- release: snapshot={s} code={code} -->"
    found = entries(text).get(s)
    if found:
        body = found["body"]
        new = _META.sub(meta, body) if _META.search(body) else body.replace("\n", f"\n{meta}\n", 1)
        new = _BLOCK.sub(lambda _: block, new) if _BLOCK.search(new) else new.rstrip("\n") + f"\n\n{block}\n\n"
        return text.replace(body, new, 1)
    if UNRELEASED not in text:
        raise ChangelogError(f"CHANGELOG.md has no '{UNRELEASED}' heading")
    start = text.index(UNRELEASED) + len(UNRELEASED)
    m = re.search(r"^## ", text[start:], re.M)
    end = start + m.start() if m else len(text)
    notes = text[start:end].strip("\n")
    words = notes if notes.strip() else f"{TODO}: say what changed for people who use the data."
    entry = f"## Snapshot {s}\n{meta}\n\n{words}\n\n{block}\n\n"
    return text[:start] + "\n\n" + entry + text[end:]


def problems(text: str, snapshot: date | None = None) -> list[str]:
    """What is wrong with CHANGELOG.md; with ``snapshot``, also whether that snapshot is ready to release."""
    out = []
    if UNRELEASED not in text:
        out.append(f"no '{UNRELEASED}' heading")
    es = entries(text)
    order = list(es)
    if order != sorted(order, reverse=True):
        out.append("entries are not newest first")
    for s, e in es.items():
        blocks = _BLOCK.findall(e["body"])
        if blocks and blocks != [s]:
            out.append(f"entry {s} holds a generated block for {', '.join(blocks)}")
    if snapshot is not None:
        e = es.get(snapshot.isoformat())
        if e is None:
            out.append(f"no entry for snapshot {snapshot}: run `ndcx release-notes {snapshot} --write` and "
                       "say what changed")
        else:
            if not _BLOCK.search(e["body"]):
                out.append(f"entry {snapshot} has no generated block: run `ndcx release-notes {snapshot} --write`")
            if TODO in e["body"]:
                out.append(f"entry {snapshot} still says {TODO}")
            if "Empty gold tables:" in e["body"] and "empty" not in _words(e["body"]).lower():
                out.append(f"entry {snapshot} has empty gold tables and its words don't say why")
    return out


def _words(body: str) -> str:
    """An entry without its generated block."""
    return _BLOCK.sub("", body)


def changed_files(base: str) -> list[str]:
    """Files under this experiment changed between ``base`` and HEAD, relative to the experiment folder."""
    prefix = _git("rev-parse", "--show-prefix").strip()
    names = _git("diff", "--name-only", f"{base}...HEAD", "--", ".").split()
    return [n[len(prefix):] if n.startswith(prefix) else n for n in names]


def missing_entry(changed: list[str]) -> list[str]:
    """Definition files changed without CHANGELOG.md."""
    hit = [p for p in changed if p in DEFINITION_PATHS]
    return [] if not hit or "CHANGELOG.md" in changed else hit
