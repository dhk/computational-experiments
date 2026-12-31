// Markdown twins for the fixed pages, and llms.txt. Keep in step with the .astro page of the same name.
import type { Meta } from "./data";
import { NOT_ENDORSED, SITE_URL, formatDate, formatInt } from "./view";

export const HF_REPO = "davehk/fcc-wireless-towers-and-links";
export const HF_URL = `https://huggingface.co/datasets/${HF_REPO}`;
export const BQ_PROJECT = "computational-experiments";
export const BQ_GOLD = "fcc_wireless";
export const BQ_SILVER = "fcc_wireless_silver";

export const DUCKDB_SQL = `-- DuckDB 1.1 or later. No account needed: the files are public.
select structure_type, count(*) as structures
from 'hf://datasets/${HF_REPO}/data/asr/dim_structure.parquet'
group by 1 order by structures desc;`;

export const BQ_SQL = `-- BigQuery bills the query to your own Google Cloud project.
select structure_type_label, count(*) as structures
from \`${BQ_PROJECT}.${BQ_GOLD}.v_tower_map\`
group by 1 order by structures desc`;

export const accessMd = (m: Meta) => `# Instructions for access

Answer: the whole dataset is public. Read it as Parquet files on Hugging Face (no account needed), query it in BigQuery (your own Google Cloud project pays for queries), or read this site's pages, Markdown and JSON one structure at a time.

- Data as of: ${m.snapshot_date}
- Licence: ${m.license}. Credit: ${m.credit}

## Parquet on Hugging Face

${HF_URL}

Gold tables as Parquet under \`data/asr/\` and \`data/uls/\`, with a dataset card, \`llms.txt\`, \`agents/CONTEXT.md\` and \`agents/semantics.json\`. Each release has a tag, \`snapshot-<date>\`, so a query can pin one.

\`\`\`sql
${DUCKDB_SQL}
\`\`\`

## BigQuery

- Gold, a star schema with map views: \`${BQ_PROJECT}.${BQ_GOLD}\`
- Silver, cleaned history with one row per version: \`${BQ_PROJECT}.${BQ_SILVER}\`

\`\`\`sql
${BQ_SQL}
\`\`\`

Every column has a description in BigQuery and on the Hugging Face card. Bronze, which holds contact details, is not public.

## Agents

Start at ${SITE_URL}/llms.txt. For one structure, read \`/structures/<ASR number>.md\` or \`/structures/<ASR number>/data.json\`. For the whole dataset, read the Parquet files above with DuckDB rather than crawling the site.

## Dashboards

Point Looker Studio, Evidence, Metabase or any SQL tool at the BigQuery views (\`v_tower_map\` and the ULS views) or at the Parquet files. Credit the data as below.

## Rules for reading the numbers

- Heights are in meters, as filed with the FCC.
- Owner names are withheld where the FCC filing names an individual; the FCC's own record is linked instead.
- Licensed antennas and microwave paths are as filed. Nothing here models coverage.
- A missing value is null, never 0.

${NOT_ENDORSED}
`;

