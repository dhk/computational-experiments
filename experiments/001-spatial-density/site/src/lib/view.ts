// One place for how values are written. Pages, Markdown twins and data.json all call these,
// so the words a reader sees are the same everywhere.
import type { Meta, Structure } from "./data";

const int = new Intl.NumberFormat("en-US");

export const SITE_TITLE = "FCC towers and microwave links";
export const SITE_URL = "https://fcc-wireless.dhk.io";
/** Stable @id for the one Dataset entity, on the search page. Structure pages do not point at it:
 *  Google does not follow an @id to another page, and reads a bare reference as a Dataset with no
 *  description, licence or creator (Search Console, 2026-12-29). */
export const DATASET_ID = `${SITE_URL}/#dataset`;
export const NOT_ENDORSED = "An independent project, not affiliated with or endorsed by the FCC.";
export const NOMINAL = "Licences are listed as filed. Nothing here models coverage, power or interference.";

export const formatInt = (n: number) => int.format(n);

export function formatDate(iso: string | null): string {
  if (!iso) return "Not given";
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-US", {
    day: "numeric", month: "long", year: "numeric", timeZone: "UTC",
  });
}

/** "61.0 m (200 ft)"; missing is said in words, never 0. */
export function formatHeight(m: number | null): string {
  if (m === null) return "Not given";
  return `${m.toFixed(1)} m (${int.format(Math.round(m * 3.28084))} ft)`;
}

export function formatFrequency(mhz: number | null): string {
  if (mhz === null) return "Not given";
  return mhz >= 1000 ? `${(mhz / 1000).toLocaleString("en-US", { maximumFractionDigits: 4 })} GHz` : `${mhz.toLocaleString("en-US", { maximumFractionDigits: 4 })} MHz`;
}

export const formatKm = (km: number | null) => (km === null ? "Not given" : `${km.toFixed(1)} km`);
export const formatAzimuth = (deg: number | null) => (deg === null ? "Not given" : `${deg.toFixed(0)}°`);
export const formatCoord = (lat: number, lon: number) => `${lat.toFixed(5)}, ${lon.toFixed(5)}`;

export function ownerText(s: Pick<Structure, "owner">): string {
  if (s.owner.status === "named") return s.owner.name as string;
  if (s.owner.status === "withheld") return "Name withheld (filed as an individual; see the FCC record)";
  return "Not given";
}

export function placeText(s: Pick<Structure, "location">): string {
  const l = s.location;
  return [l.city, l.state].filter(Boolean).join(", ") || "Place not given";
}

/** The facts every view of a structure shows, in order, as [label, value]. The page, the
 *  Markdown twin and the tests all read this list, so the three cannot drift apart. */
export function facts(s: Structure): [string, string][] {
  return [
    ["ASR registration", s.registration_number],
    ["Status", s.status ?? "Not given"],
    ["Built", s.date_constructed ? formatDate(s.date_constructed) : "Not given"],
    ["Structure type", `${s.structure_type_label}${s.structure_type ? ` (${s.structure_type})` : ""}`],
    ["Overall height above ground", formatHeight(s.heights_m.overall_above_ground)],
    ["Height of the structure", formatHeight(s.heights_m.structure)],
    ["Ground elevation", formatHeight(s.heights_m.ground_elevation)],
    ["Overall height above sea level", formatHeight(s.heights_m.overall_above_sea_level)],
    ["Place", placeText(s)],
    ["ZIP code", s.location.zip_code ?? "Not given"],
    ["Coordinates", formatCoord(s.location.lat, s.location.lon)],
    ["Owner", ownerText(s)],
    ["FAA study", s.faa.study_number ?? "Not given"],
    ["Painting and lighting", s.faa.painting_and_lighting ?? "Not given"],
    ["Licensed antennas", int.format(s.antennas.length)],
    ["Microwave path ends", int.format(s.paths.length)],
  ];
}

/** Answer-first summary, shared by the page and its twins. */
export function answer(s: Structure): string {
  const h = s.heights_m.overall_above_ground;
  const lead = `${s.title} is ${s.status ? s.status.toLowerCase() : "of unknown status"}${h !== null ? `, ${formatHeight(h)} tall overall` : ""}.`;
  const calls = new Set([...s.antennas, ...s.paths].map((x) => x.call_sign)).size;
  const links = s.antennas.length || s.paths.length
    ? ` It carries ${int.format(s.antennas.length)} licensed ${s.antennas.length === 1 ? "antenna" : "antennas"} and ${int.format(s.paths.length)} microwave path ${s.paths.length === 1 ? "end" : "ends"} under ${int.format(calls)} ${calls === 1 ? "call sign" : "call signs"} in the FCC's licence files.`
    : " No active licence in the FCC's licence files names it.";
  return lead + links;
}

/** Status history as words: "Granted from 2010-06-01 to 2011-02-01". */
export function historyText(v: Structure["status_history"][number]): string {
  const from = v.valid_from ? `from ${v.valid_from}` : "";
  const to = v.valid_to ? ` to ${v.valid_to}` : " (current)";
  return `${v.status ?? v.status_code} ${from}${to}`.replace(/\s+/g, " ").trim();
}

export function citation(url: string, m?: Pick<Meta, "snapshot_date" | "license">): string {
  return `Dave Holmes-Kinsella, "${SITE_TITLE}", ${url}${m ? ` (snapshot ${m.snapshot_date})` : ""}. ${m?.license ?? "CC BY 4.0"}.`;
}

/** schema.org for a structure page: a Place with its position. */
export function structureJsonLd(s: Structure, url: string) {
  return {
    "@context": "https://schema.org",
    "@type": "Place",
    name: s.title,
    url,
    geo: { "@type": "GeoCoordinates", latitude: s.location.lat, longitude: s.location.lon },
    address: { "@type": "PostalAddress", addressLocality: s.location.city, addressRegion: s.location.state_code, postalCode: s.location.zip_code, addressCountry: "US" },
    identifier: { "@type": "PropertyValue", propertyID: "FCC ASR registration number", value: s.registration_number },
    sameAs: s.asr_record_url ?? undefined,
  };
}

export function datasetJsonLd(m: Meta) {
  return {
    "@context": "https://schema.org",
    "@type": "Dataset",
    "@id": DATASET_ID,
    name: SITE_TITLE,
    description: "Every structure on the FCC Antenna Structure Registration with licensed antennas and microwave paths from the FCC Universal Licensing System, as pages, Markdown and JSON. " + NOT_ENDORSED,
    url: SITE_URL,
    creator: { "@type": "Person", name: "Dave Holmes-Kinsella", url: "https://www.dhk.io" },
    license: "https://creativecommons.org/licenses/by/4.0/",
    isAccessibleForFree: true,
    dateModified: m.snapshot_date,
    isBasedOn: m.sources,
    distribution: [
      { "@type": "DataDownload", encodingFormat: "application/vnd.apache.parquet", contentUrl: "https://huggingface.co/datasets/davehk/fcc-wireless-towers-and-links" },
    ],
    codeRepository: "https://github.com/dhk/computational-experiments/tree/main/experiments/001-spatial-density",
  };
}
