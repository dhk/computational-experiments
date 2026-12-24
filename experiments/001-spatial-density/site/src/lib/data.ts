// Reads the static export that `fccasr site-export` writes (Experiment 001).
// Everything the site shows comes from these files, so a page, its Markdown twin
// and its data.json are built from the same rows.
import fs from "node:fs";
import path from "node:path";

export interface Antenna {
  call_sign: string;
  service: string;
  frequency_mhz: number | null;
  azimuth_deg: number | null;
  location_number: number | null;
  antenna_number: number | null;
  uls_record_url: string | null;
}

export interface MicrowavePath {
  call_sign: string;
  service: string;
  path_number: number | null;
  frequency_mhz: number | null;
  length_km: number | null;
  end: "transmit" | "receive";
  other_end: { registration_number: string | null; has_page: boolean; lat: number | null; lon: number | null };
  uls_record_url: string | null;
}

export interface StatusVersion {
  status: string | null;
  status_code: string;
  valid_from: string | null;
  valid_to: string | null;
}

export interface Structure {
  format_version: number;
  registration_number: string;
  usi: number | null;
  title: string;
  structure_type: string | null;
  structure_type_label: string;
  structure_group: string;
  status: string | null;
  status_code: string | null;
  date_constructed: string | null;
  status_history: StatusVersion[];
  location: {
    lat: number;
    lon: number;
    city: string | null;
    city_slug: string;
    state_code: string | null;
    state: string | null;
    county_code: string | null;
    zip_code: string | null;
    coordinate_type: string | null;
  };
  heights_m: {
    overall_above_ground: number | null;
    structure: number | null;
    ground_elevation: number | null;
    overall_above_sea_level: number | null;
  };
  faa: {
    study_number: string | null;
    determination_date: string | null;
    painting_and_lighting: string | null;
    mark_light_code: string | null;
  };
  owner: { name: string | null; status: "named" | "withheld" | "not_given"; entity_type: string | null };
  antennas: Antenna[];
  paths: MicrowavePath[];
  asr_record_url: string | null;
  map_url: string;
  license: string;
  credit: string;
}

export interface CityEntry {
  registration_number: string;
  title: string;
  structure_type_label: string;
  height_m: number | null;
  antennas: number;
  paths: number;
}

export interface City {
  city: string;
  city_slug: string;
  structures: CityEntry[];
}

export interface Place {
  format_version: number;
  state_code: string;
  state: string;
  structure_pages: number;
  cities: City[];
}

export interface Meta {
  format_version: number;
  snapshot_date: string;
  uls_snapshot_date: string | null;
  gate: "linked" | "current";
  counts: Record<string, number>;
  states: { state_code: string; state: string; structure_pages: number }[];
  statuses_paged: string[];
  license: string;
  credit: string;
  sources: string[];
}

/** One search row: [registration number, title, state code, city, status, has page]. */
export type SearchRow = [string, string, string | null, string | null, string | null, boolean];

export const SAMPLE_DIR = path.resolve("sample-data");
export const DATA_DIR = path.resolve(process.env.SITE_DATA ?? SAMPLE_DIR);
/** True when building from the made-up sample export in this folder. */
export const IS_SAMPLE = DATA_DIR === SAMPLE_DIR;
const SUPPORTED_FORMAT = 1;

const read = (p: string) => JSON.parse(fs.readFileSync(path.join(DATA_DIR, p), "utf8"));

let metaCache: Meta | undefined;
export function meta(): Meta {
  if (!metaCache) {
    metaCache = read("meta.json") as Meta;
    if (metaCache.format_version !== SUPPORTED_FORMAT) {
      throw new Error(`export format ${metaCache.format_version} in ${DATA_DIR}; this site reads ${SUPPORTED_FORMAT}`);
    }
  }
  return metaCache;
}

export function structureIds(): string[] {
  const dir = path.join(DATA_DIR, "structures");
  if (!fs.existsSync(dir)) return []; // an export where no structure passes the gate
  return fs
    .readdirSync(dir)
    .filter((f) => f.endsWith(".json"))
    .map((f) => f.slice(0, -5))
    .sort();
}

export function structure(id: string): Structure {
  const s = read(path.join("structures", `${id}.json`)) as Structure;
  if (s.format_version !== SUPPORTED_FORMAT) throw new Error(`${id}: export format ${s.format_version}`);
  return s;
}

export function places(): Place[] {
  return meta().states.map((s) => place(s.state_code));
}

export function place(stateCode: string): Place {
  return read(path.join("places", `${stateCode}.json`)) as Place;
}

export function shards(): { key: string; rows: SearchRow[] }[] {
  const dir = path.join("search", "reg");
  return fs
    .readdirSync(path.join(DATA_DIR, dir))
    .filter((f) => f.endsWith(".json"))
    .sort()
    .map((f) => ({ key: f.slice(0, -5), rows: read(path.join(dir, f)) as SearchRow[] }));
}

/** Address segments. States are lower-case postal codes: /states/ks/. */
export const stateSlug = (code: string) => code.toLowerCase();
export const structureHref = (reg: string) => `/structures/${reg}/`;
export const stateHref = (code: string) => `/states/${stateSlug(code)}/`;
export const cityHref = (code: string, citySlug: string) => `/states/${stateSlug(code)}/${citySlug}/`;
