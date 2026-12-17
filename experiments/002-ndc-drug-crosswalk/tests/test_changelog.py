"""CHANGELOG.md and the generated part of each entry (changelog.py, `ndcx release-notes`, `ndcx changelog-check`)."""

import shutil
from datetime import date

import pytest

from ndcx import changelog, changes, cli, pipeline

from test_snapshot_ledger import BASE, PRE, REFRESH, _raw

from test_site import data  # noqa: F401  (module fixture: gold with Medicaid rows)

D14, D13 = date(2026, 12, 14), date(2026, 12, 13)
DEFS = {"silver": {"nsde": {"ndc11": ("STRING", "REQUIRED")}},
        "gold": {"dim_product": {"ndc_product11": ("STRING", "REQUIRED"), "name": ("STRING", "NULLABLE")}}}


def counts(**kw):
    c = dict.fromkeys(changes.COUNT_KEYS, 0)
    c.update(kw)
    return c


def test_delta_names_new_and_breaking_changes():
    after = {"silver": {"nsde": {"ndc11": ("STRING", "REQUIRED")}, "medrt": {"id": ("STRING", "REQUIRED")}},
             "gold": {"dim_product": {"ndc_product11": ("INT64", "REQUIRED"), "labeler": ("STRING", "NULLABLE")}}}
    d = changelog.definition_delta(DEFS, after)
    assert d["tables_added"] == ["silver.medrt"]
    assert d["columns_added"] == ["gold.dim_product.labeler (STRING)"]
    assert d["columns_removed"] == ["gold.dim_product.name"]
    assert d["columns_retyped"] == ["gold.dim_product.ndc_product11 (STRING/REQUIRED to INT64/REQUIRED)"]
    assert changelog.breaking(d)
    assert not changelog.breaking(changelog.definition_delta(DEFS, DEFS))


def test_block_counts_only_what_changed_in_the_right_number():
    b = changelog.render_block(D14, D13, counts(new_packages=319, class_changes=1), {"condition_links": 18132},
                               {"dim_condition": 0, "dim_product": 5},
                               {"dim_condition": {"before": None, "after": 0}, "dim_old": {"before": 7, "after": None}},
                               changelog.definition_delta(DEFS, DEFS), "abc1234")
    assert b.startswith("<!-- generated:begin snapshot=2026-12-14 -->") and b.endswith("<!-- generated:end -->")
    assert "- 319 new packages" in b and "- 1 pharmacologic class link added or removed" in b
    assert "new products" not in b  # zero counts are left out
    assert "- 18,132 ingredient and condition links" in b
    assert "**Empty gold tables:** `dim_condition`" in b
    assert "| `dim_condition` | new | 0 |" in b
    assert "| `dim_old` | 7 | removed |" in b
    assert "**Table definitions since `abc1234`:** no change." in b


def test_first_snapshot_block():
    b = changelog.render_block(date(2026, 12, 5), None, None, None, None, None,
                               changelog.definition_delta(None, DEFS), None)
    assert "first snapshot" in b and "first release: 1 silver, 1 gold." in b


TEXT = """# Changelog

## Unreleased

- **Added:** a column people asked for.

## Snapshot 2026-12-13
<!-- release: snapshot=2026-12-13 code=aaa1111 -->

Words for the 13th.

<!-- generated:begin snapshot=2026-12-13 -->
old
<!-- generated:end -->
"""


def block(s: str, body: str = "new") -> str:
    return f"<!-- generated:begin snapshot={s} -->\n{body}\n<!-- generated:end -->"


def test_new_entry_takes_the_unreleased_notes():
    out = changelog.write_entry(TEXT, D14, block("2026-12-14"), "bbb2222")
    es = changelog.entries(out)
    assert list(es) == ["2026-12-14", "2026-12-13"]
    assert es["2026-12-14"]["code"] == "bbb2222"
    assert "a column people asked for" in es["2026-12-14"]["body"]
    unreleased = out[out.index("## Unreleased"):out.index("## Snapshot 2026-12-14")]
    assert "a column people asked for" not in unreleased
    assert changelog.problems(out, D14) == []
    assert changelog.previous_code(out, date(2026, 12, 21)) == "bbb2222"
    assert changelog.previous_code(out, D14) == "aaa1111"


