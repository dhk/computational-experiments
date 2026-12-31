// The weekly change report: what changed in the FCC tower and licence files between two snapshots.
// Read from the export's changes/ folder (`fccasr site-export`, src/fccasr/site_changes.py), in the shape
// of drugs.dhk.io's report. The page, its Markdown twin, latest.md and the feed are all drawn from
// weekTables() and the export's own sentences, so they say the same thing; the JSON is the export's file.
import fs from "node:fs";
import path from "node:path";
import { DATA_DIR, structureHref } from "./data";
import { NOT_ENDORSED, SITE_TITLE, SITE_URL, formatDate, formatInt } from "./view";

/** Rows shown per long table on the page and in Markdown; the JSON and CSV files have them all. */
export const LIST_LIMIT = 100;

export interface StructureChange {
  registration_number: string; change_type: string; structure_type_label: string; city: string | null; state_code: string | null;
  status_before: string | null; status_after: string | null; status_before_label: string | null; status_after_label: string | null; owner_before: string | null; owner_after: string | null;
  latitude_before: number | null; longitude_before: number | null; latitude_after: number | null; longitude_after: number | null;
  height_agl_m_before: number | null; height_agl_m_after: number | null;
  height_amsl_m_before: number | null; height_amsl_m_after: number | null; has_page: boolean; asr_record_url: string | null;
}
type ByCounts = Record<string, number>;
interface Move { from: string | null; from_label: string; to: string | null; to_label: string }
export interface Notable { measure: string; label: string; this_week: number; recent_average: number; weeks_compared: number; ratio: number | null; text: string }
export interface Download { name: string; url: string; format: string; rows?: number; source_table?: string }
export interface Headline {
  structure_changes: number | null; new_structures: number | null; removed_structures: number | null;
  licence_records_changed: number | null; new_licences: number | null; removed_licences: number | null; licences_leaving_active: number | null;
}

export interface Week {
  format_version: number;
  snapshot_date: string;
  previous_snapshot_date: string;
  title: string;
  summary: string[];
  headline: Headline;
  notable: Notable[];
  structures?: {
    previous_snapshot_date: string; counts: ByCounts; rows_total: number; rows: StructureChange[];
    by_state: (ByCounts & { state_code: string })[]; by_type: (ByCounts & { structure_type_label: string })[];
    status_moves: (Move & { structures: number })[];
  };
  licences?: {
    previous_snapshot_date: string; rows_total: number; by_entity: Record<string, ByCounts>;
    updated_fields: { record: string; field: string; records: number }[];
    licence_status_moves: (Move & { licences: number })[];
    by_service: { service_group: string; radio_service_code: string; new_licences: number; removed_licences: number; left_active: number; became_active: number; records_changed: number; licences_touched: number }[];
    top_licences: { call_sign: string; unique_system_identifier: number; service_group: string | null; radio_service_code: string | null; records: number; changes: string; uls_record_url: string }[];
  };
  downloads: Download[];
  sources?: Sources;
  license: string;
  credit: string;
}

export interface FccFile { source: string; snapshot_date: string; family: string; file: string | null; url: string | null; last_modified: string | null; retrieved_at: string | null; bytes: number | null; sha256: string | null }
export interface Sources {
  fcc_files: FccFile[]; fcc_note: string; fcc_pages: string[];
  bigquery: { name: string; table: string; sql: string }[];
  hugging_face: { dataset_url: string; tag: string | null; tag_url: string | null; files: string[] };
}

/** The FCC files behind a week, one row each: the same rows on the page and in the Markdown. */
export const SOURCE_HEAD = ["Source", "Snapshot", "File", "FCC last modified", "SHA-256"];
export const sourceRows = (src: Sources): Cell[][] => src.fcc_files.map((f) => [
  { text: f.source }, { text: f.snapshot_date }, { text: f.file ?? f.family, href: f.url },
  { text: f.last_modified ?? "not recorded" }, { text: f.sha256 ?? "not recorded" },
]);
export const SOURCES_INTRO = "Every figure here comes from the FCC files below, compared snapshot against snapshot, and can be checked against the public tables it was read from.";

