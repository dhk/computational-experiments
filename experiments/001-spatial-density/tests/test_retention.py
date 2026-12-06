"""Retention (issue #60) and the legacy fcc_asr* datasets (issue #68), without Google Cloud."""

import pytest

from fccasr import bigquery, cli

P = "computational-experiments"
COPIED = [  # what the rename copy left behind (BigQuery audit, 2026-12-06)
    {"dataset": "fcc_wireless", "table_name": "fact_registration_snapshot",
     "option_name": "partition_expiration_days", "option_value": "60.0"},
    {"dataset": "fcc_wireless", "table_name": "uls_fact_microwave_path",
     "option_name": "partition_expiration_days", "option_value": "60.0"},
    {"dataset": "fcc_wireless_bronze", "table_name": "reg_ra",
     "option_name": "expiration_timestamp", "option_value": 'TIMESTAMP "2027-01-28 00:00:00+00"'},
    {"dataset": "fcc_wireless_bronze", "table_name": "reg_ra",
     "option_name": "partition_expiration_days", "option_value": "60.0"},
    {"dataset": "fcc_wireless_silver", "table_name": "",
     "option_name": "default_partition_expiration_days", "option_value": "60.0"},
]


def test_expiry_query_reads_every_dataset_and_the_defaults():
    sql = bigquery.expiry_query(P)
    for ds in bigquery.DATASETS.values():
        assert f"`{P}.{ds}.INFORMATION_SCHEMA.TABLE_OPTIONS`" in sql
        assert f"'{ds}'" in sql
    assert f"`{P}.region-us.INFORMATION_SCHEMA.SCHEMATA_OPTIONS`" in sql
    for opt in bigquery.TABLE_EXPIRY_OPTIONS + bigquery.DATASET_EXPIRY_OPTIONS:
        assert f"'{opt}'" in sql
    assert "fcc_asr" not in sql  # the legacy datasets are #68's, not touched here
    for verb in ("ALTER", "DROP", "DELETE", "INSERT", "UPDATE", "GRANT"):
        assert verb not in sql


def test_clear_sets_each_option_to_null_once_per_table():
    assert bigquery.clear_expiry_sql(P, COPIED) == [
        f"ALTER TABLE `{P}.fcc_wireless.fact_registration_snapshot` SET OPTIONS (partition_expiration_days = NULL)",
        f"ALTER TABLE `{P}.fcc_wireless.uls_fact_microwave_path` SET OPTIONS (partition_expiration_days = NULL)",
        f"ALTER TABLE `{P}.fcc_wireless_bronze.reg_ra` SET OPTIONS "
        "(expiration_timestamp = NULL, partition_expiration_days = NULL)",
        f"ALTER SCHEMA `{P}.fcc_wireless_silver` SET OPTIONS (default_partition_expiration_days = NULL)",
    ]
    assert bigquery.clear_expiry_sql(P, []) == []


class FakeBQ:
    def __init__(self, *reads):
        self.reads, self.ran = list(reads), []

    def query(self, project, datasets):
        return self.reads.pop(0)

    def run(self, cmd, check):
        self.ran.append(cmd)


def test_dry_run_prints_and_changes_nothing(capsys):
    bq = FakeBQ(COPIED)
    assert bigquery.retention(P, query=bq.query, runner=bq.run) == 0
    out = capsys.readouterr().out
    assert bq.ran == [] and "dry run: 4 statement(s)" in out
    assert "EXPIRES: fcc_wireless.fact_registration_snapshot: partition_expiration_days = 60.0" in out


def test_execute_clears_then_verifies():
    bq = FakeBQ(COPIED, [])
    assert bigquery.retention(P, execute=True, query=bq.query, runner=bq.run) == 0
    assert len(bq.ran) == 4 and all(c[3] == "query" and c[-1].startswith("ALTER") for c in bq.ran)


def test_execute_fails_if_anything_is_still_set():
    bq = FakeBQ(COPIED, COPIED[:1])
    assert bigquery.retention(P, execute=True, query=bq.query, runner=bq.run) == 1


