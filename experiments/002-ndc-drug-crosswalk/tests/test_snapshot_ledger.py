"""The build ledger in gold and the change report built from it.

A run of made-up snapshots around the two sample ones: a Medicaid file before the first FDA files,
a refreshed quarter, the same quarter delivered again unchanged, a snapshot with no files at all,
a second refresh with a new quarter, and a quiet FDA week. The change report must come out the same
whether gold was rebuilt in one go or built a week at a time with an export after every build, and
the CLI summary must agree with the export.
"""

import csv
import io
import json
import shutil
from datetime import date
from pathlib import Path

import duckdb
import pytest

from ndcx import acquire, changes, pipeline, sample, site

PRE, BASE, REFRESH, AGAIN, EMPTY, WEEK, QUIET = (
    date(2026, 11, 15), date(2026, 11, 22), date(2026, 11, 25), date(2026, 11, 26), date(2026, 11, 27),
    date(2026, 11, 29), date(2026, 12, 6))
ORDER = (PRE, BASE, REFRESH, AGAIN, EMPTY, WEEK, QUIET)


def _sdud(national_units: str, year: str = "2025", quarter: str = "4") -> str:
    """The sample SDUD file with the national row's units set, moved to ``year`` and ``quarter``."""
    rows = list(csv.reader(io.StringIO(sample.sdud())))
    for r in rows[1:]:
        r[5], r[6] = year, quarter
        if r[1] == "XX":
            r[9] = national_units
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\r\n").writerows(rows)
    return buf.getvalue()


def _raw(root: Path) -> Path:
    """Raw snapshots for the whole run, each with its manifest."""
    raw = root / "raw"
    sample.write_sample(raw)
    files = {
        PRE: {"sdud_2025.csv": _sdud("5000")},  # the same file the baseline brings: unchanged there
        REFRESH: {"sdud_2025.csv": _sdud("5100")},
        AGAIN: {"sdud_2025.csv": _sdud("5100")},
        EMPTY: {},
        WEEK: {"sdud_2025.csv": _sdud("5200"), "sdud_2026.csv": _sdud("700", "2026", "1")},
    }
    for when, members in files.items():
        d = raw / when.isoformat()
        d.mkdir(parents=True, exist_ok=True)
        for name, text in members.items():
            (d / name).write_text(text, newline="")
        acquire.register_local(d, when)
    # The quiet week fetches the second sample snapshot's FDA and NADAC files again, unchanged.
    q = raw / QUIET.isoformat()
    q.mkdir()
    for f in (raw / WEEK.isoformat()).iterdir():
        if f.name.startswith(("ndctext", "ndc_excluded", "nadac_")):
            shutil.copy2(f, q / f.name)
    acquire.register_local(q, QUIET)
    # Downloaded files carry the time they were fetched, as acquire records it.
    m = acquire.read_manifest(q)
    m["files"]["ndctext.zip"]["retrieved_at"] = "2026-12-06T02:15:07-08:00"
    acquire.write_manifest(q, QUIET, m["files"])
    return raw


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    """Gold rebuilt in one go, and gold built a week at a time with an export after each build."""
    base = tmp_path_factory.mktemp("ledger")
    clean, step = base / "clean", base / "step"
    _raw(clean)
    shutil.copytree(clean / "raw", step / "raw")
    pipeline.rebuild(clean)
    site.export_site(clean, clean / "site")
    exports = []
    for i, when in enumerate(ORDER):
        # Gold needs FDA package files, so the snapshot before them is built up to silver only.
        pipeline.build_snapshot(step, when, gold=when >= BASE)
        out = step / f"site-{i}"
        if when >= BASE:
            site.export_site(step, out, previous=exports[-1] if exports else None)
            exports.append(out)
    return {"clean": clean, "step": step, "exports": exports}


def _load(p: Path):
    return json.loads(p.read_text())


def _events(w: dict) -> list[str]:
    ids = []
    for group in ("products", "packages"):
        for rows in w[group].values():
            ids += [r["event_id"] for r in rows]
    for k in ("labelers_renamed", "classes", "rxnorm", "medicaid_quarters"):
        ids += [r["event_id"] for r in w[k]]
    ids += [r["event_id"] for k in ("moves", "first_prices", "gone") for r in w["nadac"][k]]
    ids += [r["event_id"] for k in ("added", "removed", "renamed") for r in w["conditions"][k]]
    return sorted(ids)


