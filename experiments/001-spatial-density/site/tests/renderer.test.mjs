// The renderer serves every built address from the snapshot database, byte for byte what the
// static build had (with the menu from server/app/menu.php), plus redirects, 404s, ETags,
// gzip, robots.txt and sitemaps.
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";
import { spawnSync } from "node:child_process";

const HAS_PHP = spawnSync("php", ["-r", "exit(class_exists('SQLite3') || extension_loaded('pdo_sqlite') ? 0 : 1);"]).status === 0;
const skip = HAS_PHP ? false : "php with sqlite is not installed";
const dist = path.resolve("dist");
let out, db, rel;

function pack() {
  if (out) return;
  out = fs.mkdtempSync(path.join(os.tmpdir(), "pack-"));
  const r = spawnSync("python3", ["scripts/pack-site.py", "--dist", dist, "--out", out], { encoding: "utf8" });
  assert.equal(r.status, 0, r.stderr);
  const info = JSON.parse(r.stdout);
  db = info.database;
  rel = path.join(out, "release");
}
// A real export has hundreds of thousands of addresses: one hash line each is far over Node's 1 MiB default.
const php = (args, input) => {
  const r = spawnSync("php", [path.join(rel, "app", "check.php"), "--db", db, ...args], { input, maxBuffer: 1024 * 1024 * 1024 });
  if (r.error) throw r.error;
  return r;
};
function show(p, ...more) {
  const r = php(["--show", p, ...more]);
  const [status, ...hdr] = r.stderr.toString().trim().split("\n");
  return { status: Number(status), headers: Object.fromEntries(hdr.map((l) => [l.slice(0, l.indexOf(":")), l.slice(l.indexOf(":") + 2)])), body: r.stdout };
}
const header = (p) => spawnSync("php", ["-r", `require '${path.join(rel, "app", "menu.php")}'; echo site_site_header($argv[1]);`, p], { encoding: "utf8" }).stdout;

test("every built address renders as the built file, with the menu added", { skip }, () => {
  pack();
  const expected = fs.readFileSync(path.join(out, "expected.tsv"), "utf8").trim().split("\n").map((l) => l.split("\t"));
  assert.ok(expected.length > 20);
  const got = php([], expected.map((e) => e[2]).join("\n") + "\n").stdout.toString().trim().split("\n");
  assert.deepEqual(got, expected.map(([s, h, p]) => `${s} ${h} ${p}`));
  // And the full page: the built file with the placeholder replaced by the menu.
  for (const [p, file] of [["/search/", "search/index.html"], ["/states/", "states/index.html"], ["/for-agents/", "for-agents/index.html"]]) {
    const built = fs.readFileSync(path.join(dist, file), "utf8");
    assert.equal(show(p).body.toString(), built.replace("<!--#site-header-->", header(p)));
  }
  assert.match(show("/states/").body.toString(), /class="nav-link active" aria-current="page">States</);
});

test("structure pages: page, Markdown twin and data.json, with redirects and 404s", { skip }, () => {
  pack();
  const id = fs.readdirSync(path.join(dist, "structures"), { withFileTypes: true }).find((d) => d.isDirectory()).name;
  const page = show(`/structures/${id}/`);
  assert.equal(page.status, 200);
  assert.equal(page.headers["Content-Type"], "text/html; charset=utf-8");
  assert.equal(show(`/structures/${id}/index.html`).body.toString(), page.body.toString());
  assert.equal(show(`/structures/${id}/?utm=x`).body.toString(), page.body.toString());
  const moved = show(`/structures/${id}?a=1`);
  assert.equal(moved.status, 301);
  assert.equal(moved.headers.Location, `/structures/${id}/?a=1`);
  assert.equal(show(`/structures/${id}.md`).headers["Content-Type"], "text/markdown; charset=utf-8");
  assert.equal(show(`/structures/${id}/data.json`).body.toString(), fs.readFileSync(path.join(dist, "structures", id, "data.json"), "utf8"));
  const missing = show("/structures/0000000/");
  assert.equal(missing.status, 404);
  assert.match(missing.body.toString(), /There is no page at this address/);
  for (const bad of ["/../etc/passwd", "/structures/%2e%2e/x", "/app/check.php"]) assert.equal(show(bad).status, 404, bad);
  assert.equal(show("/", "--method", "POST").status, 405);
});

