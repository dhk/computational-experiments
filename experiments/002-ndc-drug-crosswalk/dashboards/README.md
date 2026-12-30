# Dashboards for the six test cases

Design note 001, section 9, lists six dashboards that each test one thing a dashboard tool has to
get right on this data. Two tools are tried:

- `evidence/`: the public demos, a static site built with [Evidence](https://evidence.dev)
  (the static "legacy" release, 40.1.8, MIT). It costs nothing per visitor and never queries
  BigQuery at view time.
- `metabase/`: a private test bench, Metabase's open-source edition reading BigQuery, to see how a
  point-and-click BI tool handles the same six cases. Its README has the run steps and a findings table.

The tool comparison behind this choice (Dec 26, 2026) is in DHK's Claude Doc "Dashboard tools for
the NDC test cases".

## Build the Evidence site

From the experiment folder:

```bash
uv run ndcx dashboards-prep --out dashboards/evidence/data   # pinned Hugging Face release
cd dashboards/evidence
npm ci
npm run sources
npm run build      # fails on any query error; the site is in build/
npm run dev        # or: a local preview at http://localhost:3000
```

`dashboards-prep --source <folder>` reads a local gold folder instead, such as a trial build.
CI (`.github/workflows/exp002-dashboards.yml`) runs the same steps on every pull request that
touches these files and keeps the built site as an artifact. Nothing is deployed from here.

The site is built for https://drugs.dhk.io/dashboards/ (`deployment.basePath` in
`evidence.config.yaml`; the Medicaid map's GeoJSON address carries the same prefix). `static/.htaccess`
turns the drug site's PHP front controller off under that path. dhk/drugs
`scripts/deploy-dashboards.sh --build <abs path to build/>` puts it live, dry run first;
publishing is DHK's yes.

Evidence's build uses DuckDB-WASM, which downloads DuckDB's Parquet extension from
extensions.duckdb.org the first time; a machine without that host can't run `npm run sources`.

## Findings so far

- Evidence's `USMap` turns a missing value into 0 in its tooltip, so a fully suppressed state
  would read as zero spend. The Medicaid page uses `AreaMap` with a status layer instead.
- Evidence's `AreaMap` doesn't add the base path to `geoJsonUrl`, so the page gives the full
  `/dashboards/us-states.json`.
- Evidence 40.1.8 pins exact peer versions (TypeScript 5.4.2, Svelte 4.2.19, Vite 5.4.21), so
  `package.json` lists them; npm refuses to install otherwise.
- Class membership uses the current version: the SCD2 dates are when the pipeline first saw a
  row (weekly snapshots since December 2026), so an as-of join on them drops older NADAC prices.
