// Checks the built site (dist/) against itself: each structure page, its Markdown twin and its
// data.json must show the same values, hubs must reach every page, and no page may carry a
// snapshot date or a withheld owner's name. Run with `npm test`, which builds first.
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const DIST = path.resolve("dist");
const read = (...p) => fs.readFileSync(path.join(DIST, ...p), "utf8");
const meta = JSON.parse(read("meta.json"));
const regs = fs.readdirSync(path.join(DIST, "structures"), { withFileTypes: true }).filter((d) => d.isDirectory()).map((d) => d.name);

const decode = (s) => s.replace(/<[^>]+>/g, "").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"')
  .replace(/&#39;/g, "'").replace(/&#38;/g, "&").replace(/&amp;/g, "&").replace(/\s+/g, " ").trim();

/** The facts list of a page: { label: text }. */
const htmlFacts = (html) => Object.fromEntries([...html.matchAll(/<dd data-fact="([^"]+)">([\s\S]*?)<\/dd>/g)].map((m) => [decode(m[1]), decode(m[2])]));
const mdFacts = (md) => Object.fromEntries(md.split("## ")[0].split("\n").filter((l) => l.startsWith("- ")).map((l) => {
  const i = l.indexOf(": ");
  return [l.slice(2, i), l.slice(i + 2)];
}));
/** Rows of one data-table on a page, as decoded cell text. */
function htmlRows(html, name) {
  const m = html.match(new RegExp(`<table[^>]*data-table="${name}"[^>]*>([\\s\\S]*?)</table>`));
  if (!m) return [];
  const body = m[1].split("<tbody>")[1] ?? "";
  return [...body.matchAll(/<tr>([\s\S]*?)<\/tr>/g)].map((r) => [...r[1].matchAll(/<td[^>]*>([\s\S]*?)<\/td>/g)].map((c) => decode(c[1])));
}
/** Rows of the Markdown table under a heading. */
function mdRows(md, heading) {
  const start = md.indexOf(`## ${heading}`);
  if (start < 0) return [];
  const block = md.slice(start).split("\n## ")[0];
  return block.split("\n").filter((l) => l.startsWith("|")).slice(2).map((l) => l.slice(2, -2).split(" | ").map((c) => c.replace(/\\\|/g, "|")));
}

test("there is at least one structure page, and the count matches the export", () => {
  assert.ok(regs.length > 0);
  assert.equal(regs.length, meta.counts.structure_pages);
});

test("each structure has exactly three files: page, Markdown twin and data.json", () => {
  for (const reg of regs) {
    assert.deepEqual(fs.readdirSync(path.join(DIST, "structures", reg)).sort(), ["data.json", "index.html"], reg);
    assert.ok(fs.existsSync(path.join(DIST, "structures", `${reg}.md`)), `${reg}.md`);
  }
});

// One structure at a time: each page and its twins are read, checked and let go, so memory stays flat
// however many pages there are (one test per structure held every page in memory and ran out of heap
// at 160,564 pages).
const CHECKS = {
  "page links its twins and the map, and carries no snapshot date": (reg, html, md, data) => {
    assert.match(html, new RegExp(`<link rel="alternate" type="text/markdown" href="/structures/${reg}.md"`));
    assert.match(html, /<link rel="describedby" href="\/llms.txt"/);
    assert.match(html, /<a class="skip-link" href="#main">/);
    assert.match(html, /<main id="main"/);
    assert.match(html, new RegExp(`<link rel="canonical" href="https://fcc-wireless.dhk.io/structures/${reg}/"`));
    assert.ok(html.includes(`href="/structures/${reg}/data.json"`));
    assert.ok(md.includes(`/structures/${reg}/data.json`));
    assert.match(html, new RegExp(`href="/#map=12/[-0-9.]+/[-0-9.]+&(#38;|amp;)?s=${reg}"`), "map link selects the structure");
    assert.ok(!/snapshot \d{4}-\d{2}-\d{2}/.test(html + md), "a structure page is dated by its own data, not the weekly snapshot");
    assert.equal(data.snapshot_date, undefined);
    assert.match(html, /"@type":"Place"/);
  },
  "page, Markdown and JSON agree": (reg, html, md, data) => {
    assert.deepEqual(htmlFacts(html), mdFacts(md));
    const f = htmlFacts(html);
    assert.equal(f["ASR registration"], data.registration_number);
    assert.equal(f["Status"], data.status ?? "Not given");
    assert.equal(f["Licensed antennas"], String(data.antennas.length));
    assert.equal(f["Microwave path ends"], String(data.paths.length));
    const answer = decode(html.match(/<p class="lede" data-answer>([\s\S]*?)<\/p>/)[1]);
    assert.ok(md.includes(`Answer: ${answer}`));
    assert.deepEqual(htmlRows(html, "antennas"), mdRows(md, "Licensed antennas"));
    assert.deepEqual(htmlRows(html, "paths"), mdRows(md, "Microwave paths"));
    assert.equal(htmlRows(html, "antennas").length, data.antennas.length);
    assert.equal(htmlRows(html, "paths").length, data.paths.length);
  },
  "missing is said in words and withheld names stay withheld": (reg, html, md, data) => {
    assert.ok(!Object.values(htmlFacts(html)).some((v) => v === "" || v === "null" || v === "undefined"));
    if (data.owner.status !== "named") {
      assert.equal(data.owner.name, null);
      assert.match(htmlFacts(html)["Owner"], /^(Name withheld|Not given)/);
    }
    // No contact field is exported. Field names, not values: a business may be named "1200 Sixth Street LLC".
    const keys = [];
    const walk = (v) => { if (v && typeof v === "object") for (const [k, x] of Object.entries(v)) { keys.push(k.toLowerCase()); walk(x); } };
    walk(data);
    for (const banned of ["street", "address", "email", "phone", "attention", "contact", "licensee", "frn"]) {
      assert.ok(!keys.some((k) => k.includes(banned)), banned);
    }
  },
};

for (const [name, check] of Object.entries(CHECKS)) {
  test(`every structure page: ${name}`, () => {
    const failures = [];
    for (const reg of regs) {
      try {
        check(reg, read("structures", reg, "index.html"), read("structures", `${reg}.md`),
          JSON.parse(read("structures", reg, "data.json")));
      } catch (e) {
        failures.push(`${reg}: ${String(e.message).split("\n")[0]}`);
      }
    }
    assert.equal(failures.length, 0,
      `${failures.length} of ${regs.length} structures fail:\n${failures.slice(0, 20).join("\n")}`);
  });
}

test("hubs reach every structure page: states, then cities", () => {
  const reached = new Set();
  const states = read("states", "index.html");
  for (const s of meta.states) {
    const code = s.state_code.toLowerCase();
    assert.ok(states.includes(`href="/states/${code}/"`), code);
    const page = read("states", code, "index.html");
    for (const [, city] of page.matchAll(new RegExp(`href="/states/${code}/([^/"]+)/"`, "g"))) {
      const cityPage = read("states", code, city, "index.html");
      assert.ok(fs.existsSync(path.join(DIST, "states", code, `${city}.md`)));
      for (const [, reg] of cityPage.matchAll(/href="\/structures\/(\d+)\/"/g)) reached.add(reg);
    }
  }
  assert.deepEqual([...reached].sort(), [...regs].sort());
});

test("llms.txt, For agents and Access point at the twins, the map and the whole dataset", () => {
  const llms = read("llms.txt");
  assert.match(llms, /^# FCC towers and microwave links/);
  assert.ok(llms.includes("https://fcc-wireless.dhk.io/for-agents.md"));
  assert.ok(llms.includes("https://huggingface.co/datasets/davehk/fcc-wireless-towers-and-links"));
  // llms.txt lists up to 200 structures and sends agents to the state hubs for the rest.
  const listed = [...llms.matchAll(/\/structures\/(\d+)\.md\)/g)].map((m) => m[1]);
  assert.equal(listed.length, Math.min(200, regs.length));
  for (const reg of listed) assert.ok(regs.includes(reg), reg);
  if (regs.length > 200) assert.match(llms, /more structure pages: list them by state at https:\/\/fcc-wireless\.dhk\.io\/states\.md/);
  for (const p of ["for-agents", "access"]) {
    const page = read(p, "index.html");
    const md = read(`${p}.md`);
    assert.ok(page.includes(`href="/${p}.md"`));
    // Each heading of the twin is a heading on the page.
    for (const [, h] of md.matchAll(/^## (.+)$/gm)) assert.ok(page.includes(`<h2>${h}</h2>`), `${p}: ${h}`);
  }
  assert.ok(read("access.md").includes("hf://datasets/davehk/fcc-wireless-towers-and-links/data/asr/dim_structure.parquet"));
});

test("every search row is a structure in the export, and has_page matches the pages built", () => {
  const rows = fs.readdirSync(path.join(DIST, "search", "reg")).flatMap((f) => JSON.parse(read("search", "reg", f)));
  assert.equal(rows.length, meta.counts.structures);
  assert.deepEqual(rows.filter((r) => r[5]).map((r) => r[0]).sort(), [...regs].sort());
  for (const r of rows) assert.equal(r.length, 6);
});

test("the map is the home page: the build has none of its own, and search links back to the map", () => {
  assert.ok(!fs.existsSync(path.join(DIST, "index.html")), "the home page comes from the map (pack-site.py --map)");
  const search = read("search", "index.html");
  assert.ok(search.includes('href="/"') && search.includes('action="/search/"'));
});

test("a sample build says so and asks crawlers to stay away", () => {
  if (process.env.SITE_DATA) return;
  for (const p of [path.join("search", "index.html"), path.join("structures", regs[0], "index.html")]) {
    const html = read(p);
    assert.match(html, /<meta name="robots" content="noindex"/);
    assert.match(html, /Sample build/);
  }
});

// Search Console, 2026-12-29: "Missing field description" (and licence, creator) on Datasets. Google
// reads a bare {"@id": ...} reference as a Dataset with no properties, since it does not follow the
// @id to the page that defines it. The one full Dataset stays on the search page.
const ldBlocks = (html) => [...html.matchAll(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/g)].map((m) => JSON.parse(m[1]));
const nodes = (v) => (v && typeof v === "object" ? [v, ...Object.values(v).flatMap(nodes)] : []);

test("every Dataset in the pages' JSON-LD is complete, and no page holds a bare reference to one", () => {
  const pages = [];
  const walk = (d) => fs.readdirSync(d, { withFileTypes: true }).forEach((e) => (e.isDirectory() ? walk(path.join(d, e.name)) : e.name.endsWith(".html") && pages.push(path.join(d, e.name))));
  walk(DIST);
  let datasets = 0;
  for (const p of pages) {
    for (const n of ldBlocks(fs.readFileSync(p, "utf8")).flatMap(nodes)) {
      if (n["@type"] === "Dataset") {
        datasets++;
        for (const k of ["name", "description", "license", "creator"]) assert.ok(n[k], `${p}: Dataset without ${k}`);
      }
      assert.ok(!(n["@id"] && Object.keys(n).length === 1), `${p}: bare @id reference ${n["@id"]}`);
    }
  }
  assert.ok(datasets >= 1, "the search page carries the Dataset");
});

test("the 404 page names no canonical address and no address to cite", () => {
  const html = read("404.html");
  assert.ok(!html.includes('rel="canonical"'), "404 page has a canonical link");
  assert.ok(!html.includes("/404/"), "404 page names /404/");
});