test("ETags, HEAD and gzip", { skip }, () => {
  pack();
  const first = show("/states/");
  assert.equal(show("/states/", "--if-none-match", first.headers.ETag).status, 304);
  const head = show("/states/", "--method", "HEAD");
  assert.equal(head.status, 200);
  assert.equal(head.body.length, 0);
  const md = show("/states.md", "--gzip");
  assert.equal(md.headers["Content-Encoding"], "gzip");
  assert.equal(zlib.gunzipSync(md.body).toString(), fs.readFileSync(path.join(dist, "states.md"), "utf8"));
  assert.equal(show("/states/", "--gzip").headers["Content-Encoding"], undefined, "HTML is sent plain; the server compresses it");
  // gzip and plain bytes are different representations: different strong ETags, and a 304 keeps Vary.
  const plain = show("/states.md");
  assert.notEqual(md.headers.ETag, plain.headers.ETag);
  assert.match(md.headers.ETag, /-gz"$/);
  const notModified = show("/states.md", "--gzip", "--if-none-match", md.headers.ETag);
  assert.equal(notModified.status, 304);
  assert.equal(notModified.headers.Vary, "Accept-Encoding");
  assert.equal(show("/states.md", "--if-none-match", md.headers.ETag).status, 200, "a gzip ETag does not validate the plain bytes");
  assert.equal(show("/states.md", "--gzip", "--if-none-match", plain.headers.ETag).status, 200, "nor the other way round");
  for (const refused of ["gzip;q=0", "gzip; q=0.0, identity", "*;q=0", "br"]) {
    assert.equal(show("/states.md", "--accept-encoding", refused).headers["Content-Encoding"], undefined, refused);
  }
  for (const allowed of ["gzip;q=0.5", "br, gzip", "*", "identity;q=1, *;q=0.1"]) {
    assert.equal(show("/states.md", "--accept-encoding", allowed).headers["Content-Encoding"], "gzip", allowed);
  }
});

test("an alias address marks the current page in the menu, as its own address does", { skip }, () => {
  pack();
  assert.match(show("/states/index.html").body.toString(), /class="nav-link active" aria-current="page">States</);
  assert.equal(show("/states/index.html").body.toString(), show("/states/").body.toString());
});

test("a page too large for one row stops the pack instead of losing its menu", { skip: false }, () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "big-"));
  const d = path.join(tmp, "dist");
  fs.mkdirSync(path.join(d, "big"), { recursive: true });
  fs.writeFileSync(path.join(d, "meta.json"), JSON.stringify({ snapshot_date: "2026-01-01" }));
  fs.writeFileSync(path.join(d, "index.html"), "<html><!--#site-header--></html>");
  fs.writeFileSync(path.join(d, "big", "index.html"), "<html><!--#site-header-->" + "x".repeat(200_000) + "</html>");
  const r = spawnSync("python3", ["scripts/pack-site.py", "--dist", d, "--out", path.join(tmp, "out"), "--max-row-mb", "0.1"], { encoding: "utf8" });
  assert.notEqual(r.status, 0);
  assert.match(r.stderr, /over --max-row-mb/);
});

test("robots.txt and sitemaps list every HTML page", { skip }, () => {
  pack();
  const robots = show("/robots.txt").body.toString();
  assert.match(robots, /Sitemap: https:\/\/fcc-wireless\.dhk\.io\/sitemap\.xml/);
  if (process.env.SITE_DATA) assert.doesNotMatch(robots, /Disallow/, "a real build lets crawlers in");
  else assert.match(robots, /Disallow: \//, "the sample build asks crawlers to stay away");
  assert.match(show("/sitemap.xml").body.toString(), /<loc>https:\/\/fcc-wireless\.dhk\.io\/sitemaps\/1\.xml<\/loc>/);
  // Shards of 10,000 pages: every shard the index lists is served, and the one after it is not.
  const shards = [...show("/sitemap.xml").body.toString().matchAll(/\/sitemaps\/(\d+)\.xml/g)].map((m) => Number(m[1]));
  assert.deepEqual(shards, shards.map((_, i) => i + 1));
  // Addresses are listed in path order, so on real data the ~30,000 state and city hubs fill the first
  // shards and the structure pages come later: look across every shard.
  const urls = shards.flatMap((n) => {
    const r = show(`/sitemaps/${n}.xml`);
    assert.equal(r.status, 200, String(n));
    return [...r.body.toString().matchAll(/<loc>https:\/\/fcc-wireless\.dhk\.io([^<]+)<\/loc>/g)].map((m) => m[1]);
  });
  assert.ok(urls.includes("/search/") && urls.includes("/states/") && urls.some((u) => u.startsWith("/structures/")));
  assert.ok(!urls.includes("/404") && !urls.some((u) => u.endsWith(".md")));
  assert.equal(show(`/sitemaps/${shards.length + 1}.xml`).status, 404);
});

test("the release is a handful of files and the stylesheet is one of them", { skip }, () => {
  pack();
  const files = [];
  const walk = (d) => { for (const e of fs.readdirSync(d, { withFileTypes: true })) e.isDirectory() ? walk(path.join(d, e.name)) : files.push(path.relative(rel, path.join(d, e.name))); };
  walk(rel);
  assert.ok(files.length < 15, files.join(", "));
  assert.ok(files.some((f) => f.startsWith("_astro/") && f.endsWith(".css")));
  assert.ok(files.includes("index.php") && files.includes(".htaccess") && files.includes(path.join("app", ".htaccess")));
});

test("robots.txt on a real build welcomes search engines and AI crawlers by name", { skip }, () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "real-"));
  const d = path.join(tmp, "dist");
  fs.cpSync(dist, d, { recursive: true });
  // The pack reads "sample" from the search page's noindex; take it out to stand in for a real build.
  const searchPage = path.join(d, "search", "index.html");
  fs.writeFileSync(searchPage, fs.readFileSync(searchPage, "utf8").replace('<meta name="robots" content="noindex">', ""));
  const r = spawnSync("python3", ["scripts/pack-site.py", "--dist", d, "--out", path.join(tmp, "out")], { encoding: "utf8" });
  assert.equal(r.status, 0, r.stderr);
  const realDb = JSON.parse(r.stdout).database;
  const robots = spawnSync("php", [path.join(tmp, "out", "release", "app", "check.php"), "--db", realDb, "--show", "/robots.txt"]).stdout.toString();
  for (const agent of ["Googlebot", "Bingbot", "ClaudeBot", "Claude-SearchBot", "GPTBot", "OAI-SearchBot", "PerplexityBot", "CCBot"]) {
    assert.match(robots, new RegExp(`^User-agent: ${agent}$`, "m"), agent);
  }
  assert.match(robots, /^Content-Signal: search=yes, ai-input=yes, ai-train=yes$/m);
  assert.ok(!/Disallow/.test(robots));
  assert.match(robots, /Sitemap: https:\/\/fcc-wireless\.dhk\.io\/sitemap\.xml/);
});