export function sourcesMarkdown(src: Sources): string[] {
  const hf = src.hugging_face;
  return [
    "## Sources and how to check them", "", SOURCES_INTRO, "",
    "### FCC files", "",
    src.fcc_files.length ? mdTable({ id: "sources", caption: "", head: SOURCE_HEAD, rows: sourceRows(src), total: src.fcc_files.length }) : "No download manifest was found for these snapshots.",
    "", src.fcc_note, `FCC pages: ${src.fcc_pages.join(", ")}`, "",
    "### BigQuery", "",
    ...src.bigquery.flatMap((q) => [`${q.name} (\`${q.table}\`, public; billed to your own project):`, "", "```sql", q.sql, "```", ""]),
    "### Hugging Face", "",
    hf.tag && hf.tag_url ? `Release tag ${hf.tag}: ${hf.tag_url}` : `Dataset: ${hf.dataset_url} (this week's tag, when released, is snapshot-<date>)`,
    `Files: ${hf.files.map((f) => `\`${f}\``).join(", ")}, filtered on \`change_date\`.`,
    "",
  ];
}

export interface ChangesIndex {
  format_version: number;
  through?: string;
  weeks: { snapshot_date: string; previous_snapshot_date: string; title: string; headline: Headline; opening: string; notable: number }[];
  license?: string;
  credit?: string;
}

const dir = () => path.join(DATA_DIR, "changes");

/** The export's list of weeks, newest first, or none for an export made before the report existed. */
export function changesIndex(): ChangesIndex {
  const f = path.join(dir(), "index.json");
  if (!fs.existsSync(f)) return { format_version: 1, weeks: [] };
  return JSON.parse(fs.readFileSync(f, "utf8")) as ChangesIndex;
}

export const week = (date: string): Week => JSON.parse(fs.readFileSync(path.join(dir(), `${date}.json`), "utf8")) as Week;
/** The raw week file, as exported, for /changes/<date>.json. */
export const weekFile = (date: string): string => fs.readFileSync(path.join(dir(), `${date}.json`), "utf8");
/** One of the week's CSV files, as exported; empty when that source was not compared that week. */
export function csvFile(date: string, name: "structures" | "licences"): string | null {
  const f = path.join(dir(), date, `${name}.csv`);
  return fs.existsSync(f) ? fs.readFileSync(f, "utf8") : null;
}
export const weekDates = (name?: "structures" | "licences") =>
  changesIndex().weeks.map((x) => x.snapshot_date).filter((d) => !name || fs.existsSync(path.join(dir(), d, `${name}.csv`)));

export const changesPath = (date: string) => `/changes/${date}/`;
export const weekMdPath = (date: string) => `/changes/${date}.md`;
export const FEED_PATH = "/changes/feed.xml";
export const INDEX_TITLE = "What changed, week by week";
export const INDEX_ANSWER = "Each week the FCC rebuilds its tower and licence files; this site compares each new snapshot with the one before and reports, in words and in tables, which structures were added, removed, moved or changed, and which licences and licence records were added, removed or changed.";

const int = (n: number | null | undefined) => (n === null || n === undefined ? "Not compared" : formatInt(n));
const coord = (lat: number | null, lon: number | null) => (lat === null || lon === null ? "no coordinates" : `${lat.toFixed(5)}, ${lon.toFixed(5)}`);
const metres = (m: number | null) => (m === null ? "not given" : `${m.toFixed(1)} m`);
const placeOf = (r: StructureChange) => [r.city, r.state_code].filter(Boolean).join(", ") || "Place not given";

const CHANGE_WORDS: Record<string, string> = {
  insert: "New", delete: "Removed", relocate: "Moved", status_change: "Status changed", owner_change: "Owner changed", height_change: "Height changed",
};

/** What one structure change was, in words. */
export function changeDetail(r: StructureChange): string {
  switch (r.change_type) {
    case "insert": return `registered, ${r.status_after_label ?? "status not given"}, ${metres(r.height_agl_m_after)} above ground`;
    case "delete": return `no longer in the file; was ${r.status_before_label ?? "status not given"}`;
    case "relocate": return `${coord(r.latitude_before, r.longitude_before)} → ${coord(r.latitude_after, r.longitude_after)}`;
    case "status_change": return `${r.status_before_label ?? "none"} → ${r.status_after_label ?? "none"}`;
    case "owner_change": return r.owner_before === r.owner_after
      ? `owner record changed; owner ${r.owner_after ?? "not given"}`
      : `${r.owner_before ?? "not given"} → ${r.owner_after ?? "not given"}`;
    case "height_change": {
      // gold calls it a height change when either height moves; say each one that did.
      const parts = [];
      if (r.height_agl_m_before !== r.height_agl_m_after) parts.push(`${metres(r.height_agl_m_before)} → ${metres(r.height_agl_m_after)} above ground`);
      if (r.height_amsl_m_before !== r.height_amsl_m_after) parts.push(`${metres(r.height_amsl_m_before)} → ${metres(r.height_amsl_m_after)} above sea level`);
      return parts.join("; ") || "height record changed";
    }
    default: return r.change_type;
  }
}

