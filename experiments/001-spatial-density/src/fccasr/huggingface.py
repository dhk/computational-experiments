"""Stage the gold tables for a Hugging Face dataset upload, with its dataset card.

    uv run fccasr --data <data root> hf-stage --out <empty folder> --repo <org/name>

Copies ``<data>/gold/*.parquet`` to ``<out>/data/asr/`` and ``<data>/uls/gold/*.parquet``
to ``<out>/data/uls/``, then writes ``<out>/README.md`` and the agent files (``llms.txt``, ``agents/``;
see :mod:`fccasr.agent_docs`). It uploads nothing.

* A table with no rows is left out of the files and the card's ``configs`` (issue #65):
  ``datasets.load_dataset`` cannot read a Parquet file whose only row group is empty.
  BigQuery keeps such a table, empty, with its schema. The card lists what was left out.
* The card's prose comes from ``bigquery/dataset.yml`` and its column tables from
  ``columns.yml``/``uls_columns.yml``: the same text BigQuery shows (issue #67).
* It refuses to stage, and says why, if gold could expose a person: a contact or
  personal-name column, an owner or licensee name where the type is Individual
  or not given, or one that holds an email address, a phone number or a PO box.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

from . import columns as asr_columns
from . import agent_docs, contact, release_text
from .bigquery import DEFAULT_PROJECT, GOLD_DATASET, bq_type
from .gold import GOLD_TABLES as ASR_GOLD
from .uls import columns as uls_columns
from .uls.gold import GOLD_TABLES as ULS_GOLD

CARD_TEMPLATE = Path(__file__).resolve().parents[2] / "huggingface" / "card.md"
DEFAULT_CONFIG = "dim_structure"
# Card order: the default config first, then dimensions before facts.
ASR_TABLES = ("dim_structure", "dim_owner", "dim_status", "dim_date",
              "fact_registration_snapshot", "fact_registration_change")
ULS_TABLES = ("uls_dim_licence", "uls_bridge_structure_location", "uls_fact_antenna_snapshot",
              "uls_fact_microwave_path")
assert set(ASR_TABLES) == set(ASR_GOLD) and set(ULS_TABLES) == set(ULS_GOLD)
PRIVATE_COLUMNS = {"phone", "fax", "email", "internet_address", "street_address", "po_box", "attention_line",
                   "first_name", "mi", "last_name", "suffix"}
EMPTY_REASON = ("no rows in this release; change history appears once two comparable snapshots "
                "have been built. BigQuery keeps the empty table with its schema.")


@dataclass
class Table:
    name: str
    group: str  # "asr" or "uls"
    source: Path
    rows: int
    bytes: int = 0
    staged: bool = True
    reason: str = ""

    @property
    def path(self) -> str:
        return f"data/{self.group}/{self.name}.parquet"


@dataclass
class Staged:
    out: Path
    tables: list[Table]
    asr_snapshot: str
    uls_snapshot: str
    facts: dict = field(default_factory=dict)

    @property
    def included(self) -> list[Table]:
        return [t for t in self.tables if t.staged]

    @property
    def omitted(self) -> list[Table]:
        return [t for t in self.tables if not t.staged]


def gold_files(data: Path) -> dict[str, tuple[str, Path]]:
    files = {t: ("asr", Path(data) / "gold" / f"{t}.parquet") for t in ASR_TABLES}
    files |= {t: ("uls", Path(data) / "uls" / "gold" / f"{t}.parquet") for t in ULS_TABLES}
    return files


def _q(con, sql: str):
    return con.sql(sql).fetchall()


def privacy_problems(paths: dict[str, Path]) -> list[str]:
    con = duckdb.connect()
    problems = []
    for name, path in paths.items():
        if bad := sorted(set(pq.read_schema(path).names) & PRIVATE_COLUMNS):
            problems.append(f"{name} has private columns {bad}")
    [(n,)] = _q(con, f"""select count(*) from read_parquet('{paths["dim_owner"]}')
                         where entity_name is not null
                           and (nullif(upper(trim(entity_type_code)), '') is null
                                or upper(trim(entity_type_code)) = 'I')""")
    if n:
        problems.append(f"dim_owner shows {n} names of owners whose entity type is Individual or not given")
    [(n,)] = _q(con, f"""select count(*) from read_parquet('{paths["uls_dim_licence"]}')
                         where licensee_name is not null
                           and (nullif(upper(trim(licensee_applicant_type_code)), '') is null
                                or upper(trim(licensee_applicant_type_code)) = 'I')""")
    if n:
        problems.append(f"uls_dim_licence shows {n} names of licensees whose applicant type is Individual or not given")
    for table, col in (("dim_owner", "entity_name"), ("uls_dim_licence", "licensee_name")):
        [(n,)] = _q(con, f"select count(*) from read_parquet('{paths[table]}') where {contact.holds_contact(col)}")
        if n:
            problems.append(f"{table} shows {n} names that hold an email address, a phone number or a PO box")
    return problems


def release_facts(paths: dict[str, Path], uls_snapshot) -> dict:
    """Numbers the card states about this release, computed from the files themselves."""
    con = duckdb.connect()
    p = {k: f"read_parquet('{v}')" for k, v in paths.items()}
    facts = {}
    [(facts["asr_names_withheld"],)] = _q(con, f"""select count(*) from {p['dim_owner']}
        where nullif(upper(trim(entity_type_code)), '') is null or upper(trim(entity_type_code)) = 'I'""")
    [(facts["uls_names_withheld"],)] = _q(con, f"""select count(*) from {p['uls_dim_licence']}
        where nullif(upper(trim(licensee_applicant_type_code)), '') is null
           or upper(trim(licensee_applicant_type_code)) = 'I'""")
    facts["match_quality"] = _q(con, f"""select match_quality, count(*) from {p['uls_bridge_structure_location']}
        where snapshot_date = '{uls_snapshot}' group by 1 order by 2 desc, 1""")
    [(facts["snapshot_rows_without_owner"],)] = _q(con, f"""select count(*) from {p['fact_registration_snapshot']} f
        where not exists (select 1 from {p['dim_owner']} o where o.owner_sk = f.owner_sk)""")
    [(facts["antenna_rows_without_licence"],)] = _q(con, f"""select count(*) from {p['uls_fact_antenna_snapshot']} a
        where not exists (select 1 from {p['uls_dim_licence']} l where l.licence_sk = a.licence_sk)""")
    [(facts["antenna_rows_without_location"],)] = _q(con, f"""select count(*) from {p['uls_fact_antenna_snapshot']} a
        where not exists (select 1 from {p['uls_bridge_structure_location']} b
                          where b.snapshot_date = a.snapshot_date
                            and b.unique_system_identifier = a.unique_system_identifier
                            and b.location_number = a.location_number)""")
    facts["azimuth_codes"] = _q(con, f"""select azimuth_code, count(*) from {p['uls_fact_antenna_snapshot']}
        where snapshot_date = '{uls_snapshot}' group by 1 order by 2 desc, 1""")
    return facts


def stage(data: Path, out: Path, repo: str, tag: str | None = None, manifest: Path | None = None,
          template: Path = CARD_TEMPLATE) -> Staged:
    data, out = Path(data), Path(out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty")
    files = gold_files(data)
    if missing := [str(path) for _, path in files.values() if not path.exists()]:
        raise SystemExit("missing gold files, run the rebuilds first:\n  " + "\n  ".join(missing))
    paths = {name: path for name, (_, path) in files.items()}
    if problems := privacy_problems(paths):
        raise SystemExit("not staged, gold could expose people:\n  " + "\n  ".join(problems))

    snap = lambda t: duckdb.sql(f"select max(snapshot_date) from read_parquet('{paths[t]}')").fetchone()[0]  # noqa: E731
    asr_snap, uls_snap = snap("fact_registration_snapshot"), snap("uls_fact_antenna_snapshot")
    if asr_snap is None or uls_snap is None:
        raise SystemExit("gold has no snapshot rows; nothing to stage")
    out.mkdir(parents=True, exist_ok=True)
    tables = []
    for name, (group, src) in files.items():
        t = Table(name, group, src, pq.read_metadata(src).num_rows)
        if t.rows == 0:
            t.staged, t.reason = False, EMPTY_REASON
        else:
            dest = out / t.path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
            t.bytes = dest.stat().st_size
        tables.append(t)
    staged = Staged(out, tables, str(asr_snap), str(uls_snap), release_facts(paths, uls_snap))
    if manifest:
        shutil.copyfile(manifest, out / "release-manifest.json")
    tag = tag or f"snapshot-{staged.asr_snapshot}"
    (out / "README.md").write_text(render_card(staged, repo, tag, bool(manifest), template), encoding="utf-8")
    agent_docs.write(staged, repo, tag, bool(manifest))
    return staged


def size_category(n: int) -> str:
    for limit, label in ((1e3, "n<1K"), (1e4, "1K<n<10K"), (1e5, "10K<n<100K"), (1e6, "100K<n<1M"),
                         (1e7, "1M<n<10M"), (1e8, "10M<n<100M"), (1e9, "100M<n<1B"),
                         (1e10, "1B<n<10B"), (1e11, "10B<n<100B"), (1e12, "100B<n<1T")):
        if n < limit:
            return label
    return "n>1T"


def describe(table: str, column: str) -> str:
    if table.startswith("uls_"):
        return uls_columns.describe("gold", table, column)
    return asr_columns.describe("gold", table, column)


def _configs(tables: list[Table]) -> str:
    out = []
    for t in tables:
        out += [f"- config_name: {t.name}", "  data_files:", "  - split: train", f"    path: {t.path}"]
        if t.name == DEFAULT_CONFIG:
            out.append("  default: true")
    return "\n".join(out)


def _inventory(s: Staged) -> str:
    rows = ["| Config | Source | Rows | Size | Contents |", "|---|---|---:|---:|---|"]
    for t in s.included:
        summary = " ".join(release_text.load()["tables"][t.name]["summary"].split())
        rows.append(f"| [`{t.name}`](#{t.name}) | {t.group.upper()} | {t.rows:,} | "
                    f"{t.bytes / 1e6:,.1f} MB | {summary} |")
    if s.omitted:
        rows += ["", "Not in this release: " + "; ".join(f"`{t.name}` ({t.reason})" for t in s.omitted)]
    return "\n".join(rows)


def _reference(s: Staged, has_column=release_text.bigquery_has_column) -> str:
    out = []
    for t in s.included:
        schema = pq.read_schema(t.source)
        cols = ["| Column | Type | Description |", "|---|---|---|"]
        cols += [f"| `{f.name}` | {bq_type(f.type)} | {describe(t.name, f.name).replace('|', chr(92) + '|')} |"
                 for f in schema]
        out += [f"### {t.name}", "", release_text.table_markdown(t.name, has_column=has_column), "",
                f"<details><summary>{len(schema)} columns</summary>", "", *cols, "", "</details>", ""]
    return "\n".join(out).rstrip()


def _counts(pairs) -> str:
    return ", ".join(f"{k or 'none'} {n:,}" for k, n in pairs)


def _gaps(s: Staged) -> str:
    f = s.facts
    return "\n".join([
        f"- **Structure links, ULS snapshot {s.uls_snapshot}:** {_counts(f['match_quality'])} locations.",
        f"- **Optional joins:** {f['snapshot_rows_without_owner']:,} `fact_registration_snapshot` rows have no "
        f"`dim_owner` row; {f['antenna_rows_without_licence']:,} `uls_fact_antenna_snapshot` rows have no "
        f"`uls_dim_licence` row; {f['antenna_rows_without_location']:,} antenna rows have no "
        "`uls_bridge_structure_location` row. The examples use left joins.",
        f"- **Azimuth codes, ULS snapshot {s.uls_snapshot}:** {_counts(f['azimuth_codes'])} antennas.",
    ])


def _citation(s: Staged, repo: str, tag: str) -> str:
    c = release_text.load()["citation"]
    year = s.asr_snapshot[:4]
    return "\n".join(["```bibtex", f"@misc{{{c['key']}_{s.asr_snapshot.replace('-', '_')},",
                      f"  author = {{{c['author']}}},", f"  title = {{{c['title']}}},",
                      f"  year = {{{year}}},", f"  publisher = {{{c['publisher']}}},",
                      f"  howpublished = {{\\url{{https://huggingface.co/datasets/{repo}}}}},",
                      f"  note = {{Release {tag}; FCC ASR snapshot {s.asr_snapshot}, ULS snapshot {s.uls_snapshot}}}",
                      "}", "```"])


def render_card(s: Staged, repo: str, tag: str, has_manifest: bool = False,
                template: Path = CARD_TEMPLATE) -> str:
    spec = release_text.load()
    if DEFAULT_CONFIG not in {t.name for t in s.included}:
        raise SystemExit(f"the default config {DEFAULT_CONFIG} has no rows")
    staged_columns = {t.name: set(pq.read_schema(t.source).names) for t in s.included}

    def has_column(ref: str) -> bool:
        table, _, column = ref.partition(".")
        return column in staged_columns.get(table, set())

    sec = {x["key"]: release_text.section_markdown(x, has_column) for x in spec["sections"]}
    manifest = ("- **Release manifest:** [`release-manifest.json`](release-manifest.json) (file hashes, "
                "row counts, source archives)\n" if has_manifest else "")
    values = {
        "title": spec["title"],
        "summary": " ".join(spec["summary"].split()),
        "size_category": size_category(sum(t.rows for t in s.included)),
        "configs": _configs(s.included),
        "asr_snapshot": s.asr_snapshot,
        "uls_snapshot": s.uls_snapshot,
        "repo": repo,
        "tag": tag,
        "bq_dataset": f"{DEFAULT_PROJECT}.{GOLD_DATASET}",
        "manifest": manifest,
        "inventory": _inventory(s),
        "reference": _reference(s, has_column),
        "gaps": _gaps(s),
        "asr_names_withheld": f"{s.facts['asr_names_withheld']:,}",
        "uls_names_withheld": f"{s.facts['uls_names_withheld']:,}",
        "citation": _citation(s, repo, tag),
        **{f"section:{k}": v for k, v in sec.items()},
        **{f"heading:{x['key']}": x["heading"] for x in spec["sections"]},
    }
    card = Path(template).read_text(encoding="utf-8")
    for key, value in values.items():
        card = card.replace("{{" + key + "}}", value)
    if "{{" in card:
        start = card.index("{{")
        raise ValueError(f"unfilled placeholder in {template.name}: {card[start:card.index('}}', start) + 2]}")
    return card