test("the map is the home page: packed as plain files at / and listed in the sitemap", { skip }, () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "map-"));
  const map = path.join(tmp, "map");
  fs.mkdirSync(path.join(map, "beams"), { recursive: true });
  fs.writeFileSync(path.join(map, "index.html"), "<html><title>map</title></html>");
  fs.writeFileSync(path.join(map, "towers.json"), "{}");
  fs.writeFileSync(path.join(map, "beams", "index.json"), "{}");
  const r = spawnSync("python3", ["scripts/pack-site.py", "--dist", dist, "--out", path.join(tmp, "out"), "--map", map], { encoding: "utf8" });
  assert.equal(r.status, 0, r.stderr);
  const release = path.join(tmp, "out", "release");
  for (const f of ["index.html", "towers.json", path.join("beams", "index.json")]) assert.ok(fs.existsSync(path.join(release, f)), f);
  const mapDb = JSON.parse(r.stdout).database;
  const sm = spawnSync("php", [path.join(release, "app", "check.php"), "--db", mapDb, "--show", "/sitemaps/1.xml"]).stdout.toString();
  assert.match(sm, /<loc>https:\/\/fcc-wireless\.dhk\.io\/<\/loc>/);
  const htaccess = fs.readFileSync(path.join(release, ".htaccess"), "utf8");
  assert.match(htaccess, /^DirectoryIndex index\.html index\.php$/m);
  assert.match(htaccess, /^RewriteRule \^map\/\?\$ \/ \[R=301,L\]$/m);
  // A map file that would hide a stored page stops the pack.
  fs.writeFileSync(path.join(map, "meta.json"), "{}");
  const clash = spawnSync("python3", ["scripts/pack-site.py", "--dist", dist, "--out", path.join(tmp, "out3"), "--map", map], { encoding: "utf8" });
  assert.notEqual(clash.status, 0);
  assert.match(clash.stderr, /meta\.json clashes/);
  const bad = spawnSync("python3", ["scripts/pack-site.py", "--dist", dist, "--out", path.join(tmp, "out2"), "--map", path.join(tmp, "nothing")], { encoding: "utf8" });
  assert.notEqual(bad.status, 0);
});

test("a pack folder reused for a later snapshot keeps one database", { skip: false }, () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "repack-"));
  const out = path.join(tmp, "out");
  fs.mkdirSync(out);
  fs.writeFileSync(path.join(out, "fcc-wireless-2000-01-01.sqlite"), "older snapshot");
  fs.writeFileSync(path.join(out, "keep.txt"), "not a pack database");
  const r = spawnSync("python3", ["scripts/pack-site.py", "--dist", dist, "--out", out], { encoding: "utf8" });
  assert.equal(r.status, 0, r.stderr);
  const dbs = fs.readdirSync(out).filter((f) => f.endsWith(".sqlite"));
  assert.deepEqual(dbs, [path.basename(JSON.parse(r.stdout).database)]);
  assert.ok(fs.existsSync(path.join(out, "keep.txt")));
});