/** One table on a week's page: the page and the Markdown twin both draw from these. */
export interface Table { id: string; caption: string; head: string[]; rows: Cell[][]; total: number; note?: string; list?: boolean }
export interface Cell { text: string; href?: string | null }
export interface Section { id: string; heading: string; intro: string; tables: Table[] }

const c = (text: string | number | null, href?: string | null): Cell => ({ text: typeof text === "number" ? formatInt(text) : text ?? "", href });
/** total: the full count when `rows` is itself cut short (the export keeps at most 2,000 structure rows in JSON). */
const table = (id: string, caption: string, head: string[], rows: Cell[][], note?: string, list = false, total = rows.length): Table =>
  ({ id, caption, head, rows: rows.slice(0, LIST_LIMIT), total, note, list });

const ENTITY_WORDS: Record<string, string> = { licence: "Licences", location: "Locations", antenna: "Antennas", frequency: "Frequency records", path: "Microwave paths" };

export function weekSections(w: Week): Section[] {
  const out: Section[] = [];
  if (w.notable.length) {
    out.push({ id: "notable", heading: "Notable shifts", intro: "Counts this week that are at least twice, or at most half, the average of up to four earlier weeks, where either is 20 or more.", tables: [
      table("notable-table", "Notable shifts", ["Measure", "This week", "Recent average", "Weeks compared"],
        w.notable.map((n) => [c(n.label), c(n.this_week), c(n.recent_average.toLocaleString("en-US", { maximumFractionDigits: 1 })), c(n.weeks_compared)])),
    ] });
  }
  const s = w.structures;
  out.push(s ? {
    id: "structures", heading: "Structures",
    intro: `Antenna Structure Registration, snapshot ${w.snapshot_date} against ${s.previous_snapshot_date}. A structure can have more than one change in a week, such as a new owner and a new height.`,
    tables: [
      table("structure-counts", "Structure changes by kind", ["Change", "Structures"],
        Object.entries(s.counts).map(([k, n]) => [c(CHANGE_WORDS[k] ?? k), c(n)])),
      table("structure-states", "Structure changes by state", ["State", "New", "Removed", "Moved", "Status", "Owner", "Height", "Total"],
        s.by_state.map((x) => [c(x.state_code), c(x.insert), c(x.delete), c(x.relocate), c(x.status_change), c(x.owner_change), c(x.height_change), c(x.total)])),
      table("structure-types", "Structure changes by type", ["Type", "New", "Removed", "Total"],
        s.by_type.map((x) => [c(x.structure_type_label), c(x.insert), c(x.delete), c(x.total)])),
      table("structure-status-moves", "Structure status moves", ["From", "To", "Structures"],
        s.status_moves.map((m) => [c(m.from_label), c(m.to_label), c(m.structures)])),
      table("structure-changes", "Every structure change", ["ASR number", "Change", "Type", "Place", "Detail"],
        s.rows.map((r) => [c(r.registration_number, r.has_page ? structureHref(r.registration_number) : r.asr_record_url),
          c(CHANGE_WORDS[r.change_type] ?? r.change_type), c(r.structure_type_label), c(placeOf(r)), c(changeDetail(r))]),
        s.rows_total > LIST_LIMIT ? `Every row is in structures.csv (${formatInt(s.rows_total)} rows).` : undefined, true, s.rows_total),
    ],
  } : { id: "structures", heading: "Structures", intro: "The Antenna Structure Registration was not compared this week: no snapshot was built for both weeks.", tables: [] });
  const l = w.licences;
  out.push(l ? {
    id: "licences", heading: "Licences",
    intro: `Universal Licensing System, snapshot ${w.snapshot_date} against ${l.previous_snapshot_date}. A licence is made of records (locations, antennas, frequencies and microwave paths), each added, removed or changed on its own. Licensee names are not shown here; each licence links to the FCC's own record.`,
    tables: [
      table("licence-records", "Licence records by kind", ["Record", "Added", "Removed", "Changed"],
        Object.entries(l.by_entity).map(([e, by]) => [c(ENTITY_WORDS[e] ?? e), c(by.insert ?? 0), c(by.delete ?? 0), c(by.update ?? 0)])),
      table("licence-status-moves", "Licence status moves", ["From", "To", "Licences"],
        l.licence_status_moves.map((m) => [c(m.from_label), c(m.to_label), c(m.licences)])),
      table("licence-services", "Changes by radio service", ["Service", "Code", "New licences", "Removed", "Left active", "Became active", "Records changed", "Licences"],
        l.by_service.map((x) => [c(x.service_group), c(x.radio_service_code), c(x.new_licences), c(x.removed_licences), c(x.left_active), c(x.became_active), c(x.records_changed), c(x.licences_touched)])),
      table("licence-fields", "Fields changed on records that stayed", ["Record", "Field", "Records"],
        l.updated_fields.map((f) => [c(ENTITY_WORDS[f.record] ?? f.record), c(f.field), c(f.records)])),
      table("licence-top", "Licences with the most changed records", ["Call sign", "Service", "Records", "Changes"],
        l.top_licences.map((t) => [c(t.call_sign, t.uls_record_url), c(`${t.service_group ?? "Not given"} (${t.radio_service_code ?? "??"})`), c(t.records), c(t.changes)])),
    ],
  } : { id: "licences", heading: "Licences", intro: "The Universal Licensing System was not compared this week: no snapshot was built for both weeks.", tables: [] });
  return out;
}