def _weeks(export: Path) -> dict[str, dict]:
    return {p.stem: _load(p) for p in (export / "changes").glob("*.json") if p.stem != "index"}


def _gold(root: Path, table: str, order: str):
    # A timestamptz fetched into Python needs pytz, which the project doesn't install; read it as text.
    cols = "* replace (retrieved_at::varchar as retrieved_at)" if table == "fact_source_load" else "*"
    return duckdb.sql(f"select {cols} from '{root}/gold/{table}.parquet' order by {order}").fetchall()


def test_dim_snapshot_lists_every_snapshot_built(runs):
    rows = {r[0]: r for r in duckdb.sql(f"""select snapshot_date, role, has_fda_packages, previous_snapshot_date,
                                                   package_snapshot_date, families, file_count
                                            from '{runs["clean"]}/gold/dim_snapshot.parquet'""").fetchall()}
    assert sorted(rows) == list(ORDER)
    assert {d: rows[d][1] for d in ORDER} == {PRE: "pre_baseline", BASE: "baseline", REFRESH: "week",
                                              AGAIN: "week", EMPTY: "week", WEEK: "week", QUIET: "week"}
    assert [d for d in ORDER if rows[d][2]] == [BASE, WEEK, QUIET]
    assert rows[EMPTY][3:] == (AGAIN, BASE, "", 0)  # built from an empty manifest, and still a week
    assert rows[REFRESH][4:6] == (BASE, "cms_sdud")


def test_every_medicaid_load_is_kept_with_its_type(runs):
    loads = _gold(runs["clean"], "fact_medicaid_load", "year, quarter, snapshot_date")
    got = [(r[0], r[1], r[2], r[6], r[7]) for r in loads]
    assert got == [
        (PRE, 2025, 4, "initial", None), (BASE, 2025, 4, "unchanged", PRE), (REFRESH, 2025, 4, "refresh", BASE),
        (AGAIN, 2025, 4, "unchanged", REFRESH), (WEEK, 2025, 4, "refresh", AGAIN), (WEEK, 2026, 1, "initial", None)]
    by = {(r[0], r[1], r[2]): r for r in loads}
    assert by[(PRE, 2025, 4)][5] == by[(BASE, 2025, 4)][5] != by[(REFRESH, 2025, 4)][5]
    assert by[(WEEK, 2026, 1)][8] == "sdud_2025.csv; sdud_2026.csv"
    # Utilisation keeps only the latest load of each quarter, as before.
    assert duckdb.sql(f"""select distinct source_snapshot_date from
                          '{runs["clean"]}/gold/fact_medicaid_utilisation.parquet'""").fetchall() == [(WEEK,)]


def test_source_loads_carry_each_file_and_its_hash(runs):
    loads = _gold(runs["clean"], "fact_source_load", "snapshot_date, file")
    assert {r[0] for r in loads} == set(ORDER) - {EMPTY}
    manifest = json.loads((runs["clean"] / "raw" / REFRESH.isoformat() / "manifest.json").read_text())
    (row,) = [r for r in loads if r[0] == REFRESH]
    assert (row[1], row[2], row[3]) == ("cms_sdud", "sdud_2025.csv", manifest["files"]["sdud_2025.csv"]["sha256"])


def test_the_calendar_and_the_weeks(runs):
    index = _load(runs["clean"] / "site" / "changes" / "index.json")
    assert index["first_snapshot_date"] == BASE.isoformat()
    assert [w["snapshot_date"] for w in index["weeks"]] == [d.isoformat() for d in reversed(ORDER[2:])]
    assert [(c["snapshot_date"], c["role"]) for c in index["calendar"]] == \
        [(d.isoformat(), r) for d, r in zip(reversed(ORDER), ["week"] * 5 + ["baseline", "pre_baseline"])]
    assert [w["snapshot_date"] for w in index["weeks"]] == \
        [c["snapshot_date"] for c in index["calendar"] if c["role"] == "week"]


