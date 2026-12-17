from datetime import date

import pytest

from bankdata import sample
from bankdata.acquire import read_manifest, register


def test_register_requires_all_five_files(tmp_path):
    snap = sample.write_sample(tmp_path, date(2026, 6, 30))
    (snap / "CSV_TRANSFORMATIONS.zip").unlink()
    with pytest.raises(FileNotFoundError, match="CSV_TRANSFORMATIONS"):
        register(snap, date(2026, 6, 30))


def test_manifest_detects_a_changed_file(tmp_path):
    snap = sample.write_sample(tmp_path, date(2026, 6, 30))
    assert read_manifest(snap)["snapshot_date"] == "2026-06-30"
    with open(snap / "CSV_RELATIONSHIPS.zip", "ab") as f:
        f.write(b"x")
    with pytest.raises(ValueError, match="changed since it was registered"):
        read_manifest(snap)