const abs = (u: string) => (u.startsWith("/") ? `${SITE_URL}${u}` : u);
const mdCell = (x: Cell) => (x.href ? `[${x.text}](${abs(x.href)})` : x.text).replace(/\|/g, "\\|");
export const mdTable = (t: Table) => [
  `| ${t.head.join(" | ")} |`, `| ${t.head.map(() => "---").join(" | ")} |`, ...t.rows.map((r) => `| ${r.map(mdCell).join(" | ")} |`),
].join("\n");

/** "(1,234 rows, the same rows as BigQuery ...)" for a file, or nothing. */
export function downloadNote(d: Download): string {
  if (d.rows === undefined) return "";
  return ` (${formatInt(d.rows)} ${d.rows === 1 ? "row" : "rows"}${d.source_table ? `, the same rows as BigQuery ${d.source_table}` : ""})`;
}
export const downloadLine = (d: Download) => `${d.name}: ${abs(d.url)}${downloadNote(d)}`;
export const isNumber = (text: string) => /^-?[\d,]+(\.\d+)?$/.test(text);

export function weekMarkdown(w: Week): string {
  const lines = [
    `# ${w.title}`,
    "",
    `Answer: ${w.summary[0]}`,
    "",
    `- Snapshot: ${w.snapshot_date}, compared with ${w.previous_snapshot_date}`,
    `- Page: ${SITE_URL}${changesPath(w.snapshot_date)}`,
    `- Licence: ${w.license}. Credit: ${w.credit}`,
    "",
    "## Summary",
    "",
    ...w.summary.flatMap((x) => [x, ""]),
  ];
  for (const s of weekSections(w)) {
    lines.push(`## ${s.heading}`, "", s.intro, "");
    for (const t of s.tables) {
      lines.push(t.list ? `### ${t.caption} (${formatInt(t.total)})` : `### ${t.caption}`, "");
      lines.push(t.rows.length ? mdTable(t) : "None this week.", "");
      if (t.total > t.rows.length) lines.push(`${formatInt(t.total - t.rows.length)} more rows: ${t.note ?? "see the JSON and CSV files below."}`, "");
    }
  }
  if (w.sources) lines.push(...sourcesMarkdown(w.sources));
  lines.push("## Downloads", "", ...w.downloads.map((d) => `- ${downloadLine(d)}`), "",
    `Every week's change rows are also in BigQuery (\`computational-experiments.fcc_wireless.fact_registration_change\` and \`uls_fact_change\`, filter on \`change_date\`) and as Parquet on Hugging Face (\`data/asr/fact_registration_change.parquet\`, \`data/uls/uls_fact_change.parquet\`).`,
    "", `All weeks: ${SITE_URL}/changes.md. ${NOT_ENDORSED}`, "");
  return lines.join("\n");
}

