"""One release manifest per snapshot, and a parity check that holds BigQuery and Hugging Face to it.

Issue #66. One gold build gives one ``release-manifest.json``:

* the snapshot dates, the FCC archives each was built from (name, SHA-256, download time) and the
  commit that transformed them;
* for every public table (silver and gold, ASR and ULS): the local file's SHA-256 and size, its row
  count, schema, snapshot date range, and a row fingerprint;
* where each table goes: every table to BigQuery, gold to Hugging Face except tables with no rows,
  which are left off the Hub with the reason (an empty Parquet config fails to load there).

Both publishers read it and refuse to run without it: ``bq-load`` and ``uls-bq-load --execute`` check
the files they would load against it, and ``release-stage`` checks the staged Hugging Face folder
against it and adds the manifest to that folder, so it ships with the dataset. ``parity`` then
compares both destinations with it and exits non-zero on any difference.

The row fingerprint is computed the same way in DuckDB (from the local file) and in BigQuery (from
the loaded table), so equal fingerprints mean the same rows, not only the same count. Each row is
rendered as text, column by column in file order: strings, integers, booleans and dates as text,
decimals as integers of their smallest unit, floats rounded to millionths, NULL as ``<null>``;
strings carry their length, so a ``|`` in a value cannot move a column boundary. Columns of other
types (timestamps; none today) are listed as ``unhashed`` in the manifest and not compared.
The MD5 of that text gives two numbers per row: its first 15 hex digits, XORed over the table, and its
first 8 hex digits, summed over the table (the sum catches duplicated rows, which XOR cancels).
Hugging Face holds the very files, so there the check is on each file's SHA-256, which the Hub
records for every stored file.
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from . import bigquery
from .acquire import sha256_file

MANIFEST_NAME = "release-manifest.json"
MANIFEST_VERSION = 1
DATASET_TITLE = "FCC Public Data: towers and microwave links"
HF_REPO = "davehk/fcc-wireless-towers-and-links"
HF_EMPTY_REASON = ("no rows while there is only one snapshot; an empty Parquet config fails to load on "
                   "the Hub. It stays in BigQuery with its schema.")
NULL_TOKEN = "<null>"
FLOAT_SCALE = 1_000_000  # floats are compared to the millionth
FLOAT_LIMIT = 1e12  # larger floats are rendered as "big" rather than overflow an INT64
FINGERPRINT_METHOD = (
    "Per row: each hashed column rendered as text in schema order (strings as '<length>:<value>'; "
    "integers, booleans and dates as text; decimals as integers of their smallest unit; floats rounded to millionths, or "
    "'nan', 'inf', '-inf', 'big'; NULL as '<null>'), joined with '|'. md5 of that text; xor60 is the "
    "XOR of its first 15 hex digits as integers over all rows, sum32 the sum of its first 8 hex digits."
)


class ReleaseError(RuntimeError):
    """The release manifest is missing or the data does not match it."""


# ---- what is in a release -------------------------------------------------------------------------


def _asr_tables():
    from .gold import GOLD_TABLES
    return ([("silver", t, "snapshot") for t in bigquery.SILVER_PER_SNAPSHOT]
            + [("silver", t, "table") for t in bigquery.SILVER_CUMULATIVE]
            + [("gold", t, "table") for t in GOLD_TABLES])


def _uls_tables():
    from .uls import bigquery as uls_bq
    from .uls.gold import GOLD_TABLES
    return ([("silver", t, "snapshot") for t in uls_bq.SILVER_PER_SNAPSHOT]
            + [("silver", t, "table") for t in uls_bq.SILVER_CUMULATIVE]
            + [("gold", t, "table") for t in GOLD_TABLES])


def table_specs(data_root: Path, asr_snapshot: str, uls_snapshot: str) -> list[dict]:
    """Every public table of the release with its local file (silver and gold; bronze stays private)."""
    root = Path(data_root)
    specs = []
    for family, base, snap, tables in (("asr", root, asr_snapshot, _asr_tables()),
                                       ("uls", root / "uls", uls_snapshot, _uls_tables())):
        for layer, table, scope in tables:
            path = base / layer / table / snap / "data.parquet" if scope == "snapshot" else \
                base / layer / f"{table}.parquet"
            specs.append({"name": table, "family": family, "layer": layer, "scope": scope,
                          "snapshot": snap, "path": path, "source": path.relative_to(root).as_posix()})
    return specs


# ---- fingerprints --------------------------------------------------------------------------------


def column_kind(t: pa.DataType) -> tuple[str, int]:
    """How a column is rendered for the fingerprint: (kind, decimal scale)."""
    if pa.types.is_string(t) or pa.types.is_large_string(t):
        return "string", 0
    if pa.types.is_integer(t) or pa.types.is_boolean(t) or pa.types.is_date(t):
        return "text", 0
    if pa.types.is_decimal(t):
        return "decimal", t.scale
    if pa.types.is_floating(t):
        return "float", 0
    return "unhashed", 0


def _expr(col: str, kind: str, scale: int, dialect: str) -> str:
    duck = dialect == "duckdb"
    c = f'"{col}"' if duck else f"`{col}`"
    s, i = ("VARCHAR", "BIGINT") if duck else ("STRING", "INT64")
    if kind == "string":  # length-prefixed, so a '|' inside a value cannot shift a column boundary
        return f"CASE WHEN {c} IS NULL THEN '{NULL_TOKEN}' ELSE CONCAT(CAST(LENGTH({c}) AS {s}), ':', {c}) END"
    if kind == "text":
        e = f"CAST({c} AS {s})"
    elif kind == "decimal":
        # Widen first: DuckDB keeps DECIMAL(18, s) for the product and would overflow.
        wide = f"CAST({c} AS DECIMAL(38, {scale}))" if duck else c
        e = f"CAST(CAST({wide} * {10 ** scale} AS {i}) AS {s})" if scale else f"CAST(CAST({c} AS {i}) AS {s})"
    else:  # float
        isnan, isinf, rnd = ("isnan", "isinf", "round") if duck else ("IS_NAN", "IS_INF", "ROUND")
        if duck:  # BigQuery holds every float as FLOAT64, so round in double precision here too
            c = f"CAST({c} AS DOUBLE)"
        e = (f"CASE WHEN {isnan}({c}) THEN 'nan' "
             f"WHEN {isinf}({c}) THEN CASE WHEN {c} > 0 THEN 'inf' ELSE '-inf' END "
             f"WHEN ABS({c}) >= {FLOAT_LIMIT:.0e} THEN 'big' "
             f"ELSE CAST(CAST({rnd}({c} * {FLOAT_SCALE}) AS {i}) AS {s}) END")
    return f"COALESCE({e}, '{NULL_TOKEN}')"


def fingerprint_sql(source: str, schema: list[dict], dialect: str, where: str = "") -> str:
    """One row: n_rows, xor60, sum32 over ``source`` (a DuckDB ``read_parquet`` call or a BigQuery table)."""
    cols = [f for f in schema if f["hash"] != "unhashed"]
    parts = [_expr(f["name"], f["hash"], f.get("scale", 0), dialect) for f in cols] or ["''"]
    if dialect == "duckdb":
        h = f"md5(concat_ws('|', {', '.join(parts)}))"
        x, sm = f"('0x' || substr(h, 1, 15))::BIGINT", f"('0x' || substr(h, 1, 8))::BIGINT"
        agg = f"count(*) AS n_rows, bit_xor({x}) AS xor60, sum({sm}) AS sum32"
    else:
        h = f"TO_HEX(MD5(ARRAY_TO_STRING([{', '.join(parts)}], '|')))"
        x = "CAST(CONCAT('0x', SUBSTR(h, 1, 15)) AS INT64)"
        sm = "CAST(CONCAT('0x', SUBSTR(h, 1, 8)) AS INT64)"
        agg = f"COUNT(*) AS n_rows, BIT_XOR({x}) AS xor60, SUM({sm}) AS sum32"
    return f"SELECT {agg} FROM (SELECT {h} AS h FROM {source}{(' WHERE ' + where) if where else ''})"


def _norm_fp(rows, xor60, sum32) -> dict:
    return {"rows": int(rows or 0), "xor60": int(xor60 or 0), "sum32": int(sum32 or 0)}


def file_entry(spec: dict) -> dict:
    """Manifest entry for one local Parquet file."""
    path = spec["path"]
    pf = pq.ParquetFile(path)
    schema = []
    for f in pf.schema_arrow:
        kind, scale = column_kind(f.type)
        entry = {"name": f.name, "type": str(f.type), "bq_type": _bq_type_or_none(f.type),
                 "nullable": f.nullable, "hash": kind}
        if kind == "decimal":
            entry["scale"] = scale
        schema.append(entry)
    con = duckdb.connect()
    src = f"read_parquet('{_sql_path(path)}')"
    fp = _norm_fp(*con.sql(fingerprint_sql(src, schema, "duckdb")).fetchone())
    smin = smax = None
    if "snapshot_date" in pf.schema_arrow.names:
        smin, smax = con.sql(f"SELECT min(snapshot_date), max(snapshot_date) FROM {src}").fetchone()
    con.close()
    out = {k: spec[k] for k in ("name", "family", "layer", "scope", "source")}
    if spec["scope"] == "snapshot":
        out["snapshot_date"] = spec["snapshot"]
    out |= {"sha256": sha256_file(path), "bytes": path.stat().st_size, "rows": pf.metadata.num_rows,
            "snapshot_date_min": _iso(smin), "snapshot_date_max": _iso(smax), "schema": schema,
            "fingerprint": fp}
    out["destinations"] = _destinations(out)
    return out


def absent_entry(spec: dict) -> dict:
    """A per-snapshot table with no file this snapshot: its BigQuery partition must be empty."""
    out = {k: spec[k] for k in ("name", "family", "layer", "scope", "source")}
    out |= {"snapshot_date": spec["snapshot"], "absent": True, "sha256": None, "bytes": 0, "rows": 0,
            "snapshot_date_min": None, "snapshot_date_max": None, "schema": [],
            "fingerprint": _norm_fp(0, 0, 0)}
    out["destinations"] = _destinations(out)
    return out


def _bq_type_or_none(t: pa.DataType) -> str | None:
    try:
        return bigquery.bq_type(t)
    except TypeError:
        return None


def _destinations(entry: dict) -> dict:
    dataset = bigquery.DATASETS[entry["layer"]]
    d = {"bigquery": {"table": f"{dataset}.{entry['name']}",
                      **({"partition": entry["snapshot_date"]} if entry["scope"] == "snapshot" else {})}}
    if entry["layer"] == "gold":
        d["huggingface"] = {"file": f"{entry['name']}.parquet"} if entry["rows"] else \
            {"omitted": True, "reason": HF_EMPTY_REASON}
    return d


def _sql_path(p: Path) -> str:
    return str(p).replace("'", "''")


def _iso(v) -> str | None:
    return v.isoformat() if hasattr(v, "isoformat") else (str(v) if v is not None else None)


# ---- writing and reading the manifest ------------------------------------------------------------


def manifest_path(data_root: Path, release: str) -> Path:
    return Path(data_root) / "release" / release / MANIFEST_NAME


def _sources(data_root: Path, family: str, snapshot: str) -> dict:
    root = Path(data_root) if family == "asr" else Path(data_root) / "uls"
    p = root / "raw" / snapshot / "manifest.json"
    if not p.exists():
        raise ReleaseError(f"no download manifest for the {family.upper()} snapshot {snapshot}: {p}")
    m = json.loads(p.read_text())
    keep = ("file", "sha256", "bytes", "retrieved_at", "last_modified", "url")
    return {"snapshot_date": m.get("snapshot_date"),
            "archives": {k: {f: v.get(f) for f in keep} for k, v in sorted(m.get("files", {}).items())}}


def _build_commits(data_root: Path, asr: str, uls: str) -> dict:
    """The commit each build report recorded, and whether the code had uncommitted changes
    (reports from before #66 record neither)."""
    out = {}
    for family, p in (("asr", Path(data_root) / "reports" / f"{asr}.json"),
                      ("uls", Path(data_root) / "uls" / "reports" / f"{uls}.json")):
        try:
            code = json.loads(p.read_text()).get("code") or {}
        except (OSError, ValueError):
            code = {}
        out[family] = {"commit": code.get("commit"), "dirty": code.get("dirty")}
    return out


def build_manifest(data_root: Path, asr_snapshot: str, uls_snapshot: str | None = None,
                   transform_commit: str | None = None, code: dict | None = None) -> dict:
    """The manifest for one release, from the local silver and gold files."""
    uls_snapshot = uls_snapshot or asr_snapshot
    specs = table_specs(data_root, asr_snapshot, uls_snapshot)
    # A per-snapshot silver table has no file when that record type is absent from the FCC files
    # that week (the loads skip it too); every cumulative and gold table must be there.
    if missing := [s["source"] for s in specs if not s["path"].exists() and s["scope"] != "snapshot"]:
        raise ReleaseError("missing tables, run the builds first:\n  " + "\n  ".join(missing))
    tables = [file_entry(s) if s["path"].exists() else absent_entry(s) for s in specs]
    for t in tables:
        if t["scope"] == "snapshot" and t["rows"] and \
                (t["snapshot_date_min"], t["snapshot_date_max"]) != (t["snapshot_date"],) * 2:
            raise ReleaseError(f"{t['source']} holds snapshot dates {t['snapshot_date_min']} to "
                               f"{t['snapshot_date_max']}, not only {t['snapshot_date']}")
    built = _build_commits(data_root, asr_snapshot, uls_snapshot)
    a, u = built["asr"], built["uls"]
    if transform_commit is None and a["commit"] and a["commit"] == u["commit"] and not (a["dirty"] or u["dirty"]):
        transform_commit = a["commit"]
    return {
        "manifest_version": MANIFEST_VERSION,
        "dataset": DATASET_TITLE,
        "release": asr_snapshot,
        "snapshots": {"asr": asr_snapshot, "uls": uls_snapshot},
        "sources": {"asr": _sources(data_root, "asr", asr_snapshot),
                    "uls": _sources(data_root, "uls", uls_snapshot)},
        "code": {"transform_commit": transform_commit, "build_reports": built, "manifest_written_by": code},
        "licence": "CC BY 4.0",
        "fingerprint_method": FINGERPRINT_METHOD,
        "tables": tables,
    }


def dumps(manifest: dict) -> str:
    return json.dumps(manifest, indent=2, sort_keys=True) + "\n"


def write_manifest(data_root: Path, manifest: dict, force: bool = False) -> Path:
    p = manifest_path(data_root, manifest["release"])
    if p.exists() and not force:
        old = json.loads(p.read_text())
        if _content(old) != _content(manifest):
            raise ReleaseError(f"{p} exists and differs from this build; pass --force to replace it "
                               "(then reload BigQuery and restage Hugging Face from the new one)")
        return p
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(dumps(manifest))
    tmp.replace(p)
    return p


def _content(m: dict) -> dict:
    """The manifest without who wrote it, to tell a rewrite of the same build from a new build."""
    m = json.loads(json.dumps(m))
    m.get("code", {}).pop("manifest_written_by", None)
    return m


def read_manifest(data_root: Path, release: str) -> tuple[dict, str]:
    """The manifest and the SHA-256 of its bytes, which names the release everywhere it is published."""
    p = manifest_path(data_root, release)
    if not p.exists():
        raise ReleaseError(f"no release manifest at {p}; write it with `fccasr --data <data> release {release}`")
    raw = p.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def find_release(data_root: Path, family: str, snapshot: str) -> str:
    """The release whose ASR (or ULS) snapshot is ``snapshot``."""
    if family == "asr":
        return snapshot
    for p in sorted((Path(data_root) / "release").glob(f"*/{MANIFEST_NAME}"), reverse=True):
        if json.loads(p.read_text()).get("snapshots", {}).get("uls") == snapshot:
            return p.parent.name
    raise ReleaseError(f"no release manifest under {Path(data_root) / 'release'} has the ULS snapshot {snapshot}; "
                       f"write it with `fccasr --data <data> release <ASR snapshot> --uls-snapshot {snapshot}`")


def summary(manifest: dict, sha: str) -> list[str]:
    t = manifest["tables"]
    gold = [x for x in t if x["layer"] == "gold"]
    omitted = [x["name"] for x in gold if x["destinations"].get("huggingface", {}).get("omitted")]
    c = manifest["code"]
    lines = [f"release {manifest['release']} (ASR {manifest['snapshots']['asr']}, ULS {manifest['snapshots']['uls']})",
             f"manifest sha256 {sha}",
             "transform commit " + (c["transform_commit"] or _no_commit(c["build_reports"])),
             f"{len(t)} tables, {sum(x['rows'] for x in t):,} rows: "
             f"{len(gold)} gold ({sum(x['rows'] for x in gold):,} rows), {len(t) - len(gold)} silver"]
    if omitted:
        lines.append("left off Hugging Face (no rows): " + ", ".join(omitted))
    return lines


def _no_commit(built: dict) -> str:
    a, u = built.get("asr") or {}, built.get("uls") or {}
    if a.get("dirty") or u.get("dirty"):
        return "not stated: a build ran with uncommitted changes; commit, rebuild, and write the release again"
    if a.get("commit") or u.get("commit"):
        return (f"not one commit: ASR built at {a.get('commit') or 'unrecorded'}, "
                f"ULS at {u.get('commit') or 'unrecorded'} (pass --transform-commit to state it)")
    return "not recorded (the builds predate #66; pass --transform-commit)"


# ---- local checks: the files a publisher is about to send ----------------------------------------


def check_local(data_root: Path, manifest: dict, family: str | None = None,
                layers=("silver", "gold"), hashes: bool = True) -> list[str]:
    """Problems with the local files against the manifest (missing, or a different SHA-256).
    ``hashes=False`` compares sizes only, which keeps a dry run light."""
    problems = []
    for t in manifest["tables"]:
        if (family and t["family"] != family) or t["layer"] not in layers:
            continue
        p = Path(data_root) / t["source"]
        if t.get("absent"):
            if p.exists():
                problems.append(f"{t['source']}: exists now, but the manifest has no such file")
        elif not p.exists():
            problems.append(f"{t['source']}: missing")
        elif p.stat().st_size != t["bytes"] or (hashes and sha256_file(p) != t["sha256"]):
            problems.append(f"{t['source']}: changed since the manifest was written")
    return problems


def require_loadable(data_root: Path, family: str, snapshot: date, layers, hashes: bool = True) -> str:
    """Raise unless the release manifest for this snapshot matches the silver and gold files to load.

    Returns a one-line status. Bronze is private and not part of the release, so a bronze-only load
    needs no manifest.
    """
    public = tuple(l for l in layers if l in ("silver", "gold"))
    if not public:
        return "release check: bronze only, not part of the public release"
    release = find_release(data_root, family, snapshot.isoformat())
    manifest, sha = read_manifest(data_root, release)
    if problems := check_local(data_root, manifest, family, public, hashes=hashes):
        raise ReleaseError(f"files differ from the release manifest {release}:\n  " + "\n  ".join(problems)
                           + "\nrewrite it with `release --force` if this is a new build")
    how = "match" if hashes else "match by size (hashes are checked with --execute)"
    return f"release check: {family.upper()} {', '.join(public)} {how} release {release} (manifest sha256 {sha[:12]})"


# ---- Hugging Face staging ------------------------------------------------------------------------


def check_stage(stage: Path, manifest: dict) -> list[str]:
    """Problems with a staged Hugging Face folder: every gold table the Hub gets, byte for byte, and
    nothing else. Files are matched by name wherever they sit, so the folder layout is the stager's."""
    stage = Path(stage)
    staged = {}
    for p in stage.rglob("*.parquet"):
        staged.setdefault(p.name, []).append(p)
    problems = []
    expected, omitted = set(), set()
    for t in manifest["tables"]:
        hf = t["destinations"].get("huggingface")
        if hf is None:
            continue
        name = f"{t['name']}.parquet"
        found = staged.get(name, [])
        if hf.get("omitted"):
            omitted.add(name)
            if found:
                problems.append(f"{name}: staged, but the manifest leaves it off the Hub ({hf['reason']})")
            continue
        expected.add(name)
        if not found:
            problems.append(f"{name}: not staged")
        elif len(found) > 1:
            problems.append(f"{name}: staged {len(found)} times")
        elif sha256_file(found[0]) != t["sha256"]:
            problems.append(f"{name}: differs from the manifest")
    for name, paths in sorted(staged.items()):
        if name not in expected and name not in omitted:
            problems.append(f"{paths[0].relative_to(stage)}: staged but not in the release")
    return problems


def stage(stage_dir: Path, data_root: Path, release: str) -> tuple[Path, str]:
    """Check the staged folder and copy the manifest into it, so it ships with the dataset."""
    manifest, sha = read_manifest(data_root, release)
    if problems := check_stage(stage_dir, manifest):
        raise ReleaseError(f"{stage_dir} does not match release {release}:\n  " + "\n  ".join(problems))
    dest = Path(stage_dir) / MANIFEST_NAME
    shutil.copyfile(manifest_path(data_root, release), dest)
    return dest, sha


# ---- BigQuery ------------------------------------------------------------------------------------


class BQ:
    """The ``bq`` CLI, already authenticated on the machine. Tests pass a fake with the same methods."""

    def __init__(self, project: str = bigquery.DEFAULT_PROJECT, bq: str = "bq"):
        self.project, self.bq = project, bq

    def query(self, sql: str) -> list[dict]:
        # The SQL goes on stdin: a fingerprint query over a dataset can pass the 128 KB limit on one
        # command-line argument.
        cmd = [self.bq, f"--project_id={self.project}", f"--location={bigquery.LOCATION}", "query",
               "--use_legacy_sql=false", "--nouse_cache", "--format=json", "--max_rows=100000"]
        r = subprocess.run(cmd, input=sql, capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"{shlex.join(cmd)} failed: {(r.stderr or r.stdout).strip()[:2000]}")
        return json.loads(r.stdout or "[]")

    def show(self, dataset: str) -> dict | None:
        cmd = [self.bq, f"--project_id={self.project}", "show", "--format=json", f"{self.project}:{dataset}"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            if "Not found" in (r.stdout + r.stderr):
                return None
            raise RuntimeError(f"{shlex.join(cmd)} failed: {(r.stderr or r.stdout).strip()}")
        return json.loads(r.stdout)


def _base_type(t: str | None) -> str | None:
    return t.split("(")[0].strip().upper() if t else t


def _bq_table_sql(project: str, entry: dict) -> tuple[str, str]:
    dest = entry["destinations"]["bigquery"]
    where = f"snapshot_date = DATE '{dest['partition']}'" if "partition" in dest else ""
    return f"`{project}.{dest['table']}`", where


def bigquery_problems(manifest: dict, sha: str, client, project: str = bigquery.DEFAULT_PROJECT,
                      expect_public: bool = False) -> tuple[list[str], list[str]]:
    """(problems, notes) for BigQuery against the manifest: tables, schema, rows and fingerprints;
    no partition expiration; the release marker in the gold and silver dataset descriptions; and
    access (bronze and the legacy fcc_asr* datasets never public; gold and silver public when
    ``expect_public``)."""
    problems, notes = [], []
    by_dataset: dict[str, list[dict]] = {}
    for t in manifest["tables"]:
        by_dataset.setdefault(t["destinations"]["bigquery"]["table"].split(".")[0], []).append(t)

    for dataset, entries in sorted(by_dataset.items()):
        cols = client.query(f"SELECT table_name, column_name, data_type FROM "
                            f"`{project}.{dataset}.INFORMATION_SCHEMA.COLUMNS`")
        live: dict[str, dict[str, str]] = {}
        for r in cols:
            live.setdefault(r["table_name"], {})[r["column_name"]] = r["data_type"]
        selects = []
        for e in entries:
            have = live.get(e["name"])
            if have is None and e.get("absent"):
                continue  # nothing loaded and nothing to load
            if have is None:
                problems.append(f"{dataset}.{e['name']}: missing in BigQuery")
                continue
            bad = [f"{f['name']} ({f['bq_type']} here, {have.get(f['name'], 'absent')} there)"
                   for f in e["schema"] if _base_type(have.get(f["name"])) != _base_type(f["bq_type"])]
            if bad:
                problems.append(f"{dataset}.{e['name']}: schema differs: " + "; ".join(bad))
                continue
            src, where = _bq_table_sql(project, e)
            selects.append(f"SELECT '{e['name']}' AS t, * FROM ({fingerprint_sql(src, e['schema'], 'bigquery', where)})")
        if selects:
            got = {r["t"]: _norm_fp(r.get("n_rows"), r.get("xor60"), r.get("sum32"))
                   for r in client.query("\nUNION ALL\n".join(selects))}
            for e in entries:
                if e["name"] in got and got[e["name"]] != e["fingerprint"]:
                    g, w = got[e["name"]], e["fingerprint"]
                    what = f"{g['rows']:,} rows, manifest {w['rows']:,}" if g["rows"] != w["rows"] else \
                        "same row count, different rows"
                    hint = ""
                    if e.get("absent"):
                        part = e["snapshot_date"].replace("-", "")
                        hint = (f"; no local file this snapshot, so remove the stale partition: "
                                f"bq rm -t '{project}:{dataset}.{e['name']}${part}'")
                    problems.append(f"{dataset}.{e['name']}"
                                    f"{' partition ' + e['snapshot_date'] if e['scope'] == 'snapshot' else ''}: {what}{hint}")
    for layer, dataset in bigquery.DATASETS.items():
        rows = client.query(f"SELECT table_name, option_value FROM `{project}.{dataset}.INFORMATION_SCHEMA.TABLE_OPTIONS` "
                            "WHERE option_name = 'partition_expiration_days'")
        for r in rows:
            problems.append(f"{dataset}.{r['table_name']}: partition expiration {r['option_value']} days (must be none)")

    public_members = {"allAuthenticatedUsers", "allUsers"}

    def is_public(info: dict) -> bool:
        return any(a.get("specialGroup") in public_members or a.get("iamMember") in public_members
                   for a in info.get("access", []))

    for layer, dataset in bigquery.DATASETS.items():
        info = client.show(dataset)
        if info is None:
            problems.append(f"{dataset}: dataset missing")
            continue
        if info.get("defaultPartitionExpirationMs"):
            problems.append(f"{dataset}: default partition expiration set (must be none)")
        if layer == "bronze":
            if is_public(info):
                problems.append(f"{dataset}: bronze is publicly readable (must never be)")
            continue
        if f"sha256 {sha}" not in (info.get("description") or ""):
            problems.append(f"{dataset}: description does not name this release's manifest; "
                            f"run `fccasr --data <data> release-mark {manifest['release']} --execute`")
        if expect_public and not is_public(info):
            problems.append(f"{dataset}: not readable by allAuthenticatedUsers")
        elif not expect_public:
            notes.append(f"{dataset}: {'public' if is_public(info) else 'private'}")
    for dataset in bigquery.LEGACY_DATASETS.values():
        info = client.show(dataset)
        if info is not None and is_public(info):
            problems.append(f"{dataset}: legacy dataset is still publicly readable, a stale second copy")
    return problems, notes


def release_marker(release: str, sha: str) -> str:
    return f" Release {release}: release-manifest.json sha256 {sha}."


def mark_commands(release: str, sha: str, project: str = bigquery.DEFAULT_PROJECT) -> list[list[str]]:
    """``bq update`` that sets the silver and gold descriptions with the release's manifest hash."""
    return [["bq", "update", "--description",
             bigquery.DATASET_DESCRIPTIONS[layer] + release_marker(release, sha),
             f"{project}:{bigquery.DATASETS[layer]}"] for layer in bigquery.PUBLIC_LAYERS]


# ---- Hugging Face --------------------------------------------------------------------------------


class Hub:
    """The Hugging Face Hub HTTP API, read only. The token comes from HF_TOKEN or the file that
    ``hf auth login`` writes, and is sent only to huggingface.co."""

    base = "https://huggingface.co"

    def __init__(self, token: str | None = None):
        self.token = token or os.environ.get("HF_TOKEN") or _saved_token()

    def _get(self, url: str) -> tuple[bytes, str]:
        req = urllib.request.Request(url)
        if self.token:  # not carried to the storage host a file download redirects to
            req.add_unredirected_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310 - fixed https host
            return r.read(), r.headers.get("Link", "")

    def tree(self, repo: str, revision: str) -> list[dict]:
        """Every file at the revision, following the listing's pages (``Link: <...>; rel="next"``).
        Each LFS file carries ``lfs.oid``, its SHA-256."""
        rev = urllib.parse.quote(revision, safe="")
        url, out = f"{self.base}/api/datasets/{repo}/tree/{rev}?recursive=true", []
        while url:
            body, link = self._get(url)
            out += json.loads(body)
            nxt = [p.split(";")[0].strip(" <>") for p in link.split(",") if 'rel="next"' in p]
            url = nxt[0] if nxt and nxt[0].startswith(self.base + "/") else None
        return [e for e in out if e.get("type") == "file"]

    def download(self, repo: str, revision: str, path: str) -> bytes:
        rev = urllib.parse.quote(revision, safe="")
        return self._get(f"{self.base}/datasets/{repo}/resolve/{rev}/{urllib.parse.quote(path)}")[0]


def _saved_token() -> str | None:
    home = Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface")
    p = home / "token"
    return p.read_text().strip() if p.exists() else None


def _lfs_sha(entry: dict) -> str | None:
    lfs = entry.get("lfs") or {}
    return lfs.get("oid") or lfs.get("sha256")


def hub_problems(manifest: dict, sha: str, hub, repo: str, revision: str) -> list[str]:
    """Problems with the Hub revision against the manifest: the manifest itself, byte for byte;
    every gold table it lists, by the SHA-256 the Hub stores; omitted tables absent; no other Parquet."""
    try:
        return _hub_problems(manifest, sha, hub, repo, revision)
    except urllib.error.HTTPError as exc:
        return [f"{repo}@{revision}: HTTP {exc.code} from the Hub ({exc.url}); for a private repo set HF_TOKEN "
                "or run `hf auth login`"]
    except urllib.error.URLError as exc:
        return [f"{repo}@{revision}: cannot reach the Hub ({exc.reason})"]


def _hub_problems(manifest: dict, sha: str, hub, repo: str, revision: str) -> list[str]:
    files = hub.tree(repo, revision)
    by_name: dict[str, list[dict]] = {}
    for f in files:
        by_name.setdefault(f["path"].rsplit("/", 1)[-1], []).append(f)
    problems = []
    if MANIFEST_NAME not in {f["path"] for f in files}:
        problems.append(f"{MANIFEST_NAME}: not at the top of {repo}@{revision}")
    elif hashlib.sha256(hub.download(repo, revision, MANIFEST_NAME)).hexdigest() != sha:
        problems.append(f"{MANIFEST_NAME} on the Hub is a different release")
    listed = set()
    for t in manifest["tables"]:
        hf = t["destinations"].get("huggingface")
        if hf is None:
            continue
        name = f"{t['name']}.parquet"
        listed.add(name)
        found = by_name.get(name, [])
        if hf.get("omitted"):
            if found:
                problems.append(f"{name}: on the Hub, but the manifest leaves it off")
            continue
        if len(found) != 1:
            problems.append(f"{name}: {'missing' if not found else f'{len(found)} copies'} on the Hub")
            continue
        f = found[0]
        remote = _lfs_sha(f) or hashlib.sha256(hub.download(repo, revision, f["path"])).hexdigest()
        if remote != t["sha256"]:
            problems.append(f"{f['path']}: differs from the manifest")
    for name, fs in sorted(by_name.items()):
        if name.endswith(".parquet") and name not in listed:
            problems.append(f"{fs[0]['path']}: on the Hub but not in the release")
    return problems


# ---- parity --------------------------------------------------------------------------------------


def parity(data_root: Path, release: str, *, bq_client=None, hub=None, project: str = bigquery.DEFAULT_PROJECT,
           hf_repo: str | None = HF_REPO, hf_revision: str = "main", expect_public: bool = False,
           local: bool = True) -> tuple[list[str], list[str]]:
    """(problems, report lines) for the release in every destination asked for."""
    manifest, sha = read_manifest(data_root, release)
    report = summary(manifest, sha)
    problems: list[str] = []
    sections = []
    if local:
        sections.append(("local files", [f"local: {p}" for p in check_local(data_root, manifest)], []))
    if bq_client is not None:
        p, notes = bigquery_problems(manifest, sha, bq_client, project, expect_public)
        sections.append((f"BigQuery {project}", [f"bigquery: {x}" for x in p], notes))
    if hub is not None and hf_repo:
        sections.append((f"Hugging Face {hf_repo}@{hf_revision}",
                         [f"huggingface: {x}" for x in hub_problems(manifest, sha, hub, hf_repo, hf_revision)], []))
    for name, p, notes in sections:
        report.append(f"{name}: {'OK' if not p else f'{len(p)} problem(s)'}" +
                      (f" ({'; '.join(notes)})" if notes else ""))
        problems += p
    return problems, report


def build_code() -> dict | None:
    """The commit of this checkout, recorded in build reports and by whoever writes the manifest."""
    from .render.version import code_info
    experiment = Path(__file__).resolve().parents[2]
    info = code_info(experiment.parents[1], experiment)
    if info is not None:
        info["at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    return info
