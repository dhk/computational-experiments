# Prior art and reuse — preliminary design addendum

Status: proposed; 2026-12-14. Applies to draft PR #114. No benchmark or production claims.

## Adopt, adapt, defer
- Adopt maintained MCP SDK, with client interoperability and protocol version verified in P0: https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2026-07-28/index.mdx.
- Adopt DuckDB Python API for local pinned fixtures; no arbitrary SQL or filesystem/network access from caller: https://duckdb-mcp.readthedocs.io/en/latest/guides/security/.
- Evaluate BigQuery read-only API/MCP as comparator or execution adapter, retaining application-owned budgets and allowlists: https://docs.cloud.google.com/bigquery/docs/use-bigquery-mcp.
- Support future dbt/MetricFlow and Cube providers, do not build a general metric compiler: https://docs.getdbt.com/docs/dbt-ai/about-mcp and https://cube.dev/use-cases/semantic-layer.
- Borrow OpenMetadata catalogue concepts; defer operating full catalogue: https://docs.open-metadata.org/v1.12.x/how-to-guides/mcp/connect.
- Reference Croissant dataset metadata instead of duplicating it: https://mlcommons.org/working-groups/data/croissant/. Keep expertise and executable methods separate.

## Internal reuse
Wingman evidence.py (blob 4e844576276e20e9b2434ea8e7781a6167bbfc2a) validates textual evidence; use its admission principle, not string matching for numeric claims. MCP template static bearer gate is single-user only; reuse scaffold patterns, not authentication. Experiment 005 policy.py (blob f5f596bbcc87da4404ad011e4573d46db46432c5) mints an authorized scope required by the data layer; adapt the pattern and negative tests, checking actual SDK and license compatibility.

## First methods (schema-grounded candidates)
FCC fact_registration_snapshot: count distinct non-null registration_number at pinned snapshot_date and optional status_code. State requires validated dimension join. No coverage inference. Drugs fact_package_snapshot and dim_package: string ndc11 and pinned snapshot, package_sk join to as-of dimension. Current-only bridge_ndc_ingredient is not historical; MED-RT links are not FDA-approved indications; NADAC is not retail price. These are repository schemas, not verified deployed objects.

## Design refinement
Use three separately versioned references: dataset metadata, semantic expertise, executable methods. P1 should compare deterministic keyword ranking with client-led tool selection; baseline direct provider tools remains the control. No vector store, server LLM, unrestricted query execution or new warehouse initially. Freeze expected results and adversarial cases before evaluation. Prior-art review is preliminary; actual release access, license compatibility, runtime benchmarking, and owner review remain outstanding.