export function indexMarkdown(idx: ChangesIndex): string {
  const rows = idx.weeks.map((x) => `| [${x.snapshot_date}](${SITE_URL}${weekMdPath(x.snapshot_date)}) | ${int(x.headline.structure_changes)} | ${int(x.headline.new_structures)} | ${int(x.headline.removed_structures)} | ${int(x.headline.licence_records_changed)} | ${int(x.headline.licences_leaving_active)} |`);
  return [
    `# ${INDEX_TITLE}`,
    "",
    `Answer: ${INDEX_ANSWER}`,
    "",
    `- Latest week: ${idx.weeks[0] ? `${SITE_URL}/changes/latest.md (${idx.weeks[0].snapshot_date})` : "none yet"}`,
    `- Every week as JSON: ${SITE_URL}/changes.json; one week: /changes/<snapshot date>.json, .md, /structures.csv and /licences.csv`,
    `- Atom feed: ${SITE_URL}${FEED_PATH}`,
    "",
    "## Weeks",
    "",
    idx.weeks.length
      ? ["| Week to | Structure changes | New structures | Removed structures | Licence records changed | Licences leaving active |", "| --- | --- | --- | --- | --- | --- |", ...rows].join("\n")
      : "No weeks yet: the first report comes once two snapshots have been built.",
    "",
    ...(idx.weeks[0] ? [`Latest: ${idx.weeks[0].opening}`, ""] : []),
    NOT_ENDORSED,
    "",
  ].join("\n");
}

const xml = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

export function atomFeed(idx: ChangesIndex): string {
  const updated = idx.weeks[0] ? `${idx.weeks[0].snapshot_date}T00:00:00Z` : "2026-12-27T00:00:00Z";
  const entries = idx.weeks.map((x) => {
    const w = week(x.snapshot_date);
    return `  <entry>
    <title>${xml(w.title)}</title>
    <id>tag:fcc-wireless.dhk.io,${x.snapshot_date}:changes</id>
    <link rel="alternate" type="text/html" href="${SITE_URL}${changesPath(x.snapshot_date)}"/>
    <link rel="alternate" type="text/markdown" href="${SITE_URL}${weekMdPath(x.snapshot_date)}"/>
    <link rel="alternate" type="application/json" href="${SITE_URL}/changes/${x.snapshot_date}.json"/>
    <updated>${x.snapshot_date}T00:00:00Z</updated>
    <summary>${xml(w.summary.join(" "))}</summary>
  </entry>`;
  });
  return `<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>${xml(`${SITE_TITLE}: ${INDEX_TITLE.toLowerCase()}`)}</title>
  <id>${SITE_URL}/changes/</id>
  <link rel="self" href="${SITE_URL}${FEED_PATH}"/>
  <link rel="alternate" type="text/html" href="${SITE_URL}/changes/"/>
  <updated>${updated}</updated>
  <author><name>Dave Holmes-Kinsella</name></author>
${entries.join("\n")}
</feed>
`;
}

/** schema.org for one week: a Dataset of that week's changes, with its files. */
export function weekJsonLd(w: Week) {
  const url = `${SITE_URL}${changesPath(w.snapshot_date)}`;
  const fmt: Record<string, string> = { "text/csv": "text/csv", "application/json": "application/json", "text/markdown": "text/markdown" };
  return {
    "@context": "https://schema.org",
    "@type": "Dataset",
    name: `${SITE_TITLE}: ${w.title.charAt(0).toLowerCase()}${w.title.slice(1)}`,
    description: `${w.summary.slice(0, 3).join(" ")} ${NOT_ENDORSED}`,
    url,
    creator: { "@type": "Person", name: "Dave Holmes-Kinsella", url: "https://www.dhk.io" },
    license: "https://creativecommons.org/licenses/by/4.0/",
    isAccessibleForFree: true,
    temporalCoverage: `${w.previous_snapshot_date}/${w.snapshot_date}`,
    datePublished: w.snapshot_date,
    spatialCoverage: { "@type": "Place", name: "United States" },
    isBasedOn: ["https://www.fcc.gov/wireless/systems-utilities/antenna-structure-registration", "https://www.fcc.gov/wireless/systems-utilities/universal-licensing-system"],
    distribution: w.downloads.map((d) => ({ "@type": "DataDownload", name: d.name, encodingFormat: fmt[d.format] ?? d.format, contentUrl: abs(d.url) })),
  };
}

export const formatWeek = (date: string) => formatDate(date);
