# Vendor extensions

Bring your own semantic layer, ontology or agent context to the Experiment 001
datasets, and get a view built from it. You choose what goes in your folder. This
project fixes only two things: which data a run can read, and the
[guidelines](GUIDELINES.md) that travel with what it produces.

## What you can read

| Layer | Tables | Read when |
|---|---|---|
| Gold | The 10 tables on the Hugging Face card and in BigQuery `fcc_wireless` | Always |
| Silver | The typed FCC record tables and SCD Type 2 histories in BigQuery `fcc_wireless_silver` | `stage: silver` |
| Bronze, raw | Contact details and the files as downloaded | Never |

Table and column meanings are in the release's `agents/CONTEXT.md` and
`agents/semantics.json` (pass `--context` to include them in your output), or in
`docs/data-dictionary.md` and `docs/uls-data-dictionary.md`.

Before your SQL runs, the inputs are checked again: no contact column, no person-name
part that is set, and no owner or licensee name where the type is Individual or not given. Your
SQL then runs in a DuckDB connection that can read exactly those files: no other file,
no network, no extensions, no settings changes.

## Add your folder

1. Branch from `main` (or fork, if you can't push here):
   `git switch -c vendor/<name> origin/main`.
2. Copy the example: `cp -r vendors/example-backhaul vendors/<name>`.
3. Edit `vendors/<name>/vendor.yml`:

   | Key | Required | Meaning |
   |---|---|---|
   | `name` | yes | The folder name: lowercase letters, digits, `-` or `_` |
   | `title` | yes | One line |
   | `maintainer` | yes | Your GitHub handle |
   | `description` | no | What your layer is for |
   | `stage` | yes | `gold`, or `silver` to also read silver |
   | `licence` | yes | Licence of your documents, such as `CC-BY-4.0` |
   | `documents` | one of these | Paths of your files, any format, copied byte for byte |
   | `views` | one of these | `name`, `sql` (a file holding one `select`), `description` |

4. Write your documents and views. Each view file holds exactly one `select` over the
   table names above. View names may not reuse a table name.
5. Check it: `uv run fccasr vendor-check <name>` (reads no data). CI runs every vendor
   folder against synthetic data on each pull request.

## Run it

From `experiments/001-spatial-density`, with the data root that holds gold (and
silver, for `stage: silver`):

```bash
uv run fccasr --data <data root> vendor-run <name> --out <empty folder> [--context <staged hf folder>]
```

On lobster this reads the full gold tables, so run it as a heavy job:
`../../scripts/ce-run --heavy uv run fccasr --data "$D" vendor-run <name> --out <folder>`.

It writes `<out>/<name>/`:

- `views/<view>.parquet`: one file per view.
- `docs/`: your documents, unchanged.
- `context/`: the release's `llms.txt` and `agents/` files, when `--context` is given.
- `GUIDELINES.md`: the fixed terms for anyone downstream.
- `run.json`: your manifest's hash, the commit, the engine, the ASR and ULS snapshot
  dates, the input tables your views name with their row counts, and each view's columns, rows, hash and SQL.

A run publishes nothing. Putting a vendor view in BigQuery, on Hugging Face or on the
map is the maintainer's decision, made separately.

## Worked example

[`example-backhaul`](example-backhaul/) treats a licensed microwave path with a
registered structure at both ends as a backhaul hop. It has a free-form context note
(`context.md`), a small Turtle vocabulary (`ontology.ttl`) and two views.
