# Experiment 005: Multi-tenant MCP by design

Research specification: [Open Research Ledger #5](https://github.com/dhk/open-research-ledger/issues/5).
Tracking issue: [#101](https://github.com/dhk/computational-experiments/issues/101).

## Project promise

Make secure multi-user, multi-tenant MCP a repeatable engineering exercise rather than a bespoke security project.

Build a small, reproducible reference implementation that makes the distinction between authentication, authorization and tenant isolation explicit. Publish the architecture, runnable examples, negative tests, measured results and limitations so another engineer can reproduce the work.

## Research question

How much application-specific engineering is necessary to turn a standards-compliant MCP server into a trustworthy multi-tenant service?

## Hypothesis

A maintained MCP SDK and standard JWT verifier, combined with a thin application-owned tenant-policy boundary, can achieve the same tested isolation properties as a custom resource-server adapter with less application-owned protocol code. This is a hypothesis, not a result.

## Who benefits

Engineers building shared MCP services, application teams adopting agent interfaces and security reviewers who need evidence rather than assurances. The website should be useful even to people who do not adopt our implementation.

## Status

- [x] Prior-art synthesis and experiment charter.
- [~] First implementation PR: test-only authorization boundary (draft PR open; not merged). See [first PR and plan](docs/design/003-first-pr-and-plan.md).
- [ ] Real OAuth verifier integration and local interoperability tests.
- [ ] Controlled comparisons and reproducible results.
- [ ] Static educational website, reviewed before publication.

No experimental results or production-security claims exist yet. The first PR adds correctness tests against a fake verifier only.

Run the tests: `uv sync --locked --extra dev && uv run pytest -q` from this folder.

## Start here

- [Experimental protocol](docs/design/001-experimental-protocol.md)
- [Website and publication plan](docs/design/002-website.md)
- [Public source registry](docs/sources.md)
- [Implementation handoff](CLAUDE.md)

The first implementation milestone ends at an approved merged PR with CI evidence for tenant isolation. The larger experiment includes real OAuth and the evidence website. The documentation PR does not satisfy the first implementation milestone.

Request UUID: `6e8f2b9a-4c71-48d3-a527-3b90f1c6e248`.

## License and data

Use synthetic identities and resources only. Determine code and documentation licensing consistently with the repository and upstream dependencies before publishing; record third-party notices. No production tokens, private code or real tenant records.
