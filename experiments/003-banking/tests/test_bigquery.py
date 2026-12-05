from datetime import date
from pathlib import Path

from bankdata import bigquery


def test_module_cannot_run_commands():
    src = Path(bigquery.__file__).read_text()
    assert "subprocess" not in src and "os.system" not in src


def test_public_access_never_includes_bronze():
    sql = " ".join(" ".join(c) for c in bigquery.public_access_commands())
    assert "banking_bronze" not in sql and "banking_silver" in sql and "`computational-experiments.banking`" in sql


def test_load_commands_use_partitions_for_snapshots(root):
    cmds = bigquery.load_commands(root, date(2026, 8, 12))
    targets = [c[-2] for c in cmds]
    assert "computational-experiments:banking_bronze.attributes$20260812" in targets
    assert "computational-experiments:banking_silver.entity_history_scd2" in targets
    assert "computational-experiments:banking.fact_top_holder" in targets
    assert all(c[0] == "bq" and "--replace" in c for c in cmds)


def test_cli_prints_without_running(root, capsys):
    from bankdata.cli import main
    main(["--data", str(root), "bq", "load"])
    out = capsys.readouterr().out
    assert out.startswith("bq ") and "20260812" in out
