# AGENTS.md

Guidance for coding agents other than Claude Code (which reads `CLAUDE.md`). The
operating rules for this repository live in [`CLAUDE.md`](CLAUDE.md) and in each
experiment's own `CLAUDE.md`; this file does not repeat them. It holds the rules
Codex applies when it reviews a pull request.

## Code Review Rules

Review only the changes in the pull request. Flag a change as a high-priority issue
when it does any of the following.

### Data safety and privacy

- Commits data, credentials, `.env` files, service-account keys or files under any
  `data/` folder other than its README and `.gitignore`.
- Makes a bronze dataset, table or view public, or moves fields with contact details
  or other personal data into silver or gold.
- Edits a `suppressions.csv`, or changes which personal data is withheld, without the
  PR description saying the owner approved it.
- Deletes, moves or overwrites files under `raw/<snapshot>/`, or makes `rebuild`
  (which deletes bronze, silver and gold) reachable without an explicit `--data`.

### Google Cloud and BigQuery

- Adds a command that touches Google Cloud and acts without `--execute`; every such
  command must print what it would run and do nothing until `--execute` is passed.
- Drops, renames or retypes a column, or recreates a table that exists. `bq-sync`
  may only create missing tables, add nullable columns and set descriptions.
- Adds a column without a description in the experiment's `columns.py`.
- Grants public access, changes IAM, or creates datasets in code paths that run by
  default.

### Reproducibility and correctness

- Changes results, pipeline logic or acceptance criteria without tests that cover
  the change, or weakens, skips or deletes an existing test to make CI pass.
- Introduces nondeterminism (unseeded randomness, unordered output written to a
  published table, network fetches inside tests).
- Changes dependencies in `pyproject.toml` without updating that experiment's
  `uv.lock`, or adds a dependency to the repo root instead of the experiment.
- Couples one experiment to another's code or data folder; each experiment must stay
  independently executable.
- States a finding, benchmark result or claim of novelty in docs or READMEs that the
  committed results do not support.

### Repository conventions

- Adds an experiment without its `CLAUDE.md`, its
  `.github/workflows/exp<nnn>-tests.yml`, and its rows in the tables in `CLAUDE.md`
  and `README.md`.
- Adds a heavy command (`build`, `rebuild`, `uls-build`, `uls-rebuild`, `density`,
  large `bq-load`) to docs or scripts without routing it through
  `scripts/ce-run --heavy`.

Do not comment on formatting, naming or style unless it causes one of the problems
above.
