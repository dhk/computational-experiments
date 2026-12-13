# Public drug information site: design and build brief

- **For:** Claude Duet (implementation)
- **Experiment:** 002, NDC–CMS drug crosswalk. Plan: issue #96 (visualization page).
- **Request UUID:** `6adc60b8-bf84-494b-96df-079f483c89ea`
- **Date:** 2026-12-13
- **Status:** design for review. Nothing built, wired to data or published.
- **Depends on:** [dhk/DHK-website#59](https://github.com/dhk/DHK-website/pull/59), heatmap scales (design system 2.1.0).

## Decisions taken by DHK

- The site serves the curious public and journalists first.
- It uses the DHK design system. The system gains sequential blue, sequential red and an orange-to-cobalt diverging scale.
- It has a view an AI agent can read.

## Screens

Sources are in [`003-public-site/mockup/`](003-public-site/mockup/). They are Design canvas files: read them for layout, copy and tokens; don't ship them. Every drug, price and count in them is invented.

| Screen | File | Data (`computational-experiments.ndc`) |
|---|---|---|
| Home and search | `Main` | `ndc_wide` |
| Drug page | `Passport` | `ndc_wide`, `fact_nadac_price`, `bridge_ndc_rxcui_current`, `bridge_ndc_hcpcs_current` |
| State by quarter | `States` | `fact_medicaid_utilisation` |
| Cost and Part B limit | `Compare` | `fact_asp_payment_limit`, `bridge_ndc_hcpcs_current`, `fact_nadac_price` |
| How to read | `Encodings` | none |
| For agents | `Agents` | the same exports as the pages |

## Data rules

1. **Export at snapshot time.** BigQuery reads bill the reader's own project and need a sign-in, so the site should ship static files built from gold.
2. **State view.** Exclude `is_national_total`. Sum across `utilization_type`. If any part is `suppressed`, the sum is partial: show it as a lower bound or as hidden, never as complete. The mockup does not draw the partial state; design it before building.
3. **Change view.** Compute a change only when both quarters are complete.
4. **Part B comparison.** Convert before comparing. Candidate: cost per billing unit = `nadac_per_unit × pkg_size × pkg_qty / bill_units_per_pkg`, with the last three from `bridge_ndc_hcpcs_current`. This assumes the NADAC unit (`fact_nadac_price.pricing_unit`) matches the unit of `pkg_size`, which is **not verified**. Check it on real rows and drop rows that don't match. Where a HCPCS code covers several packages, state how they are combined.
5. **Joins multiply rows.** A package can have several RxNorm concepts and HCPCS codes; a product, several substances and classes.
6. **History is short.** Versions start 2026-12-05; NADAC starts January 2025. Do not build time travel or lifecycle views yet.
7. **Medicaid years.** The loader takes one year by default. Check which quarters are loaded before fixing the column count.
8. **Never show** CPT codes, or bronze data.

## Encoding rules

- Use `--heat-*` tokens and `.heat-*` classes from the design system. Do not copy hex values.
- Every heatmap cell prints its value. Suppressed, no row and not computable are written in words.
- Colour is never the only signal.

## The agent view

Examples in [`003-public-site/agent/`](003-public-site/agent/).

- `/llms.txt` at the site root, following the [llms.txt proposal](https://llmstxt.org/).
- A Markdown twin for every page, and JSON for every chart, built from the same rows as the page.
- On each page, `<link rel="alternate" type="text/markdown">` to its twin and `<link rel="describedby">` to `llms.txt`.
- Each twin states: answer first, unit, source, snapshot date, licence, limits.
- A missing value is `null` with a `status`. Never `0` or blank.

llms.txt is a proposal, and this brief does not assume any particular agent reads it. The Markdown and JSON are useful without it.

## Done when

- Pages are generated from a named snapshot and show its date.
- Keyboard reaches everything; skip link and visible focus; a table behind every chart; usable at 360 px.
- A test checks that page, Markdown and JSON agree, and that no suppressed value renders as 0.
- `npm run ds:lint` from DHK-website passes on the site.
- DHK has reviewed it. Publishing needs his yes (root `CLAUDE.md`).

## Open

| Question | Why it matters |
|---|---|
| Site name and address | Undecided in `002-release-decisions.md` |
| Where the site code lives | This experiment folder, or its own repo |
| Which drugs get pages | About 675,000 packages per snapshot; one static page each may be too many. Per ingredient, or a top list, are options |
| Search without a server | Depends on the answer above |
