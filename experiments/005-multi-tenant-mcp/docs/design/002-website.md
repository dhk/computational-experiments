# Website and publication plan

## Promise to the reader

Understand how a multi-tenant MCP service works, see exactly where authorization is enforced, and reproduce the evidence behind its design. No claims beyond the observed tests.

## Proposed experience

1. **The problem:** authentication identifies a caller; it does not grant tenant access.
2. **Architecture:** browser-readable diagram of client, SDK, verifier, membership/policy and tenant-scoped data.
3. **Try the model:** choose a synthetic principal, tenant, operation and membership state; show expected allow/deny and explanation. Label this a simulation, not a live OAuth service. No credential inputs or network calls.
4. **Evidence:** case matrix with expected/actual, run commit, SDK/protocol version, benchmark comparisons and limitations. Before verified results, display "Not run" instead of fabricated numbers.
5. **Build it:** links to source, dependency pins, commands, fixtures and documented security assumptions.
6. **Sources and change log:** public references, dated results and unresolved questions.

## Implementation

Generate a standalone static site from versioned public documentation and machine-readable results. Keep the renderer isolated under this experiment; use relative assets, accessible controls and keyboard navigation. Validate schema, links and rendering; refuse to label missing results as passing. Include a local preview and a deterministic build command, with no external trackers.

## Hosting

The existing repository's Pages site serves the FCC project. Do not replace or force-push its gh-pages branch, change DNS, or deploy without approval. Evaluate a separate hosting destination or coordinated multi-site publishing plan and document it before release. No public MCP endpoint is needed for the educational site.

## Release criteria

Verified reproducibility on a clean environment; accurate synthetic labels; sources and limitations; accessibility and mobile checks; no secrets/private source; owner-approved hosting and publication. Website work is subsequent to the first implementation milestone unless explicitly reprioritized.
