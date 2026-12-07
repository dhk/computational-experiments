"""Release manifest and parity check (#66), on the synthetic ASR and ULS samples.

BigQuery is stood in for by DuckDB: the fake client loads the same files, rewrites the BigQuery
fingerprint SQL into DuckDB's spelling and runs it, so these tests check that the BigQuery query
reads the same columns, in the same order, with the same NULL and type handling as the local one.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import date
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from fccasr import bigquery, cli, release
from fccasr import pipeline as asr_pipeline
from fccasr import sample as asr_sample
from fccasr.uls import pipeline as uls_pipeline
from fccasr.uls import sample as uls_sample

SNAP = "2026-11-29"
PROJECT = bigquery.DEFAULT_PROJECT


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    r = tmp_path_factory.mktemp("release") / "data"
    asr_sample.write_sample(r / "raw")
    asr_pipeline.rebuild(r)
    uls_sample.write_sample(uls_pipeline.paths(r)["raw"])
    uls_pipeline.rebuild(r)
    return r


@pytest.fixture
def data(built, tmp_path) -> Path:
    """A private copy of the built data with its release manifest written."""
    d = tmp_path / "data"
    shutil.copytree(built, d)
    release.write_manifest(d, release.build_manifest(d, SNAP))
    return d


def manifest(d: Path) -> tuple[dict, str]:
    return release.read_manifest(d, SNAP)


def table(m: dict, name: str) -> dict:
    return next(t for t in m["tables"] if t["name"] == name)


# ---- the manifest ---------------------------------------------------------------------------------


def test_manifest_lists_every_public_table_with_hashes_rows_and_sources(data):
    m, sha = manifest(data)
    names = {t["name"] for t in m["tables"]}
    assert {"dim_owner", "fact_registration_snapshot", "uls_dim_licence", "uls_fact_microwave_path",
            "owner_history_scd2", "uls_frequency_history_scd2", "registration", "uls_rejects"} <= names
    assert not any(n.startswith(("reg_", "uls_")) and t["layer"] == "bronze" for t in m["tables"] for n in [t["name"]])
    assert m["snapshots"] == {"asr": SNAP, "uls": SNAP}
    assert set(m["sources"]) == {"asr", "uls"} and m["sources"]["asr"]["archives"]["reg"]["sha256"]
    for t in m["tables"]:
        if t.get("absent"):
            continue
        p = data / t["source"]
        assert t["sha256"] == hashlib.sha256(p.read_bytes()).hexdigest()
        assert t["rows"] == pq.read_metadata(p).num_rows == t["fingerprint"]["rows"]
        assert [f["name"] for f in t["schema"]] == pq.read_schema(p).names
    path = table(m, "uls_fact_microwave_path")
    assert path["destinations"] == {"bigquery": {"table": "fcc_wireless.uls_fact_microwave_path"},
                                    "huggingface": {"file": "uls_fact_microwave_path.parquet"}}
    reg = table(m, "registration")
    assert reg["destinations"] == {"bigquery": {"table": "fcc_wireless_silver.registration", "partition": SNAP}}
    assert reg["snapshot_date_min"] == reg["snapshot_date_max"] == SNAP
    assert sha == hashlib.sha256(release.manifest_path(data, SNAP).read_bytes()).hexdigest()


def test_rewriting_the_same_build_keeps_the_manifest_and_a_new_build_needs_force(data):
    _, sha = manifest(data)
    release.write_manifest(data, release.build_manifest(data, SNAP, code={"commit": "other"}))
    assert manifest(data)[1] == sha
    _empty_parquet(data / "gold" / "fact_registration_change.parquet")
    with pytest.raises(release.ReleaseError, match="--force"):
        release.write_manifest(data, release.build_manifest(data, SNAP))
    release.write_manifest(data, release.build_manifest(data, SNAP), force=True)
    assert manifest(data)[1] != sha


def test_an_empty_gold_table_is_left_off_the_hub_with_the_reason_and_kept_in_bigquery(data):
    _empty_parquet(data / "gold" / "fact_registration_change.parquet")
    m = release.build_manifest(data, SNAP)
    t = table(m, "fact_registration_change")
    assert t["rows"] == 0 and t["fingerprint"] == {"rows": 0, "xor60": 0, "sum32": 0}
    assert t["destinations"]["huggingface"] == {"omitted": True, "reason": release.HF_EMPTY_REASON}
    assert t["destinations"]["bigquery"] == {"table": "fcc_wireless.fact_registration_change"}


def test_the_transform_commit_comes_from_the_build_reports(data, built):
    report = json.loads((built / "reports" / f"{SNAP}.json").read_text())
    assert "code" in report  # builds record their commit from #66 on
    for p in (data / "reports" / f"{SNAP}.json", data / "uls" / "reports" / f"{SNAP}.json"):
        r = json.loads(p.read_text())
        r["code"] = {"commit": "abc123", "dirty": False}
        p.write_text(json.dumps(r))
    assert release.build_manifest(data, SNAP)["code"]["transform_commit"] == "abc123"
    p = data / "uls" / "reports" / f"{SNAP}.json"
    p.write_text(json.dumps(json.loads(p.read_text()) | {"code": {"commit": "abc123", "dirty": True}}))
    m = release.build_manifest(data, SNAP)
    assert m["code"]["transform_commit"] is None
    assert any("uncommitted changes" in line for line in release.summary(m, "x"))
    assert release.build_manifest(data, SNAP, transform_commit="def456")["code"]["transform_commit"] == "def456"


def test_a_missing_gold_table_stops_the_manifest(data):
    (data / "uls" / "gold" / "uls_dim_licence.parquet").unlink()
    with pytest.raises(release.ReleaseError, match="uls_dim_licence"):
        release.build_manifest(data, SNAP)


# ---- the fingerprint -----------------------------------------------------------------------------


def _fp(tbl: pa.Table) -> dict:
    schema = []
    for f in tbl.schema:
        kind, scale = release.column_kind(f.type)
        schema.append({"name": f.name, "hash": kind, "scale": scale})
    con = duckdb.connect()
    con.register("t", tbl)
    return release._norm_fp(*con.sql(release.fingerprint_sql("t", schema, "duckdb")).fetchone())


def test_the_fingerprint_sees_values_nulls_duplicates_and_column_order():
    import decimal
    base = pa.table({"s": ["a", None], "i": pa.array([1, 2], pa.int32()), "f": [1.25, float("nan")],
                     "d": pa.array([decimal.Decimal("880.02000000"), None], pa.decimal128(18, 8)),
                     "b": [True, None], "dt": [date(2026, 11, 29), None]})
    fp = _fp(base)
    assert fp["rows"] == 2
    assert _fp(base) == fp
    assert _fp(base.set_column(0, "s", pa.array(["a", "b"]))) != fp
    assert _fp(base.set_column(2, "f", pa.array([1.250002, float("nan")]))) != fp
    assert _fp(base.set_column(2, "f", pa.array([1.2500000001, float("nan")]))) == fp  # finer than a millionth
    assert _fp(base.select(["i", "s", "f", "d", "b", "dt"])) != fp
    assert _fp(pa.table({"a": ["x|y"], "b": ["z"]})) != _fp(pa.table({"a": ["x"], "b": ["y|z"]}))
    f32 = pa.table({"f": pa.array([0.1, 123.456789], pa.float32())})
    assert _fp(f32) == _fp(f32.cast(pa.schema([("f", pa.float64())])))  # BigQuery holds FLOAT64
    doubled = pa.concat_tables([base, base])
    assert _fp(doubled)["xor60"] == 0 and _fp(doubled)["sum32"] == 2 * fp["sum32"]


# ---- publishers refuse to run without a matching manifest ----------------------------------------


def test_loads_of_public_layers_need_a_matching_manifest(data):
    assert "match release" in release.require_loadable(data, "asr", date.fromisoformat(SNAP), ("gold",))
    assert "match release" in release.require_loadable(data, "uls", date.fromisoformat(SNAP), ("silver", "gold"))
    assert "bronze only" in release.require_loadable(data, "uls", date.fromisoformat(SNAP), ("bronze",))
    p = data / "uls" / "gold" / "uls_dim_licence.parquet"
    p.write_bytes(p.read_bytes() + b"x")
    with pytest.raises(release.ReleaseError, match="uls_dim_licence.parquet: changed"):
        release.require_loadable(data, "uls", date.fromisoformat(SNAP), ("gold",))
    assert "match release" in release.require_loadable(data, "asr", date.fromisoformat(SNAP), ("gold",))
    (data / "gold" / "dim_owner.parquet").unlink()
    with pytest.raises(release.ReleaseError, match="dim_owner.parquet: missing"):
        release.require_loadable(data, "asr", date.fromisoformat(SNAP), ("gold",))


def test_bq_load_execute_refuses_without_a_manifest_and_the_dry_run_says_so(built, tmp_path, capsys):
    d = tmp_path / "data"
    shutil.copytree(built, d)
    with pytest.raises(SystemExit, match="not loading: no release manifest"):
        cli.main(["--data", str(d), "bq-load", SNAP, "--layers", "gold", "--execute"])
    with pytest.raises(SystemExit, match="not loading"):
        cli.main(["--data", str(d), "uls-bq-load", SNAP, "--layers", "silver", "--execute"])
    cli.main(["--data", str(d), "bq-load", SNAP, "--layers", "gold"])
    assert "would refuse with --execute" in capsys.readouterr().out
    cli.main(["--data", str(d), "bq-load", SNAP, "--layers", "gold", "--no-release-check"])
    assert "release check: skipped" in capsys.readouterr().out


def test_cli_writes_the_manifest_and_prints_its_hash(built, tmp_path, capsys):
    d = tmp_path / "data"
    shutil.copytree(built, d)
    cli.main(["--data", str(d), "release", SNAP])
    out = capsys.readouterr().out
    assert f"manifest sha256 {manifest(d)[1]}" in out
    cli.main(["--data", str(d), "release-mark", SNAP])
    out = capsys.readouterr().out
    assert out.count("bq update --description") == 2 and manifest(d)[1] in out and "fcc_wireless_bronze" not in out


# ---- Hugging Face staging ------------------------------------------------------------------------


def _stage(d: Path, out: Path, skip=()) -> Path:
    """Lay gold out the way stage_gold.py does: data/asr/<t>.parquet and data/uls/<t>.parquet."""
    for group, src in (("asr", d / "gold"), ("uls", d / "uls" / "gold")):
        (out / "data" / group).mkdir(parents=True, exist_ok=True)
        for p in src.glob("*.parquet"):
            if p.stem not in skip:
                shutil.copyfile(p, out / "data" / group / p.name)
    (out / "README.md").write_text("card")
    return out


def test_a_matching_stage_gets_the_manifest(data, tmp_path):
    st = _stage(data, tmp_path / "stage")
    dest, sha = release.stage(st, data, SNAP)
    assert dest == st / release.MANIFEST_NAME and hashlib.sha256(dest.read_bytes()).hexdigest() == sha


@pytest.mark.parametrize("change, problem", [
    ("tamper", "dim_owner.parquet: differs"),
    ("missing", "uls_dim_licence.parquet: not staged"),
    ("extra", "stray.parquet: staged but not in the release"),
])
def test_a_stage_that_differs_is_refused(data, tmp_path, change, problem):
    st = _stage(data, tmp_path / "stage", skip=("uls_dim_licence",) if change == "missing" else ())
    if change == "tamper":
        p = st / "data" / "asr" / "dim_owner.parquet"
        p.write_bytes(p.read_bytes() + b"x")
    if change == "extra":
        shutil.copyfile(st / "data" / "asr" / "dim_date.parquet", st / "data" / "stray.parquet")
    with pytest.raises(release.ReleaseError, match=re.escape(problem)):
        release.stage(st, data, SNAP)
    assert not (st / release.MANIFEST_NAME).exists()


def test_an_omitted_table_must_not_be_staged(data, tmp_path):
    _empty_parquet(data / "gold" / "fact_registration_change.parquet")
    release.write_manifest(data, release.build_manifest(data, SNAP), force=True)
    st = _stage(data, tmp_path / "stage")
    with pytest.raises(release.ReleaseError, match="leaves it off the Hub"):
        release.stage(st, data, SNAP)
    (st / "data" / "asr" / "fact_registration_change.parquet").unlink()
    release.stage(st, data, SNAP)


# ---- BigQuery parity, against a DuckDB stand-in ---------------------------------------------------


class FakeBQ:
    """Answers the parity queries from the local files, loaded the way bq-load loads them."""

    def __init__(self, d: Path, m: dict, sha: str):
        self.con = duckdb.connect()
        self.columns: dict[str, dict[str, dict[str, str]]] = {}
        self.options: list[dict] = []
        public = [{"role": "READER", "specialGroup": "allAuthenticatedUsers"}]
        self.datasets = {ds: {"description": "x" + release.release_marker(SNAP, sha), "access": list(public)}
                         for layer, ds in bigquery.DATASETS.items() if layer != "bronze"}
        self.datasets[bigquery.DATASETS["bronze"]] = {"description": "private", "access": []}
        for t in m["tables"]:
            if t.get("absent"):
                continue
            ds = t["destinations"]["bigquery"]["table"].split(".")[0]
            if t["scope"] == "snapshot":  # every loaded partition, so the WHERE on the date matters
                files = sorted((d / t["source"]).parent.parent.glob("*/data.parquet"))
            else:
                files = [d / t["source"]]
            src = ", ".join(f"'{f}'" for f in files)
            self.con.execute(f'CREATE TABLE "{ds}__{t["name"]}" AS SELECT * FROM read_parquet([{src}], union_by_name=true)')
            schema = pq.read_schema(files[-1])
            self.columns.setdefault(ds, {})[t["name"]] = {f.name: bigquery.bq_type(f.type) for f in schema}
            for f in schema:  # BigQuery NUMERIC holds 38 digits; widen so DuckDB does the same sums
                if pa.types.is_decimal(f.type):
                    self.con.execute(f'ALTER TABLE "{ds}__{t["name"]}" ALTER "{f.name}" TYPE DECIMAL(38, {f.type.scale})')

    def query(self, sql: str) -> list[dict]:
        if m := re.search(r"`[\w-]+\.(\w+)\.INFORMATION_SCHEMA\.COLUMNS`", sql):
            return [{"table_name": t, "column_name": c, "data_type": ty}
                    for t, cols in self.columns.get(m.group(1), {}).items() for c, ty in cols.items()]
        if m := re.search(r"`[\w-]+\.(\w+)\.INFORMATION_SCHEMA\.TABLE_OPTIONS`", sql):
            return [o for o in self.options if o["dataset"] == m.group(1)]
        duck = re.sub(r"`[\w-]+\.(\w+)\.(\w+)`", r'"\1__\2"', sql)
        duck = duck.replace("`", '"')
        for a, b in (("TO_HEX(MD5(", "(md5("), ("ARRAY_TO_STRING(", "array_to_string("), ("IS_NAN(", "isnan("),
                     ("IS_INF(", "isinf("), ("BIT_XOR(", "bit_xor("), (" AS INT64)", " AS BIGINT)"),
                     (" AS STRING)", " AS VARCHAR)")):
            duck = duck.replace(a, b)
        rel = self.con.sql(duck)
        return [dict(zip(rel.columns, (str(v) if v is not None else None for v in row))) for row in rel.fetchall()]

    def show(self, dataset: str):
        return self.datasets.get(dataset)


def test_bigquery_matches_when_loaded_from_the_release_files(data):
    m, sha = manifest(data)
    problems, notes = release.bigquery_problems(m, sha, FakeBQ(data, m, sha), PROJECT, expect_public=True)
    assert problems == []


def test_bigquery_differences_are_each_reported(data):
    m, sha = manifest(data)
    bq = FakeBQ(data, m, sha)
    bq.con.execute("UPDATE fcc_wireless__dim_owner SET entity_name = 'Changed' WHERE rowid = 0")
    bq.con.execute("DELETE FROM fcc_wireless_silver__registration WHERE rowid = (SELECT min(rowid) FROM "
                   "fcc_wireless_silver__registration WHERE snapshot_date = DATE '2026-11-29')")
    bq.con.execute("DROP TABLE fcc_wireless__uls_dim_licence")
    del bq.columns["fcc_wireless"]["uls_dim_licence"]
    bq.columns["fcc_wireless"]["dim_status"]["status_code"] = "INT64"
    bq.options.append({"dataset": "fcc_wireless", "table_name": "fact_registration_snapshot", "option_value": "60.0"})
    bq.datasets["fcc_wireless_silver"]["description"] = "old"
    bq.datasets["fcc_wireless_bronze"]["access"] = [{"role": "READER", "iamMember": "allUsers"}]
    bq.datasets["fcc_asr"] = {"access": [{"role": "READER", "specialGroup": "allAuthenticatedUsers"}]}
    problems, _ = release.bigquery_problems(m, sha, bq, PROJECT)
    text = "\n".join(problems)
    for expected in ("fcc_wireless.dim_owner: same row count, different rows",
                     f"fcc_wireless_silver.registration partition {SNAP}:",
                     "fcc_wireless.uls_dim_licence: missing in BigQuery",
                     "fcc_wireless.dim_status: schema differs: status_code",
                     "fact_registration_snapshot: partition expiration 60.0 days",
                     "fcc_wireless_silver: description does not name this release",
                     "fcc_wireless_bronze: bronze is publicly readable",
                     "fcc_asr: legacy dataset is still publicly readable"):
        assert expected in text, (expected, text)


def test_expect_public_requires_gold_and_silver_to_be_public(data):
    m, sha = manifest(data)
    bq = FakeBQ(data, m, sha)
    bq.datasets["fcc_wireless"]["access"] = []
    assert release.bigquery_problems(m, sha, bq, PROJECT)[0] == []
    problems, _ = release.bigquery_problems(m, sha, bq, PROJECT, expect_public=True)
    assert problems == ["fcc_wireless: not readable by allAuthenticatedUsers"]


# ---- Hugging Face parity, against a fake Hub ------------------------------------------------------


class FakeHub:
    def __init__(self, stage_dir: Path):
        self.root = stage_dir

    def tree(self, repo, revision):
        out = []
        for p in sorted(self.root.rglob("*")):
            if p.is_file():
                e = {"type": "file", "path": p.relative_to(self.root).as_posix(), "size": p.stat().st_size}
                if p.suffix == ".parquet":
                    e["lfs"] = {"oid": hashlib.sha256(p.read_bytes()).hexdigest(), "size": p.stat().st_size}
                out.append(e)
        return out

    def download(self, repo, revision, path):
        return (self.root / path).read_bytes()


def test_hub_matches_an_upload_of_the_checked_stage(data, tmp_path):
    st = _stage(data, tmp_path / "stage")
    release.stage(st, data, SNAP)
    problems, report = release.parity(data, SNAP, hub=FakeHub(st), hf_repo="me/x")
    assert problems == [] and any("Hugging Face me/x@main: OK" in r for r in report)


def test_hub_differences_are_each_reported(data, tmp_path):
    st = _stage(data, tmp_path / "stage")
    release.stage(st, data, SNAP)
    p = st / "data" / "uls" / "uls_dim_licence.parquet"
    p.write_bytes(p.read_bytes() + b"x")
    (st / "data" / "asr" / "dim_date.parquet").unlink()
    shutil.copyfile(st / "data" / "asr" / "dim_owner.parquet", st / "data" / "old.parquet")
    (st / release.MANIFEST_NAME).write_text("{}")
    m, sha = manifest(data)
    text = "\n".join(release.hub_problems(m, sha, FakeHub(st), "me/x", "main"))
    for expected in ("release-manifest.json on the Hub is a different release", "uls_dim_licence.parquet: differs",
                     "dim_date.parquet: missing on the Hub", "data/old.parquet: on the Hub but not in the release"):
        assert expected in text, (expected, text)


def test_parity_fails_on_any_destination_and_reports_each(data, tmp_path):
    st = _stage(data, tmp_path / "stage")
    release.stage(st, data, SNAP)
    m, sha = manifest(data)
    bq = FakeBQ(data, m, sha)
    bq.con.execute("DELETE FROM fcc_wireless__dim_owner WHERE rowid = 0")
    problems, report = release.parity(data, SNAP, bq_client=bq, hub=FakeHub(st), hf_repo="me/x")
    assert problems == ["bigquery: fcc_wireless.dim_owner: " + problems[0].split(": ", 2)[2]]
    assert "rows, manifest" in problems[0]
    assert any(r.startswith("Hugging Face") and r.endswith("OK") for r in report)


def test_a_stale_partition_for_an_absent_table_names_the_fix(data):
    m, sha = manifest(data)
    absent = next(t for t in m["tables"] if t.get("absent"))
    bq = FakeBQ(data, m, sha)
    ds = absent["destinations"]["bigquery"]["table"].split(".")[0]
    bq.con.execute(f'CREATE TABLE "{ds}__{absent["name"]}" AS SELECT DATE \'{SNAP}\' AS snapshot_date')
    bq.columns.setdefault(ds, {})[absent["name"]] = {"snapshot_date": "DATE"}
    [problem] = release.bigquery_problems(m, sha, bq, PROJECT)[0]
    assert "1 rows, manifest 0" in problem and f"bq rm -t '{PROJECT}:{ds}.{absent['name']}$20261129'" in problem


def test_the_hub_listing_follows_every_page(monkeypatch):
    pages = {
        "https://huggingface.co/api/datasets/me/x/tree/main?recursive=true":
            (json.dumps([{"type": "file", "path": "a.parquet"}]),
             '<https://huggingface.co/api/datasets/me/x/tree/main?recursive=true&cursor=2>; rel="next"'),
        "https://huggingface.co/api/datasets/me/x/tree/main?recursive=true&cursor=2":
            (json.dumps([{"type": "directory", "path": "data"}, {"type": "file", "path": "data/b.parquet"}]), ""),
    }
    hub = release.Hub(token="t")
    monkeypatch.setattr(hub, "_get", lambda url: (pages[url][0].encode(), pages[url][1]))
    assert [f["path"] for f in hub.tree("me/x", "main")] == ["a.parquet", "data/b.parquet"]


def test_parity_checks_bigquery_only_with_execute(data, capsys, monkeypatch):
    monkeypatch.setattr(release, "Hub", lambda: FakeHub(data))
    with pytest.raises(SystemExit, match="parity failed"):  # the fake Hub holds no release
        cli.main(["--data", str(data), "parity", SNAP])
    out = capsys.readouterr().out
    assert "BigQuery: not checked; add --execute" in out and "local files: OK" in out


def _empty_parquet(p: Path) -> None:
    schema = pq.read_schema(p)
    pq.write_table(schema.empty_table(), p)


def test_a_hub_that_cannot_be_read_is_a_problem_not_a_crash(data):
    import urllib.error

    class Down(FakeHub):
        def tree(self, repo, revision):
            raise urllib.error.HTTPError("https://huggingface.co/api/x", 401, "no", {}, None)

    m, sha = manifest(data)
    [problem] = release.hub_problems(m, sha, Down(data), "me/x", "main")
    assert "HTTP 401" in problem and "HF_TOKEN" in problem


def test_the_summary_says_when_the_builds_ran_at_different_commits(data):
    m, sha = manifest(data)
    m["code"]["build_reports"] = {"asr": {"commit": "aaa", "dirty": False}, "uls": {"commit": "bbb", "dirty": False}}
    m["code"]["transform_commit"] = None
    assert any("ASR built at aaa, ULS at bbb" in line for line in release.summary(m, sha))
