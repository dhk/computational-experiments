# Hugging Face release

How one snapshot's gold layer goes to the Hugging Face dataset `davehk/ndc-drug-crosswalk`
(picked 2026-12-13, see `docs/design/002-release-decisions.md`). BigQuery stays the home
for silver and gold; Hugging Face gets gold only, as one Parquet file per table, with a
dataset card and AI agent docs (Doc Watson 0.3.0, the same shape as Experiment 001).

Every step marked **STOP** needs DHK's yes. Staging and checking only write to a local
folder or read from the Hub.

## What `hf-stage` writes

```
<stage>/
  README.md                  dataset card: configs, tables, keys, rules, sources, licence, citation
  release-manifest.json      snapshot, tag, transform commit, each file's rows and SHA-256
  llms.txt                   short entry point for AI agents, pinned to the tag
  agents/CONTEXT.md          tables, keys, joins, rules and worked questions with their results
  agents/semantics.json      the same as machine-readable JSON (format ndcx-agent-context v1)
  data/<table>.parquet       one file per non-empty gold table
```

It refuses, and writes nothing, when:

- the output folder is not empty;
- the gold files' latest snapshot is not the one asked for (so a half-built or stale
  data folder can't be staged under a new date);
- any gold code column holds a CPT-shaped code;
- any gold column has no description in `ndcx/columns.py`;
- a primary key the card documents doesn't hold (duplicates or nulls);
- any worked question fails to run.

Empty tables are left out and listed under "Not in this release" in the card and the
manifest, as in Experiment 001. Column descriptions are the same text BigQuery carries.

## Steps on lobster

Use a worktree of its own, never `git checkout main` in a second worktree. The data folder
is the one NDC data folder in `ce-ndc`.

### 1. Worktree (once per branch or release)

```bash
git -C /home/dhk/src/computational-experiments fetch origin \
&& git -C /home/dhk/src/computational-experiments worktree add --detach /home/dhk/src/ce-ndc-hf origin/main
cd /home/dhk/src/ce-ndc-hf/experiments/002-ndc-drug-crosswalk && uv sync --extra dev && uv run pytest -q
```

To move it later: `git -C /home/dhk/src/ce-ndc-hf fetch origin && git -C /home/dhk/src/ce-ndc-hf switch --detach origin/main`.

### 2. BigQuery first

Hugging Face follows BigQuery. Check that BigQuery holds the same snapshot as the local
build before staging. This only reads.

```bash
export D=/home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data
cd /home/dhk/src/ce-ndc-hf/experiments/002-ndc-drug-crosswalk
uv run ndcx --data "$D" bq-check <snapshot>
```

### 3. Stage

```bash
export D=/home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data
export STAGE=/home/dhk/data/hf-stage/ndc-$(date -u +%Y%m%dT%H%MZ)
cd /home/dhk/src/ce-ndc-hf/experiments/002-ndc-drug-crosswalk
uv run ndcx --data "$D" hf-stage <snapshot> --out "$STAGE" && echo "staged in $STAGE"
```

It prints each table's rows and size, the snapshot, the tag (`snapshot-<snapshot>`) and the
commit. Read `$STAGE/README.md` and `$STAGE/agents/CONTEXT.md` before going on.

### 4. Create the repo, private

**STOP: needs DHK's yes.** Once only.

```bash
uvx --from huggingface_hub hf repos create davehk/ndc-drug-crosswalk --repo-type dataset --private
```

### 5. Upload, private

**STOP: needs DHK's yes.** This uploads to the private repo. It does not make it public.

```bash
uvx --from huggingface_hub hf upload davehk/ndc-drug-crosswalk "$STAGE" . \
  --repo-type dataset --delete "data/**" \
  --commit-message "NDC gold snapshot <snapshot>"
```

`--delete "data/**"` removes Parquet files on the Hub that are not in this stage, so a
table that became empty since the last upload goes.

### 6. Check the Hub against the stage

This only reads. A private repo needs `HF_TOKEN` or the token saved by `hf auth login`.

```bash
cd /home/dhk/src/ce-ndc-hf/experiments/002-ndc-drug-crosswalk
uv run ndcx hf-check "$STAGE" --revision main
```

It compares the manifest's bytes, each file's SHA-256 with the one the Hub stores, checks
omitted tables are absent and no other Parquet file is there, and that the card and agent
files are present. **STOP** on anything but `hf-check OK`.

### 7. Tag the snapshot

**STOP: needs DHK's yes,** and only after step 6 says `hf-check OK`. The agent files and card
already point at this tag.

```bash
uvx --from huggingface_hub hf repos tag create davehk/ndc-drug-crosswalk \
  snapshot-<snapshot> --repo-type dataset --revision main \
  -m "NDC gold snapshot <snapshot>"
uv run ndcx hf-check "$STAGE" --revision snapshot-<snapshot>
```

`--revision main` is right only if nothing else was pushed after step 5.

### 8. Public

**STOP: needs DHK's yes.** A separate decision, not part of a weekly release. After it,
add a new tag for each snapshot; don't move a published one.