export const forAgentsMd = (m: Meta) => `# For agents

Answer: every page on ${SITE_URL} has a Markdown twin and every structure has a data.json, built from the same rows as the page. Start at ${SITE_URL}/llms.txt.

- Data as of: ${m.snapshot_date}
- Licence: ${m.license}. Credit: ${m.credit}

## Files

- \`/structures/<ASR number>.md\`: one structure as Markdown, answer first: status, heights, place, owner, licensed antennas, microwave paths and status history.
- \`/structures/<ASR number>/data.json\`: the same structure as JSON. Heights in meters; a missing value is \`null\`.
- \`/states.md\`, \`/states/<state code>.md\` and \`/states/<state code>/<city>/\`: every structure page, by state and city.
- \`/search/reg/<first 3 digits of the ASR number>.json\`: every structure in the snapshot, with or without a page, as rows of [ASR number, title, state code, city, status, has page].
- \`/\`: the home page is the interactive map of every structure. \`/#map=<zoom>/<lat>/<lon>&s=<ASR number>\` opens it on one structure.
- \`/search/\`: look up a structure by its ASR registration number.
- \`/meta.json\`: snapshot dates, counts and sources.
- \`/changes/latest.md\` and \`/changes/latest.json\`: what changed in the newest week, in sentences and tables: structures added, removed, moved, re-owned, re-heighted or changing status, by state and type; licences and licence records added, removed or changed, by radio service and status move; and counts well above or below recent weeks. The same week stays at \`/changes/<snapshot date>.md\`, \`.json\`, \`/structures.csv\` and \`/licences.csv\` (every change row). \`/changes.json\` lists every week; \`/changes/feed.xml\` is an Atom feed.

A structure has a page when it is built or granted${m.gate === "linked" ? " and an active FCC licence names an antenna or microwave path on it" : ""}. Every structure is in the search files and on the map.

To cite a page: Dave Holmes-Kinsella, "FCC towers and microwave links", <page address>. ${m.license}. Every page, Markdown twin and data.json carries its own cite line.

## Weekly changes

The FCC rebuilds both files every week and keeps no archive. Each change report compares one snapshot with the one before, from the gold tables \`fact_registration_change\` and \`uls_fact_change\`, so its counts match BigQuery and Hugging Face. A change is when the site first saw it, not the date of the FCC action; for that, follow the FCC record linked on each row. A week whose source was not built for both weeks says "Not compared", which is not the same as no changes.

## Rules for reading the numbers

- Heights are in meters, as filed with the FCC; feet are converted.
- Owner names are withheld where the FCC filing names an individual. Use the linked FCC record instead.
- Antennas and paths come from active licences in the newest weekly ULS file. They are filings, not measurements of coverage.
- A missing value is \`null\`, never 0.

## The whole dataset

Don't crawl the site for bulk data: the Parquet files at ${HF_URL} hold every table. How to query them, and BigQuery: ${SITE_URL}/access.md
`;

export function llmsTxt(m: Meta, structures: { title: string; reg: string }[]) {
  const shown = structures.slice(0, 200);
  return `# FCC towers and microwave links

> Every structure on the FCC Antenna Structure Registration, with licensed antennas and microwave paths from the FCC Universal Licensing System. Snapshot ${m.snapshot_date} (${formatDate(m.snapshot_date)}). ${m.license}. ${NOT_ENDORSED}

Every page has a Markdown twin; every structure has a data.json. Heights are in meters. Missing values are null, never 0. ${formatInt(m.counts.structure_pages)} structures have pages; all ${formatInt(m.counts.structures)} are searchable and on the map.

## Start here

- [For agents](${SITE_URL}/for-agents.md): file layout, field meanings and rules for reading the numbers
- [Instructions for access](${SITE_URL}/access.md): the whole dataset as Parquet on Hugging Face or with SQL in BigQuery
- [Parquet files on Hugging Face](${HF_URL}): every gold table, tagged by snapshot
- [Structures by state](${SITE_URL}/states.md): every structure page, by state and city
- [Map](${SITE_URL}/): the home page; every structure and microwave path, filterable
- [Search](${SITE_URL}/search/): look up a structure by ASR registration number
- [Snapshot metadata](${SITE_URL}/meta.json): dates, counts, sources
- [What changed this week](${SITE_URL}/changes/latest.md): the newest weekly change report, prose and tables, with CSV files of every change; [all weeks](${SITE_URL}/changes.md), [Atom feed](${SITE_URL}/changes/feed.xml)

## Structures

${shown.map((s) => `- [${s.title}](${SITE_URL}/structures/${s.reg}.md)`).join("\n")}
${structures.length > shown.length ? `\n${formatInt(structures.length - shown.length)} more structure pages: list them by state at ${SITE_URL}/states.md, or find one with the search files described in For agents.\n` : ""}
## Optional

- [Search by ASR number](${SITE_URL}/for-agents.md): /search/reg/<first 3 digits>.json
`;
}
