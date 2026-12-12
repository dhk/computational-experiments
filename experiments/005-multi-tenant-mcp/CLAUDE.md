# Experiment 005 — agent handoff

Read root CLAUDE.md and the experiment README/design protocol. This is a software/security experiment, not a public-data ingestion pipeline: BigQuery, medallion layers and data-load CLI conventions do not apply. Preserve the independent uv project, isolated tests, branch/worktree and CI conventions.

Start from a separate worktree (proposed /home/dhk/src/ce-mcp; verify availability). Use a fresh feature branch from current origin/main. Do not touch other experiments or the existing FCC Pages branch.

Read issue #101 and research ledger #5. Verify SDK/API/version/advisory details against current public sources, identify the smallest dependency-ordered PR sequence, and implement only the first owner-approved implementation PR. Add pyproject.toml, uv.lock, src, tests and experiment-specific CI when implementing; no empty placeholder code is needed. Run uv run pytest -q inside this experiment once setup exists. No production exposure, credentials, private source or external service calls. Synthetic fixtures only.

Use draft PRs with Before / After / How and report actual tests run. Merge only with explicit owner approval; no publication or cloud resources without approval. Request UUID: 6e8f2b9a-4c71-48d3-a527-3b90f1c6e248.
