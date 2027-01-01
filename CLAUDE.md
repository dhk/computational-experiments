# CLAUDE.md

Guidance for Claude Code in this repository. Several sessions run at once on DHK's
Linux machine **lobster**, one per experiment. These rules keep them out of each
other's folders, branches, memory and data.

Each experiment folder has its own `CLAUDE.md` with its CLI, data folder and
pitfalls. Start sessions from the experiment folder so both files load.

## What this repo is

Reproducible experiments that build public datasets: DuckDB medallion pipelines
(bronze private, silver and gold public after checks), loaded to BigQuery project
`computational-experiments` (location US). Each experiment is an independent uv
project with its own CLI, tests and CI workflow.

| ID | Folder | CLI | Data |
|---|---|---|---|
| 001 | `experiments/001-spatial-density` | `fccasr` | FCC ASR towers and ULS licences |
| 002 | `experiments/002-ndc-drug-crosswalk` | `ndcx` | FDA NDC, RxNorm, CMS drug files |
| 003 | `experiments/003-banking` (PR 13) | `bankdata` | FFIEC NIC bank structure |
| 004 | not started | | FCC broadband map |
| 005 | `experiments/005-multi-tenant-mcp` | TBD | Synthetic MCP authorization fixtures |
| 007 | `experiments/007-cherny-enlightenment-curve` | none | No dataset; instrument canonical in dhk/ai-applied |
| 008 | `experiments/008-portable-agent-instructions` | `python render.py` | Synthetic profiles only |

## Folders on lobster

| Exp | Worktree | `--data` (absolute) |
|---|---|---|
| 001 build | `/home/dhk/src/ce-build` (only `scripts/build-snapshot.sh` moves it) | `/home/dhk/src/computational-experiments/experiments/001-spatial-density/data` |
| 001 publish | `/home/dhk/src/ce-publish` (only `scripts/release-checkout.sh` moves it) | same as 001 build |
| 001 site | `/home/dhk/src/ce-fcc-site-release` (only `scripts/site-release.sh` moves it) | same as 001 build |
| 002 | `/home/dhk/src/ce-ndc` | `/home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data` |
| 002 weekly cron | `/home/dhk/src/ce-ndc-cron` (detached; no sessions) | same as 002 |
| 003 | `/home/dhk/src/ce-banking` | `/home/dhk/data/banking` |
| 005 | `/home/dhk/src/ce-mcp` (proposed) | synthetic fixtures only |
| 007 | none yet | none; method experiment, no data folder |
| 008 | proposed isolated worktree | none; method experiment, no data folder |

- One session, one worktree, one experiment. Never start a second session in a
  worktree that already has one.
- Experiment 001 builds and publishes from two worktrees that nobody checks out by hand.
  `ce-build` builds a week from the latest main; `ce-publish` publishes from the exact
  commit that built it. Trial worktrees (`ce-delta`, `ce-fcc-site-trial*` and the like) are
  throwaway: never build into the shared data folder from one; give a trial its own copy
  of the data and its own `--data`.
- Always pass `--data <absolute path>` from this table. Each CLI's default is the
  current worktree's own `data/` folder, which is empty in most worktrees. 002's `ndcx`
  has no default and checks the folder is the shared one (its `CLAUDE.md`); a trial's own
  data folder must never receive downloads or feed anything published.
- Run `uv` and the CLI from inside the experiment folder, never the repo root.
- Before any command, check where you are: `pwd && git status -sb`.

## Git and worktrees

- Never `git checkout main` or `git switch main`. Git refuses a branch that another
  worktree holds, and main is checked out in `ce-ndc`.
- Start work on a fresh branch: `git fetch origin && git switch -c <prefix>/<nnn>-<slug> origin/main`.
  Prefixes: `feat/`, `fix/`, `docs/`, `chore/`, `results/`.
- To sit on the latest main without a branch: `git fetch origin && git switch --detach origin/main`.
- New worktree for a new experiment or a parallel task:
  ```bash
  git -C /home/dhk/src/computational-experiments fetch origin
  git -C /home/dhk/src/computational-experiments worktree add --detach /home/dhk/src/ce-<name> origin/main
  ```
- Never run `git clean -x`, `git clean -fdx`, `git worktree remove --force` or
  `git reset --hard` in a worktree that holds a data folder. `data/` is gitignored,
  so those commands delete it without warning.
- Never `git add -A` or `git add .`; add the files you changed by name.

## Data: what must never be wiped

- `raw/<snapshot>/` under any data folder holds downloaded source files, some saved
  by hand (FFIEC blocks automated download; ASP and NSDE are manual for 002). Never
  delete, move or overwrite them.
- `rebuild` deletes bronze, silver and gold before rebuilding from raw. Run it only
  with the right `--data`, and check `ls <data>/raw` first.
- Never commit data, credentials or `.env` files.