def test_rewriting_an_entry_keeps_its_words():
    out = changelog.write_entry(TEXT, D13, block("2026-12-13"), "ccc3333+dirty")
    assert "Words for the 13th." in out and "\nnew\n" in out and "\nold\n" not in out
    assert changelog.entries(out)["2026-12-13"]["code"] == "ccc3333+dirty"
    assert changelog.previous_code(out, D14) == "ccc3333"  # "+dirty" is not part of the ref
    assert changelog.write_entry(out, D13, block("2026-12-13"), "ccc3333+dirty") == out


def test_an_empty_unreleased_leaves_a_todo_the_check_catches():
    text = TEXT.replace("- **Added:** a column people asked for.\n", "")
    out = changelog.write_entry(text, D14, block("2026-12-14"), "bbb2222")
    assert any("still says TODO" in p for p in changelog.problems(out, D14))


def test_problems():
    assert changelog.problems(TEXT) == []
    assert any("no entry for snapshot 2026-12-14" in p for p in changelog.problems(TEXT, D14))
    no_block = TEXT.replace(block("2026-12-13", "old"), "")
    assert any("no generated block" in p for p in changelog.problems(no_block, D13))
    swapped = TEXT.replace("## Unreleased", "## Unreleased\n\n## Snapshot 2026-12-01\n\nx\n")
    assert "entries are not newest first" in changelog.problems(swapped)
    empty = TEXT.replace("\nold\n", "\n**Empty gold tables:** `dim_condition`.\n")
    assert any("empty gold tables" in p for p in changelog.problems(empty, D13))
    assert changelog.problems(empty.replace("Words for the 13th.", "dim_condition is empty on purpose."), D13) == []


def test_definition_files_need_a_changelog_line():
    assert changelog.missing_entry(["bigquery/schemas/gold.json", "src/ndcx/gold.py"]) == ["bigquery/schemas/gold.json"]
    assert changelog.missing_entry(["bigquery/schemas/gold.json", "CHANGELOG.md"]) == []
    assert changelog.missing_entry(["bigquery/schemas/bronze.json", "README.md"]) == []  # bronze is private


def test_checked_in_changelog_is_well_formed():
    text = changelog.CHANGELOG.read_text()
    assert changelog.problems(text) == []
    es = changelog.entries(text)
    assert "2026-12-05" in es
    for s, e in es.items():
        assert e["code"], f"entry {s} records no commit"
        assert f"<!-- generated:begin snapshot={s} -->" in e["body"]


def test_current_definitions_read_from_this_checkout():
    defs = changelog.definitions_at(None)
    assert set(defs) == {"silver", "gold"} and "ndc_wide" in defs["gold"]


def test_block_from_the_sample_data(data):  # noqa: F811
    b = changelog.block_for(data, date(2026, 11, 29), None)
    assert "**Data compared with 2026-11-22:**" in b and "- 1 new package" in b
    with pytest.raises(changelog.ChangelogError):
        changelog.block_for(data, date(2026, 11, 30), None)


def test_cli_prints_the_block_and_checks(built, capsys):
    cli.main(["--data", str(built), "-q", "release-notes", "2026-11-29", "--since", "HEAD"])
    out = capsys.readouterr().out
    assert out.startswith("<!-- generated:begin snapshot=2026-11-29 -->")
    assert "**Table definitions since `HEAD`:** no change." in out
    with pytest.raises(SystemExit) as e:
        cli.main(["-q", "changelog-check"])
    assert e.value.code == 0
    with pytest.raises(SystemExit) as e:
        cli.main(["-q", "changelog-check", "--snapshot", "2026-12-21"])
    assert e.value.code == 1


def test_a_snapshot_with_only_medicaid_files_gets_its_block(tmp_path):
    """The change report waits for FDA package files; the changelog entry for such a snapshot cannot."""
    full = tmp_path / "full"
    _raw(full)
    root = tmp_path / "data"
    for when in (PRE, BASE, REFRESH):
        (root / "raw").mkdir(parents=True, exist_ok=True)
        shutil.copytree(full / "raw" / when.isoformat(), root / "raw" / when.isoformat())
        pipeline.build_snapshot(root, when, gold=when >= BASE)
    b = changelog.block_for(root, REFRESH, None)
    assert f"**Data compared with {BASE.isoformat()}:**" in b
    assert "- 1 Medicaid utilization quarter loaded" in b
