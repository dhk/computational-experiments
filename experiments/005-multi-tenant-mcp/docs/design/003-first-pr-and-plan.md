# First implementation PR: scope, verification and follow-on plan

Status: 2026-12-12. Tests below were run locally and in CI; nothing else has been measured.

## Dependency review (2026-12-12)

- Python SDK `mcp==2.3.0` (PyPI, released 2026-10-02, latest at review), pinned exactly; hashes in `uv.lock`. Python 3.12.
- Advisory [GHSA-w4fh-qvv9-3v23](https://github.com/advisories/GHSA-w4fh-qvv9-3v23): affects 2.0.0 to 2.1.1; patched in 2.2.0. Upgrading is not enough: the fix needs `validate_token_resource=True` and a verifier that sets `AccessToken.resource` from a checked audience. This PR sets the former and tests the SDK's rejection of wrong or missing resource. The real audience check belongs to milestone 2.
- Transport: sessionless (`stateless_http=True`, `json_response=True`), so there is no session to bind and every request is authorized afresh. Client compatibility with the 2026-07-28 revision is not yet verified.
- Not reviewed here: the SDK's own transitive licences (record third-party notices before publication).

## What the first PR does

Arm A skeleton: official SDK transport and bearer-auth middleware, an injected `TokenVerifier`, application-owned policy, one synthetic read-only tool (`read_object`).

- Principal is `(issuer, subject)` from the verified token only; tenant in the request is untrusted until `authorize` allows it.
- `authorize` is called on every request, reads membership live, fails closed, emits one audit event, and is the only source of a `TenantScope`. The data layer requires a scope, so tenant isolation is enforced at data access as well as at the tool.
- Denials return one generic message; the reason goes to the audit event only.
- The fake verifier lives in `tests/`, not in the package. `build_server` refuses any verifier type not in `REGISTERED_VERIFIER_TYPES` (empty in this PR) unless `MCPTENANCY_ALLOW_TEST_VERIFIER=1`.
- `TenantObjects.read` also checks that the scope's operation is `objects:read`, so a scope minted for another operation cannot read.

## Limitations

- Fake authentication only: no signatures, expiry or issuer discovery are tested. The SDK's resource-binding check is exercised through the fake verifier's declared audience, which is not evidence the real check works.
- In-process ASGI tests; no network, no real client, no protocol-version matrix.
- Membership removal is checked per request; issuer-side token revocation and long-lived streams are not covered.
- Concurrency test shows no leakage across 240 interleaved requests in one event loop; it is not a proof.
- Audit events go to an in-memory sink; no durable or tamper-evident log.
- Tokens from an untrusted issuer pass transport authentication and can list tools; only `read_object` calls are denied. Listing is not tenant-scoped data, but it is not gated either.
- Audit covers authorization decisions only. Transport-level 401s (missing, invalid or wrong-audience tokens) and tool-argument validation failures emit no audit event.
- The registered-verifier check guards against accidental misconfiguration; it is not a defence against someone who controls the process environment or code.
- One tool, one permission, two tenants. No writes.

## Follow-on PRs, dependency order

1. Real JWT verifier and local synthetic issuer (own keys): signature, `aud`, `exp`, `iss`, allowed algorithms, key rotation, protected-resource metadata; recheck versions. Needs 0.
2. Real MCP client interoperability test over loopback HTTP; protocol-version check. Needs 1.
3. Arm B custom resource-server adapter with the same policy and fixture; correctness parity suite. Needs 1.
4. Results manifest and benchmark harness (warmup, repetitions, raw samples, LOC counting rule). Needs 3.
5. Static website renderer and reproducibility package; publication and hosting reviewed separately. Needs 4.