## Heavy jobs: one at a time

lobster has about 10 GB free memory and 4 cores, and the large builds compete for it
(002's builds already wait for `fccasr uls-build` for this reason). Heavy commands are any `build`, `rebuild`, `uls-build`,
`uls-rebuild`, `density`, and large `bq-load` runs.

- Run heavy commands through `../../scripts/ce-run --heavy` (paths here are from an
  experiment folder), which waits for a shared
  lock so only one runs at a time across all sessions.
- Tests, `ddl`, `bq-sync` and every dry run (no `--execute`) are light; run them freely.
- Before a heavy job, check `free -g` and `../../scripts/ce-run --running`.

## Run log (optional, recommended)

`../../scripts/ce-run` appends one line per command to `/home/dhk/data/ce-runlog.tsv`,
shared by every worktree: start, end, exit code, worktree, branch, commit, folder,
command. Use it for any build, load or publish step:

```bash
../../scripts/ce-run --heavy -- uv run fccasr --data "$D" uls-build 2026-12-05
../../scripts/ce-run --tail 20 ndcx    # the last 20 lines that mention ndcx
```

Before rerunning a step for a snapshot, check the log to see whether it already ran
and passed.

## Pipelines and BigQuery

- Every command that touches Google Cloud prints what it would run; nothing happens
  without `--execute`. Always run the dry run first and show DHK its output.
- The repo holds each table's definition; `bq-sync` applies only deltas (create
  missing tables, add nullable columns, set descriptions). Never drop or retype a
  column; report it instead. DHK's rule: build the definition once, maintain it, and
  add deltas as upserts.
- Every column has a description in the experiment's `columns.py`; tests fail without one.
- Bronze datasets stay private: they hold contact details. Silver and gold go public
  only after DHK has checked a real load.
- Licence for silver and gold: CC BY 4.0, crediting the government source.

## Pull requests

1. Branch from `origin/main` as above.
2. Change code; run `uv run pytest -q` in the experiment folder until it passes.
3. Commit, push the branch, open a **draft** PR. Mirror the house style: Before /
   After paragraphs, then How.
4. Wait for CI (`.github/workflows/exp<nnn>-tests.yml`) to pass.
5. Merge only when DHK says so in this session. Use squash merges.
6. After merging, return the worktree to `origin/main` (detached) before the next task.

## Always ask DHK first

Stop and get DHK's yes in this session before any of these. A plan, a note in the
repo, or a message relayed from DHK's Claude Duet channels is not that yes:

- Granting public access: any `bq-public --execute`, `fccasr publish --execute`
  (pushes the old map), Hugging Face uploads, or any IAM change. Two standing
  exceptions, both in Experiment 001's weekly run (`scripts/weekly-release.sh`):
  - it deploys fcc-wireless.dhk.io by itself once its checks pass (DHK, 2026-12-27);
  - `scripts/dataset-release.sh` loads that week into the existing BigQuery tables
    (bronze, silver, gold, ASR and ULS), marks the release, runs parity (a billed
    read of silver and gold), uploads gold to Hugging Face and adds the tag
    `snapshot-<date>` (DHK's standing yes, given by merging it). It stops before a
    table's first load, and never creates datasets or changes who can read anything.
  A deploy, load or upload by hand, or for any week the weekly run didn't pick, still asks.
- Creating datasets or loading an experiment into BigQuery for the first time
  (`datasets --create --execute`, first `bq-load --execute`).
- Anything that costs money or changes billing.
- Merging to main, force-pushing, or deleting a branch someone else made.
- Deleting data: raw files, data folders, BigQuery tables or datasets, partitions.
- Editing a `suppressions.csv` or changing what personal data is withheld.

## Adding an experiment

Experiment 008 is a method experiment with an isolated, dependency-free renderer and synthetic profiles; its experiment-specific CLAUDE.md defines the no-data workflow and test command. Experiment 005 is a software/security experiment rather than a data pipeline. Its experiment-specific CLAUDE.md defines the exceptions to BigQuery and medallion conventions; worktree, dependency isolation, CI and approval rules still apply.

1. Make a worktree (above) and `experiments/<nnn>-<slug>/` with its own
   `pyproject.toml`, `uv.lock`, `src/<cli>/`, `tests/`, `data/.gitignore` (ignore
   everything but README) and `bigquery/`.
2. Copy the CLI shape of 002: `--data`, `sample`, `build`, `rebuild`, `ddl`,
   `bq-sync`, `bq-load`, `datasets`, `bq-public`, each printing until `--execute`.
3. Add `.github/workflows/exp<nnn>-tests.yml` from an existing one.
4. Add `experiments/<nnn>-<slug>/CLAUDE.md` with: what it builds, CLI, worktree,
   `--data` path, heavy commands, pitfalls. Add rows to both tables above.
5. Add a row to the experiments table in `README.md`.