def test_check_fails_on_any_expiration_and_passes_on_none():
    bq = FakeBQ(COPIED, [])
    assert bigquery.retention(P, check=True, query=bq.query, runner=bq.run) == 1
    assert bigquery.retention(P, check=True, query=bq.query, runner=bq.run) == 0
    assert bq.ran == []


def test_dataset_commands_clear_the_dataset_defaults():
    for create in (True, False):
        cmds = bigquery.dataset_commands(P, create=create)
        alters = [c[-1] for c in cmds if c[3:4] == ["query"]]
        assert alters == [
            f"ALTER SCHEMA `{P}.{ds}` SET OPTIONS "
            "(default_partition_expiration_days = NULL, default_table_expiration_days = NULL)"
            for ds in bigquery.DATASETS.values()]


def test_load_execute_runs_the_retention_check(monkeypatch, built):
    calls = []
    monkeypatch.setattr(bigquery, "run", lambda cmds, execute=False: None)
    monkeypatch.setattr(bigquery, "retention", lambda project, check=False, **k: calls.append(check) or 1)
    # --no-release-check: this tests the retention check after a load; the #66 release gate,
    # which runs before the load, has its own tests in test_release.py.
    with pytest.raises(SystemExit, match="expiration is set"):
        cli.main(["--data", str(built), "bq-load", "2026-11-29", "--execute", "--no-release-check"])
    assert calls == [True]
    calls.clear()
    cli.main(["--data", str(built), "bq-load", "2026-11-29"])  # a dry run never reads BigQuery
    assert calls == []


def test_legacy_marks_superseded_and_reports_public_access(capsys):
    shown = {
        "fcc_asr": {"description": "old", "access": [
            {"role": "READER", "specialGroup": "allAuthenticatedUsers"}, {"role": "OWNER", "userByEmail": "x"}]},
        "fcc_asr_silver": {"description": "old", "access": [{"role": "OWNER", "userByEmail": "x"}]},
    }
    ran = []
    rc = bigquery.legacy(P, show=lambda p, ds: shown.get(ds), runner=lambda c, check: ran.append(c))
    out = capsys.readouterr().out
    assert rc == 1 and ran == [] and "fcc_asr: PUBLIC" in out and "fcc_asr_silver: private" in out
    assert "fcc_asr_bronze: not found" in out
    shown["fcc_asr"]["access"] = shown["fcc_asr"]["access"][1:]
    assert bigquery.legacy(P, execute=True, show=lambda p, ds: shown.get(ds),
                           runner=lambda c, check: ran.append(c)) == 0
    assert [c[-1] for c in ran] == [f"{P}:{ds}" for ds in bigquery.LEGACY_DATASETS.values()]
    flat = " ".join(" ".join(c) for c in ran)
    assert all(c[1] == "update" for c in ran)
    for forbidden in (" rm ", "REVOKE", "GRANT", "DROP"):
        assert forbidden not in flat


def test_legacy_description_points_to_the_current_dataset():
    d = bigquery.legacy_description(P, "gold")
    assert d.startswith("SUPERSEDED") and f"{P}.fcc_wireless" in d
    assert bigquery.public_entries([{"role": "READER", "iamMember": "allUsers"}])


def test_retention_command_passes_its_mode(monkeypatch):
    seen = []
    monkeypatch.setattr(bigquery, "retention", lambda project, execute=False, check=False: seen.append(
        (project, execute, check)) or 0)
    for argv, want in ((["retention"], (P, False, False)), (["retention", "--execute"], (P, True, False)),
                       (["retention", "--check"], (P, False, True))):
        with pytest.raises(SystemExit) as e:
            cli.main(argv)
        assert e.value.code == 0 and seen.pop() == want
    with pytest.raises(SystemExit):
        cli.main(["retention", "--execute", "--check"])  # mutually exclusive


def test_publish_uls_checks_retention_last_and_only_on_execute():
    from pathlib import Path
    script = (Path(__file__).resolve().parents[1] / "publish-uls.sh").read_text().strip().splitlines()
    assert script[-1] == 'if [[ -n "$EXECUTE" ]]; then f retention --check; fi'
