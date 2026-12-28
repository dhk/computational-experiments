// Markdown twins and data.json, built from the same rows and the same words as the pages.
import type { City, Meta, Place, Structure } from "./data";
import { cityHref, stateHref, structureHref } from "./data";
import {
  NOMINAL, NOT_ENDORSED, SITE_URL, answer, citation, facts, formatAzimuth, formatFrequency, formatHeight, formatInt,
  formatKm, historyText,
} from "./view";

const esc = (s: string) => s.replace(/\|/g, "\\|");
const table = (head: string[], rows: string[][]) =>
  [`| ${head.join(" | ")} |`, `| ${head.map(() => "---").join(" | ")} |`, ...rows.map((r) => `| ${r.map(esc).join(" | ")} |`)].join("\n");

export const otherEndText = (p: Structure["paths"][number]) =>
  p.other_end.registration_number ? `ASR ${p.other_end.registration_number}` : p.other_end.lat !== null && p.other_end.lon !== null
    ? `Not on a registered structure (${p.other_end.lat.toFixed(5)}, ${p.other_end.lon.toFixed(5)})` : "Not given";

export function antennaRows(s: Structure): string[][] {
  return s.antennas.map((a) => [a.call_sign, a.service, formatFrequency(a.frequency_mhz), formatAzimuth(a.azimuth_deg)]);
}

export function pathRows(s: Structure): string[][] {
  return s.paths.map((p) => [p.call_sign, p.end === "transmit" ? "Transmits" : "Receives", otherEndText(p),
    formatFrequency(p.frequency_mhz), formatKm(p.length_km)]);
}

export const ANTENNA_HEAD = ["Call sign", "Service", "Lowest frequency", "Azimuth"];
export const PATH_HEAD = ["Call sign", "This end", "Other end", "Lowest frequency", "Length"];

export function structureMd(s: Structure): string {
  const url = `${SITE_URL}${structureHref(s.registration_number)}`;
  const lines = [
    `# ${s.title}`,
    "",
    `Answer: ${answer(s)}`,
    "",
    ...facts(s).map(([k, v]) => `- ${k}: ${v}`),
    "",
    "## Licensed antennas",
    "",
    s.antennas.length ? table(ANTENNA_HEAD, antennaRows(s)) : "No active licence in the FCC's licence files names an antenna on this structure.",
    "",
    "## Microwave paths",
    "",
    s.paths.length ? table(PATH_HEAD, pathRows(s)) : "No active microwave path starts or ends on this structure.",
    "",
    "## Status history",
    "",
    ...(s.status_history.length ? s.status_history.map((v) => `- ${historyText(v)}`) : ["- Not given"]),
    "",
    "## Links",
    "",
    `- On the map: ${SITE_URL}${s.map_url}`,
    ...(s.asr_record_url ? [`- FCC record: ${s.asr_record_url}`] : []),
    `- Data: ${SITE_URL}${structureHref(s.registration_number)}data.json`,
    ...(s.location.state_code ? [`- More in ${s.location.city ?? "this place"}: ${SITE_URL}${cityHref(s.location.state_code, s.location.city_slug)}`] : []),
    "",
    `Heights in meters, as filed with the FCC; feet are converted. ${NOMINAL}`,
    "",
    `- Source: ${s.credit}`,
    `- Licence: ${s.license}`,
    `- Cite: ${citation(url)}`,
    "",
  ];
  return lines.join("\n");
}

/** data.json: the export's own record, plus where it lives and how to cite it. */
export function structureJson(s: Structure) {
  const url = `${SITE_URL}${structureHref(s.registration_number)}`;
  return { ...s, url, markdown: `${SITE_URL}/structures/${s.registration_number}.md`, map_url: `${SITE_URL}${s.map_url}`, cite: citation(url) };
}

export function statesMd(m: Meta): string {
  return [
    "# Structures by state",
    "",
    `Answer: ${formatInt(m.counts.structure_pages)} structures have a page, in ${formatInt(m.states.length)} states and territories. Snapshot ${m.snapshot_date}.`,
    "",
    ...m.states.map((s) => `- [${s.state}](${SITE_URL}${stateHref(s.state_code)}): ${formatInt(s.structure_pages)} structures (${SITE_URL}/states/${s.state_code.toLowerCase()}.md)`),
    "",
    `- Cite: ${citation(`${SITE_URL}/states/`, m)}`,
    "",
  ].join("\n");
}

export function stateMd(p: Place, m: Meta): string {
  return [
    `# Structures in ${p.state}`,
    "",
    `Answer: ${formatInt(p.structure_pages)} structures in ${p.state} have a page, in ${formatInt(p.cities.length)} ${p.cities.length === 1 ? "city or town" : "cities and towns"}.`,
    "",
    table(["City", "Structures"], p.cities.map((c) => [`[${c.city}](${SITE_URL}${cityHref(p.state_code, c.city_slug)})`, formatInt(c.structures.length)])),
    "",
    `- Cite: ${citation(`${SITE_URL}${stateHref(p.state_code)}`, m)}`,
    "",
  ].join("\n");
}

export function cityRows(p: Place, c: City): string[][] {
  return c.structures.map((s) => [`[ASR ${s.registration_number}](${SITE_URL}${structureHref(s.registration_number)})`, s.structure_type_label,
    formatHeight(s.height_m), formatInt(s.antennas), formatInt(s.paths)]);
}

export function cityMd(p: Place, c: City, m: Meta): string {
  return [
    `# Structures in ${c.city}, ${p.state}`,
    "",
    `Answer: ${formatInt(c.structures.length)} ${c.structures.length === 1 ? "structure" : "structures"} in ${c.city}, ${p.state} ${c.structures.length === 1 ? "has a page" : "have pages"}.`,
    "",
    table(["Structure", "Type", "Height above ground", "Antennas", "Path ends"], cityRows(p, c)),
    "",
    `- All of ${p.state}: ${SITE_URL}${stateHref(p.state_code)}`,
    `- Cite: ${citation(`${SITE_URL}${cityHref(p.state_code, c.city_slug)}`, m)}`,
    "",
  ].join("\n");
}

export { NOT_ENDORSED };