// Search Console, 2026-12-30: 11 of 14 Googlebot 404s were structure pages that left the data between
// the 12-06 and 12-27 releases. With --previous-db they answer 410 Gone, and stay gone in later packs.
test("structure pages that left the data answer 410, and the gone list carries forward", { skip }, () => {
  pack();
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "gone-"));
  // An earlier pack: this build's database, dated earlier, with one more structure page and one
  // gone entry for a structure that is back in this build.
  // 0000001 to 0000003 stand in for structures with no page in this build (ASR numbers have no leading
  // zero, so a real export has none of them either); the structure
  // that comes back is one this build has, so the test also holds for a real export (weekly release).
  const back = fs.readdirSync(path.join(dist, "structures"), { withFileTypes: true }).find((d) => d.isDirectory()).name;
  const earlier = path.join(tmp, "earlier.sqlite");
  fs.copyFileSync(db, earlier);
  const sql = [
    "UPDATE info SET value = '2000-01-01' WHERE key = 'snapshot_date';",
    "INSERT INTO pages SELECT '/structures/0000001/', type, hash, html, gz FROM pages WHERE path = '/search/';",
    `INSERT INTO gone VALUES ('/structures/${back}/', '1999-12-25', '2000-01-01');`,
    "INSERT INTO gone VALUES ('/structures/0000002/', '1999-12-18', '1999-12-25');",
  ].join("\n");
  const q = spawnSync("python3", ["-c", "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.executescript(sys.stdin.read()); c.commit()", earlier], { input: sql, encoding: "utf8" });
  assert.equal(q.status, 0, q.stderr);
  const packWith = (out, prev) => {
    const r = spawnSync("python3", ["scripts/pack-site.py", "--dist", dist, "--out", out, "--previous-db", prev], { encoding: "utf8" });
    assert.equal(r.status, 0, r.stderr);
    return JSON.parse(r.stdout);
  };
  const info = packWith(path.join(tmp, "out"), earlier);
  assert.equal(info.gone_pages, 2);
  assert.equal(info.newly_gone, 1);
  const rel2 = path.join(tmp, "out", "release");
  const at = (p) => {
    const r = spawnSync("php", [path.join(rel2, "app", "check.php"), "--db", info.database, "--show", p]);
    return { status: Number(r.stderr.toString().trim().split("\n")[0]), body: r.stdout.toString() };
  };
  for (const p of ["/structures/0000001/", "/structures/0000001", "/structures/0000002/"]) {
    const r = at(p);
    assert.equal(r.status, 410, p);
    assert.match(r.body, /This structure's page was removed/, p);
  }
  for (const p of ["/structures/0000001.md", "/structures/0000001/data.json"]) {
    const r = at(p);
    assert.equal(r.status, 410, p);
    assert.match(r.body, /^Gone: /, p);
  }
  assert.equal(at(`/structures/${back}/`).status, 200, "a structure that is back is not gone");
  assert.equal(at("/structures/0000003/").status, 404, "an address that never had a page is still 404");
  assert.equal(at("/410").status, 410);
  assert.ok(!at("/sitemaps/1.xml").body.includes("/410"), "the 410 page is not in the sitemap");
  // The next pack, given only this one, keeps both gone entries.
  const kept = path.join(tmp, "kept.sqlite");
  fs.copyFileSync(info.database, kept);
  assert.equal(packWith(path.join(tmp, "out2"), kept).gone_pages, 2);
  // A previous database inside --out would be deleted by the pack, so it is refused.
  const inside = spawnSync("python3", ["scripts/pack-site.py", "--dist", dist, "--out", path.join(tmp, "out"), "--previous-db", info.database], { encoding: "utf8" });
  assert.notEqual(inside.status, 0);
});

test("the weekly change pages are served, typed and listed in the sitemap, and the menu has Changes", { skip }, () => {
  pack();
  const d = JSON.parse(fs.readFileSync(path.join(dist, "changes.json"), "utf8")).weeks[0].snapshot_date;
  assert.equal(show(`/changes/${d}/`).status, 200);
  assert.equal(show(`/changes/${d}`).status, 301);
  assert.equal(show(`/changes/${d}/licences.csv`).headers["Content-Type"], "text/csv; charset=utf-8");
  assert.equal(show("/changes/feed.xml").headers["Content-Type"], "application/atom+xml; charset=utf-8");
  assert.equal(show("/changes/latest.md").headers["Content-Type"], "text/markdown; charset=utf-8");
  const sitemap = show("/sitemaps/1.xml").body.toString();
  for (const p of ["/changes/", `/changes/${d}/`]) assert.ok(sitemap.includes(`<loc>https://fcc-wireless.dhk.io${p}</loc>`), p);
  assert.match(show("/changes/").body.toString(), /class="nav-link active" aria-current="page">Changes</);
});
