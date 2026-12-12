# Experimental protocol

Status: proposed, 2026-12-11. No implementation, tests or benchmarks have been run.

## Architecture and threat model

Use official MCP SDK as the candidate protocol shell, a standard verifier for externally issued access tokens, and application-owned membership and operation policy. Treat (issuer, subject) as the principal key; membership is a relation between a principal and tenant. Explicit tenant selection is untrusted until authorized. Enforce tenant scope at the data-access boundary as well as the tool boundary. Never derive permissions from a caller-supplied header, email, session ID or unverified token claim.

Default to sessionless operation if supported by the selected SDK and protocol revision; validate current specification and client compatibility before implementation. If legacy sessions are required, bind them to principal and tenant and reauthorize each request. No authorization server or bespoke cryptography.

Threats: wrong-resource token, cross-tenant reads and writes, guessed IDs, stale membership, scope escalation, concurrent context leakage, confused deputy, misconfiguration, and accidental credential logging. Out of scope: full production deployment, comprehensive penetration testing, billing, provisioning, and distributed revocation.

## Experimental arms

A: official SDK transport/auth integration + standard verifier + common tenant policy.
B: custom resource-server adapter + equivalent standard verifier and the same policy. Build the minimum comparator only after A works; no custom crypto.
C: pure policy core (diagnostic baseline, not an equivalent end-to-end transport).

Use identical synthetic fixture, operation, token verification behavior and membership store for A/B. Evaluate only supported protocol versions and document divergences. Keep workload and runtime settings fixed. Do not benchmark fake authentication against real authentication as equivalent.

## Test fixture and oracle

Alice belongs to A and B; Bob belongs to B only; an unapproved principal has no memberships; another issuer presents the same subject string. Each tenant holds distinct synthetic objects with overlapping local IDs. Specify expected decisions independently of implementation.

| Case | Expected |
|---|---|
| Alice reads A or B with permission | Allow selected tenant only |
| Bob reads A, including guessed object ID | Deny |
| Unapproved principal or same subject from untrusted issuer | Deny |
| Missing operation permission | Deny |
| Membership removed with same unexpired token | Next request denied |
| Store unavailable | Fail closed |
| Concurrent A/B requests | No context/data leakage |
| Invalid, expired, wrong issuer or wrong audience token | Deny (real verifier phase) |
| Legacy session replay across principals/tenants | Deny if supported |
| Audit event | Principal, tenant, operation and decision; no tokens |

Test-only injected verifier must not be selectable in production. Real JWT phase uses local synthetic signing keys, verified resource audience, expiry, issuer and permitted algorithms; check key rotation and current advisories. Do not copy configured audience into verified token metadata without checking it. Membership removal differs from issuer-side token revocation: document bounded token lifetime and stronger revocation alternatives. Long-lived tasks/streams require a separate policy.

## Measurements

Correctness first: case-level expected vs actual, false allows/denials, coverage and failure modes. Require zero false allows in the declared suite; this does not prove absence of vulnerabilities. Report application-owned auth code LOC by fixed counting rule, dependencies and configuration burden; distinguish shared library code from owned code. For comparable end-to-end requests record p50/p95 latency, throughput and error counts; specify warmup, repetitions, concurrency, hardware, Python/SDK versions and commit. Preserve raw samples and uncertainty; avoid extrapolating to production.

Proposed results manifest: schema_version, experiment_id, run_id, UTC timestamp, git_commit, dependency_lock_hash, protocol_version, arm, fixture_version, environment, commands, test_cases, latency_samples_ms, summary and limitations. No credential material. Reproducibility instructions and machine-readable results precede website claims.

## Milestones and gates

1. Owner-approved implementation PR: isolated uv project, official SDK candidate, test-only verifier, one synthetic read-only tool, per-request membership and permission checks, concurrency and revocation tests, redacted audit evidence, CI. No deployment.
2. Real verifier and local synthetic issuer: discovery, resource binding, signature and expiry checks, interoperability and negative tests. Recheck versions and licenses. No public service until security review.
3. Equivalent comparator and controlled benchmark; preserve negative results.
4. Static website and reproducibility package. Owner separately approves publication.

If an isolated policy-only first PR is materially safer or smaller, propose that change explicitly and document that OAuth integration is deferred. Do not silently substitute a documentation PR for implementation.
