# Computational Experiments

A laboratory for answering computational questions through reproducible experiments.

The [Open Research Ledger](https://github.com/dhk/open-research-ledger) tracks research questions, evidence and publication decisions. This repository houses the executable experiments that test those questions.

## Experiments

| ID | Experiment | Research specification | Status |
|---|---|---|---|
| 001 | Incremental multiscale spatial density discovery | [Research Ledger #3](https://github.com/dhk/open-research-ledger/issues/3) | Planned |
| 002 | NDC–CMS drug crosswalk: a public, integrated drug dataset and dashboard testbed | [Research Ledger #4](https://github.com/dhk/open-research-ledger/issues/4) | In progress |
| 005 | Multi-tenant MCP by design | [Research Ledger #5](https://github.com/dhk/open-research-ledger/issues/5) | Planned — [charter](experiments/005-multi-tenant-mcp/README.md) |
| 007 | The Cherny Enlightenment Curve: do AI delegation habits lag model capability? | TBD | In progress — [charter](experiments/007-cherny-enlightenment-curve/README.md); instrument built and reviewed in [dhk/ai-applied](https://github.com/dhk/ai-applied/tree/main/cherny-enlightenment-curve), no real-user run yet |
| 008 | Portable, provenance-aware agent instructions | Proposed — research ledger linkage pending | Draft — [charter and renderer](experiments/008-portable-agent-instructions/README.md) |

Experiment 001 revisits an overlapping spatial grid approach developed in 2005, using the FCC Antenna Structure Registration dataset as a geographic point corpus. It will compare 100-, 10- and 3-mile square windows with conventional grids, H3, H3 neighborhood aggregation, K-means and MiniBatch K-means, measuring computational cost and discovery quality. No results or claims of novelty have been established.

## Worked examples

- [The Cherny Enlightenment Curve](worked-examples/enlightenment-curve/README.md): an interview and evidence-based assessment of how the owner's use of AI changed from 2024 to 2026. It is a case study, not one of the numbered experiments.

## Research principles

- State the research question, hypothesis, comparators and evaluation criteria before running experiments.
- Prefer reproducible measurements to anecdotes or claims. Record input provenance, dependency versions, random seeds, hardware and execution commands.
- Compare equivalent workloads and disclose methodological differences, uncertainty and limitations.
- Preserve raw results, including negative findings; distinguish observations from interpretation.
- Keep each experiment independently executable with isolated dependencies.
- Use public or explicitly authorized data; do not commit confidential material, credentials or unnecessary large datasets.
- Build in public: the repository should be intelligible without access to private conversations.

## Proposed layout

```text
experiments/
  001-spatial-density/
    README.md
    pyproject.toml
    src/
    tests/
    data/           # acquisition scripts and manifests
    benchmarks/
    results/
    paper/
framework/          # shared utilities, once demonstrated useful
templates/          # reusable experiment conventions
```

This is a proposed layout, not a claim that these paths have been implemented. Start with the first experiment; extract shared infrastructure only when subsequent experiments establish a need.

## Workflow

1. Link each experiment to a research question in Open Research Ledger.
2. Document the protocol and acceptance criteria in the experiment README.
3. Implement and test correctness before benchmarking.
4. Run small correctness and smoke tests in CI; run substantive performance comparisons on controlled, documented hardware.
5. Record measurements and publish a reproducible analysis, preferably with Quarto where appropriate.
6. Return findings to the Research Ledger and decide whether to publish, iterate or stop.

GitHub governs implementation and review. Google Drive may hold working research notes and literature synthesis; Todoist coordinates cross-agent handoffs. Keep durable technical decisions in the repository and link to relevant public research artifacts.

Retain the repository-template conventions where applicable: a living `HANDOFF.md` for current execution context, dated immutable snapshots in `docs/snapshots/`, and design rationale in `docs/design/`. Follow existing repository guidance in `CLAUDE.md` or `AGENTS.md` where present.

## Working on lobster with Claude Code

Pipelines run on lobster, where the data, `uv` and the Google Cloud sign-in live. Run one Claude Code session per experiment, each in its own worktree; [`CLAUDE.md`](CLAUDE.md) holds the rules every session follows (folders, `--data` paths, one heavy job at a time, the steps that wait for the owner's yes), and each experiment folder adds its own.

Start a session for one experiment by opening Claude Code in that experiment's folder, so both files load:

```bash
cd /home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk && claude
```

Swap in the worktree and folder from the table in `CLAUDE.md` for other experiments. Inside the session, `/remote-control` lets the session be reached and watched from the Claude apps.

`scripts/ce-run` runs a command, waits for a shared lock if it is marked `--heavy`, and appends a line to a run log every worktree shares, so any session can tell what has already run for a snapshot.

## Current status

Research charter initialized. No experiment implementation or benchmark results yet.

Next milestone: acquire and normalize the FCC dataset, implement overlapping-grid counting, and verify incremental updates against full recomputation before adding comparator algorithms.
