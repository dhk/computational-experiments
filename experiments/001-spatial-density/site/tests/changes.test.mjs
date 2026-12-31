// The weekly change report (/changes/): each week's page, Markdown twin, JSON and CSV files say the same
// thing, the newest week is also at /changes/latest.*, and crawlers and agents can find it all.
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const DIST = path.resolve("dist");
const read = (...p) => fs.readFileSync(path.join(DIST, ...p), "utf8");
const idx = JSON.parse(read("changes.json"));
const decode = (s) => s.replace(/<[^>]+>/g, "").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"')
  .replace(/&#39;/g, "'").replace(/&#38;/g, "&").replace(/&amp;/g, "&").replace(/\s+/g, " ").trim();
const csvRows = (text) => text.trim().split("\n").length - 1;

test("the sample has at least one week, newest first, and every week has its files", () => {
  assert.ok(idx.weeks.length >= 1);
  const dates = idx.weeks.map((w) => w.snapshot_date);
  assert.deepEqual(dates, [...dates].sort().reverse());
  for (const d of dates) {
    for (const f of [`changes/${d}/index.html`, `changes/${d}.md`, `changes/${d}.json`]) assert.ok(fs.existsSync(path.join(DIST, f)), f);
  }
});

test("a week's page, Markdown and JSON carry the same sentences and the same counts", () => {
  for (const { snapshot_date: d } of idx.weeks) {
    const w = JSON.parse(read("changes", `${d}.json`));
    const html = decode(read("changes", d, "index.html"));
    const md = read("changes", `${d}.md`);
    assert.ok(md.startsWith(`# ${w.title}\n\nAnswer: ${w.summary[0]}\n`), d);
    for (const s of w.summary) {
      assert.ok(html.includes(s), `${d} page lacks: ${s}`);
      assert.ok(md.includes(s), `${d} Markdown lacks: ${s}`);
    }
    if (w.structures) {
      const total = Object.values(w.structures.counts).reduce((a, b) => a + b, 0);
      assert.equal(total, w.structures.rows_total);
      assert.equal(w.headline.structure_changes, total);
      assert.ok(md.includes(`### Every structure change (${total})`));
    }
  }
});

test("each CSV has every row the JSON counts, and links back from the page", () => {
  for (const { snapshot_date: d } of idx.weeks) {
    const w = JSON.parse(read("changes", `${d}.json`));
    const page = read("changes", d, "index.html");
    for (const dl of w.downloads.filter((x) => x.format === "text/csv")) {
      const f = dl.url.replace(/^\//, "");
      assert.equal(csvRows(read(f)), dl.rows, f);
      assert.ok(page.includes(`href="${dl.url}"`), `${d} page links ${dl.url}`);
    }
    if (w.licences) assert.equal(csvRows(read("changes", d, "licences.csv")), w.licences.rows_total);
    if (w.structures) assert.equal(csvRows(read("changes", d, "structures.csv")), w.structures.rows_total);
  }
});

test("latest.json and latest.md are the newest week, byte for byte", () => {
  const d = idx.weeks[0].snapshot_date;
  assert.equal(read("changes", "latest.json"), read("changes", `${d}.json`));
  assert.equal(read("changes", "latest.md"), read("changes", `${d}.md`));
});

test("no licensee name, contact detail or withheld owner reaches a change file", () => {
  for (const { snapshot_date: d } of idx.weeks) {
    const w = JSON.parse(read("changes", `${d}.json`));
    const text = [read("changes", `${d}.json`), read("changes", `${d}.md`), ...w.downloads.filter((x) => x.format === "text/csv").map((x) => read(x.url.slice(1)))].join("\n");
    assert.ok(!/licensee_name|licensee_frn|street_address|phone|email/i.test(text), d);
    for (const r of w.structures?.rows ?? []) {
      for (const o of [r.owner_before, r.owner_after]) assert.ok(o === null || o === "Name withheld" || /[A-Z]/.test(o));
    }
  }
});

test("week pages link their twin and the feed, carry a complete Dataset, and the index links every week", () => {
  const index = read("changes", "index.html");
  for (const { snapshot_date: d } of idx.weeks) {
    const html = read("changes", d, "index.html");
    assert.match(html, new RegExp(`<link rel="alternate" type="text/markdown" href="/changes/${d}.md"`));
    assert.match(html, /<link rel="alternate" type="application\/atom\+xml"[^>]*href="\/changes\/feed.xml"/);
    assert.match(html, new RegExp(`<link rel="canonical" href="https://fcc-wireless.dhk.io/changes/${d}/"`));
    const ld = JSON.parse(html.match(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/)[1]);
    assert.equal(ld["@type"], "Dataset");
    assert.ok(ld.description.length >= 50 && ld.distribution.length >= 2 && ld.temporalCoverage.includes("/"));
    assert.ok(index.includes(`href="/changes/${d}/"`));
  }
  const feed = read("changes", "feed.xml");
  assert.equal((feed.match(/<entry>/g) ?? []).length, idx.weeks.length);
});

test("llms.txt and For agents point agents at the newest week", () => {
  assert.ok(read("llms.txt").includes("https://fcc-wireless.dhk.io/changes/latest.md"));
  assert.ok(read("for-agents.md").includes("/changes/latest.md"));
});
