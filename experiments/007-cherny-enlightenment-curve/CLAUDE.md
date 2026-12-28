# Experiment 007 — agent handoff

Read root CLAUDE.md and the experiment README. This is a software/method
experiment, like 005, not a public-data ingestion pipeline: BigQuery,
medallion layers, `--data` folders and data-load CLI conventions do not
apply. There is no CLI, no dataset and no heavy job. Branch/worktree, draft
PR and approval rules still apply.

## Where the source lives

The instrument — guide, prompt, skill, scoring script, evals, review — is
canonical in
[dhk/ai-applied](https://github.com/dhk/ai-applied/tree/main/cherny-enlightenment-curve)
(guide and prompt) and
[skills/cherny-enlightenment-curve](https://github.com/dhk/ai-applied/tree/main/skills/cherny-enlightenment-curve)
(skill). Do not copy the prompt or skill into this repository; link to them.
Changes to the instrument happen in ai-applied. This folder tracks the
experiment: charter, protocol, run evidence, results and the publish /
iterate / stop decision.

## Current state

Guide, prompt and skill built; prompt reviewed 25 December 2026 and all
seven review recommendations applied; three test situations rerun clean.
No real-user run yet, and no Open Research Ledger issue exists — the README
says TBD; do not invent an issue number.

## Next steps

1. First real-user run (DHK on one of his own projects is the obvious
   candidate), recorded against the evaluation criteria in the README.
2. Create the Open Research Ledger issue and link it from the README and the
   root experiments table.
3. Follow up retry experiments at their review dates; record outcomes,
   including negative ones.

## Rules

- The five-level scale is this project's interpretation, not Cherny's; every
  report and summary must keep that attribution.
- Evidence discipline is the point: configuration is not proof of use,
  unknown is not a low score, inferences are labeled, self-report does not
  count toward an overall score.
- Retrospective material is private by default. Exclude secrets and private
  conversations; ask separately before opening session transcripts; publish
  only what the person agrees to share.
- Draft PRs with Before / After / How. Merge only with explicit owner
  approval; no publication without approval.
