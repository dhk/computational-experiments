# Experiment 008 — Portable, provenance-aware agent instructions

**Research question:** Can a single versioned policy generate actionable instructions for multiple agent environments without policy drift or leaking deployment context?

**Hypothesis:** Separating normative rules from deployment locators and surface adapters makes instructions more reproducible and reduces interpretation friction. Compare with manually copied standing instructions and platform-specific documents. Measure rule coverage, drift, reproducibility, retrieval failures and receipt completion. No field experiment or uptake result is claimed yet.

## Design

- `protocol.json`: generalized candidate policy based on v1.4 working practice, not a complete export of private operational documents. Proposed Git source of truth for normative rules after owner review and migration.
- `profiles/*.example.json`: synthetic Google Docs, Notion and GitHub profiles. Real deployment locators, actor registry, task state, connection inventories and receipts remain private, outside public Git. Never commit credentials.
- `render.py`: deterministic offline renderer. Same policy rules across surfaces, distinct instructions for retrieving destination documents. Git commit and SHA-256 digests bind the source, renderer, profile and individual output files to the render. No live API writes.
- Until explicit migration approval, the existing private operational protocol remains authoritative. Afterwards, deploy a reviewed Git version as a projection and keep mutable operational registry revisions independent of policy version.

## Run

From this folder in a clean committed checkout:

```sh
python render.py --profile profiles/google-docs.example.json --expect-version 1.4 --out /tmp/agent-google-docs
python render.py --profile profiles/notion.example.json --expect-version 1.4 --out /tmp/agent-notion
python -m unittest discover -s tests -v
```

Real profiles and generated outputs must stay outside the public checkout. The renderer refuses existing output directories. Profile fields: `surface`, `policy_url`, `bootstrap_url`, `coordination_url`, `knowledge_url`, `engineering_url`, `registry_url`, `receipt_url`. All locators must be authorized HTTPS URLs without embedded credentials. Example.invalid is reserved for synthetic inputs.

| Output | Purpose |
| --- | --- |
| protocol.md | Human-readable policy, changelog, links and provenance |
| protocol-contract.json | Machine-readable rules, deployment, provenance |
| bootstrap.md | Surface-specific onboarding and upgrade instructions |
| standing-instructions.md | Stable root pointer and version/queue-check obligation |
| enrollment-prompt.txt | Copy/paste instruction to retrieve the target doc/page/file |
| manifest.json | Policy version, Git commit, hashes for source, renderer, profile, outputs |

## Release and evaluation

1. Change the policy through a PR with version and changelog when semantics change; renderer-only changes need not bump policy version.
2. Review policy parity, privacy and tests. Merge only with owner approval.
3. Render from the clean approved revision with a separately held private profile.
4. Inspect outputs and obtain deployment approval, then paste into authorized destinations and verify readback/content and version. Native publishing adapters are future work; they must use revision guards, idempotent writes and readback.
5. Agents check the deployed authoritative projection at invocation and before handoffs, then return a versioned adoption receipt and matrix.
6. Reconcile failures without claiming deployment. Roll back by re-rendering the previous approved commit/profile.

Local tests measure deterministic rendering, rule coverage, distinct target wording, version propagation, validation and manifest verification. Next compare synthetic manual vs rendered instructions and test real Google Docs and Notion retrieval with authorized agents. Record actual access, persistence and blockers. Link research question to Open Research Ledger before substantive field trial.