def test_medicaid_events_follow_the_loads(runs):
    weeks = _weeks(runs["clean"] / "site")
    quarters = {d: [(q["label"], q["load_type"]) for q in w["medicaid_quarters"]] for d, w in weeks.items()}
    assert quarters == {REFRESH.isoformat(): [("2025 Q4", "refresh")], AGAIN.isoformat(): [], EMPTY.isoformat(): [],
                        WEEK.isoformat(): [("2025 Q4", "refresh"), ("2026 Q1", "initial")], QUIET.isoformat(): []}
    assert weeks[WEEK.isoformat()]["counts"]["medicaid_quarters"] == 2


def test_source_dates_are_resolved_as_of_each_week(runs):
    weeks = _weeks(runs["clean"] / "site")
    for d, w in weeks.items():
        by = {s["family"]: s for s in w["sources"]}
        # NADAC comes from the package state the week reads, even in a week without FDA files.
        assert by["cms_nadac"]["as_of"], d
        assert by["fda_ndc"]["fetched_in_snapshot"] == (QUIET if d == QUIET.isoformat() else
                                                        WEEK if d >= WEEK.isoformat() else BASE).isoformat()
    assert {s["family"]: s["as_of"] for s in weeks[REFRESH.isoformat()]["sources"]}["cms_sdud"] == "2025 Q4"
    assert {s["family"]: s["as_of"] for s in weeks[WEEK.isoformat()]["sources"]}["cms_sdud"] == "2026 Q1"
    # A download time is given in UTC, whatever offset the manifest wrote it with.
    assert {s["family"]: s for s in weeks[QUIET.isoformat()]["sources"]}["fda_ndc"]["retrieved_at"] == \
        "2026-12-06T10:15:07Z"
    sdud = {s["family"]: s for s in weeks[EMPTY.isoformat()]["sources"]}["cms_sdud"]
    assert (sdud["fetched_in_snapshot"], sdud["files"]) == (AGAIN.isoformat(), ["sdud_2025.csv"])


def test_quiet_and_empty_weeks_have_no_events(runs):
    weeks = _weeks(runs["clean"] / "site")
    for d in (AGAIN, EMPTY, QUIET):
        w = weeks[d.isoformat()]
        assert _events(w) == [] and set(w["counts"].values()) == {0}, d


def test_a_week_at_a_time_matches_a_clean_rebuild(runs):
    clean = _weeks(runs["clean"] / "site")
    final = _weeks(runs["exports"][-1])
    assert sorted(clean) == sorted(final)
    for d in clean:
        assert _events(final[d]) == _events(clean[d]), d
        assert final[d]["counts"] == clean[d]["counts"], d
        assert final[d]["sources"] == clean[d]["sources"], d
        # No week was revised as later snapshots arrived.
        assert (final[d]["version"], final[d]["revisions"]) == (1, []), d
    a = _load(runs["clean"] / "site" / "changes" / "index.json")
    b = _load(runs["exports"][-1] / "changes" / "index.json")
    assert (a["weeks"], a["calendar"]) == (b["weeks"], b["calendar"])
    for table in ("dim_snapshot", "fact_source_load", "fact_medicaid_load"):
        assert _gold(runs["clean"], table, "all") == _gold(runs["step"], table, "all"), table


def test_the_cli_summary_matches_the_export(runs):
    gold = runs["clean"] / "gold"
    weeks = _weeks(runs["clean"] / "site")
    summary = changes.summary(gold)
    assert [str(w["snapshot_date"]) for w in summary] == sorted(weeks, reverse=True)
    for w in summary:
        d = w["snapshot_date"].isoformat()
        assert w["counts"] == weeks[d]["counts"], d
        full = changes._plain(changes.summary(gold, week_ending=w["snapshot_date"]))
        assert _events(full) == _events(weeks[d]) and full["sources"] == weeks[d]["sources"], d


def test_snapshots_built_before_the_ledger_are_backfilled(runs, tmp_path):
    root = tmp_path / "data"
    shutil.copytree(runs["step"], root, ignore=shutil.ignore_patterns("site-*"))
    shutil.rmtree(root / "ledger")
    (root / "ledger").mkdir()
    pipeline.build_snapshot(root, QUIET, gold=True)  # rebuilds the newest; the rest come from their reports
    assert sorted(p.stem for p in (root / "ledger").glob("*.parquet")) == [d.isoformat() for d in ORDER]
    for table in ("dim_snapshot", "fact_source_load", "fact_medicaid_load"):
        assert _gold(root, table, "all") == _gold(runs["clean"], table, "all"), table
