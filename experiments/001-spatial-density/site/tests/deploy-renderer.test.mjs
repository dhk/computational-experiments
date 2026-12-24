// Runs scripts/deploy-renderer.sh against a fake host: `ssh` runs the remote command in a
// temporary home folder, rsync copies for real, and the local php plays the server's PHP.
// Checks the dry run, the trial check that blocks a bad upload, the one-pointer switch, the
// rollback line, the deploy lock, an interrupted switch, the keeping policy, and that no run can
// overwrite a live or kept release or database.
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";

const SCRIPT = path.resolve("scripts/deploy-renderer.sh");
const ok = (cmd) => spawnSync("bash", ["-c", cmd]).status === 0;
const ready = ok("command -v rsync") && ok("php -r 'exit(class_exists(\"SQLite3\") ? 0 : 1);'");
const skip = ready ? false : "needs rsync and php with sqlite3";

function setup() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "rdeploy-"));
  const home = path.join(root, "home"), bin = path.join(root, "bin"), pack = path.join(root, "pack");
  fs.mkdirSync(home); fs.mkdirSync(bin);
  fs.writeFileSync(path.join(bin, "ssh"), [
    "#!/usr/bin/env bash",
    'while [ $# -gt 0 ]; do case "$1" in -p|-i|-o|-l) shift 2;; -*) shift;; *) shift; break;; esac; done',
    // FAIL_ON makes the fake host drop the connection on a matching command (an interrupted run).
    'if [ -n "${FAIL_ON:-}" ] && [[ "$*" == *"$FAIL_ON"* ]]; then exit 255; fi',
    `cd "${home}" && exec bash -c "$*"`,
  ].join("\n") + "\n", { mode: 0o755 });
  const r = spawnSync("python3", ["scripts/pack-site.py", "--dist", path.resolve("dist"), "--out", pack], { encoding: "utf8" });
  assert.equal(r.status, 0, r.stderr);
  // The live static release the renderer replaces.
  const old = path.join(home, "fcc-wireless.dhk.io", "releases", "20261215T023356Z");
  fs.mkdirSync(old, { recursive: true });
  fs.writeFileSync(path.join(old, "index.html"), "static");
  fs.symlinkSync("releases/20261215T023356Z", path.join(home, "fcc-wireless.dhk.io", "current"));
  const run = (...args) => {
    const env = { ...process.env, PATH: `${bin}:${process.env.PATH}` };
    if (args[0] && typeof args[0] === "object") Object.assign(env, args.shift());
    return spawnSync("bash", [SCRIPT, "--user", "u", "--host", "h", "--pack", pack, ...args], { env, encoding: "utf8" });
  };
  return { home, pack, run, base: path.join(home, "fcc-wireless.dhk.io") };
}

test("a dry run changes nothing", { skip }, () => {
  const t = setup();
  const r = t.run();
  assert.equal(r.status, 0, r.stderr);
  assert.match(r.stdout, /DRY RUN/);
  assert.deepEqual(fs.readdirSync(t.base).sort(), ["current", "releases"]);
});

test("a deploy uploads, passes the trial, switches the one live link and prints the way back", { skip }, () => {
  const t = setup();
  const r = t.run("--release", "r1", "--execute");
  assert.equal(r.status, 0, r.stderr + r.stdout);
  assert.match(r.stdout, /trial check: all \d+ addresses match/);
  assert.equal(fs.readlinkSync(path.join(t.base, "current")), "releases/r1");
  assert.match(fs.readlinkSync(path.join(t.base, "releases", "r1", "db.sqlite")), /^\.\.\/\.\.\/db\/fcc-wireless-\d{4}-\d{2}-\d{2}\.r1\.sqlite$/);
  assert.ok(!fs.existsSync(path.join(t.base, "db", "current.sqlite")), "the release carries its own database link");
  assert.ok(!fs.existsSync(path.join(t.base, ".deploy-lock")), "the lock is released");
  assert.deepEqual(fs.readdirSync(t.base).filter((f) => f.startsWith(".current")), [], "no temporary link is left");
  assert.match(r.stdout, /To switch back: .*releases\/20261215T023356Z/);
  assert.ok(fs.existsSync(path.join(t.base, "releases", "20261215T023356Z", "index.html")), "the static release is kept");
  // The live site renders through the default database link.
  const page = spawnSync("php", ["app/check.php", "--show", "/states/"], { cwd: path.join(t.base, "current"), encoding: "utf8" });
  assert.match(page.stderr, /^200/);
  assert.match(page.stdout, /aria-current="page">States</);
  const mode = (p) => (fs.statSync(p).mode & 0o777).toString(8);
  assert.equal(mode(path.join(t.base, "releases", "r1", "index.php")), "644");
  assert.equal(mode(path.join(t.base, "releases", "r1", "app")), "755");
});

test("a render that differs from the build stops before anything switches", { skip }, () => {
  const t = setup();
  const exp = path.join(t.pack, "expected.tsv");
  const lines = fs.readFileSync(exp, "utf8").split("\n");
  lines[0] = lines[0].replace(/\t[0-9a-f]{64}\t/, "\t" + "0".repeat(64) + "\t");
  fs.writeFileSync(exp, lines.join("\n"));
  const r = t.run("--release", "r1", "--execute");
  assert.equal(r.status, 1);
  assert.match(r.stderr, /trial check failed/);
  assert.equal(fs.readlinkSync(path.join(t.base, "current")), "releases/20261215T023356Z");
  assert.ok(!fs.existsSync(path.join(t.base, ".deploy-lock")), "a failed run still releases the lock");
});

test("a release name that exists, or a dot name, stops before anything is uploaded", { skip }, () => {
  const t = setup();
  for (const bad of [".", "..", ".hidden"]) {
    const r = t.run("--release", bad, "--execute");
    assert.equal(r.status, 2, bad);
    assert.match(r.stderr, /bad --release/);
  }
  const r = t.run("--release", "20261215T023356Z", "--execute");
  assert.equal(r.status, 1);
  assert.match(r.stderr, /already exists/);
  assert.equal(fs.readFileSync(path.join(t.base, "releases", "20261215T023356Z", "index.html"), "utf8"), "static");
  assert.ok(!fs.existsSync(path.join(t.base, "db")) || fs.readdirSync(path.join(t.base, "db")).length === 0, "no database uploaded");
});

test("a second deploy of the same snapshot leaves the live release alone, and the way back is renderer to renderer", { skip }, () => {
  const t = setup();
  assert.equal(t.run("--release", "r1", "--execute").status, 0);
  const db = path.join(t.base, "db");
  const firstDb = path.basename(fs.readlinkSync(path.join(t.base, "releases", "r1", "db.sqlite")));
  const before = fs.statSync(path.join(db, firstDb)).mtimeMs;
  // A failed trial for the same snapshot must not touch the live release or its database.
  const exp = path.join(t.pack, "expected.tsv");
  const good = fs.readFileSync(exp, "utf8");
  fs.writeFileSync(exp, good.replace(/\t[0-9a-f]{64}\t/, "\t" + "0".repeat(64) + "\t"));
  const bad = t.run("--release", "r2", "--execute");
  assert.equal(bad.status, 1);
  assert.equal(fs.readlinkSync(path.join(t.base, "current")), "releases/r1");
  assert.equal(fs.statSync(path.join(db, firstDb)).mtimeMs, before);
  fs.writeFileSync(exp, good);
  const r = t.run("--release", "r3", "--execute");
  assert.equal(r.status, 0, r.stderr + r.stdout);
  assert.equal(fs.readlinkSync(path.join(t.base, "current")), "releases/r3");
  assert.match(fs.readlinkSync(path.join(t.base, "releases", "r3", "db.sqlite")), /\.r3\.sqlite$/);
  assert.ok(fs.existsSync(path.join(db, firstDb)), "the replaced release keeps its database");
  const back = r.stdout.match(/To switch back: ssh -p 21098 \S+ "(.*)"$/m)[1];
  assert.match(back, /'releases\/r1'/);
  assert.equal(spawnSync("bash", ["-c", back], { cwd: path.join(t.base, "..") }).status, 0);
  assert.equal(fs.readlinkSync(path.join(t.base, "current")), "releases/r1");
  // After the switch back the live site renders from r1's own database through the default lookup.
  const page = spawnSync("php", ["app/check.php", "--show", "/states/"], { cwd: path.join(t.base, "current"), encoding: "utf8", env: { ...process.env, SITE_DB: "" } });
  assert.match(page.stderr, /^200/);
  const where = spawnSync("php", ["-r", "require 'app/renderer.php'; echo realpath(site_db_path());"], { cwd: path.join(t.base, "current"), encoding: "utf8", env: { ...process.env, SITE_DB: "" } });
  assert.equal(path.basename(where.stdout), firstDb);
});

test("a dropped connection at the switch leaves the old release live, releases the lock, and the next run works", { skip }, () => {
  const t = setup();
  const r = t.run({ FAIL_ON: "mv -Tf '.current." }, "--release", "r1", "--execute");
  assert.notEqual(r.status, 0);
  assert.equal(fs.readlinkSync(path.join(t.base, "current")), "releases/20261215T023356Z");
  assert.ok(!fs.existsSync(path.join(t.base, ".deploy-lock")));
  const again = t.run("--release", "r2", "--execute");
  assert.equal(again.status, 0, again.stderr + again.stdout);
  assert.equal(fs.readlinkSync(path.join(t.base, "current")), "releases/r2");
});

test("a deploy stops while another holds the lock, and leaves that lock alone", { skip }, () => {
  const t = setup();
  fs.mkdirSync(path.join(t.base, ".deploy-lock"));
  fs.writeFileSync(path.join(t.base, ".deploy-lock", "owner"), "other\n");
  const r = t.run("--release", "r1", "--execute");
  assert.equal(r.status, 1);
  assert.match(r.stderr, /another deploy holds .*\(release other\)/);
  assert.ok(!fs.existsSync(path.join(t.base, "releases", "r1")), "nothing uploaded");
  assert.equal(fs.readFileSync(path.join(t.base, ".deploy-lock", "owner"), "utf8"), "other\n");
  assert.equal(fs.readlinkSync(path.join(t.base, "current")), "releases/20261215T023356Z");
});

test("old renderer releases go with their databases; live, previous, static and pre-link releases stay", { skip }, () => {
  const t = setup();
  // A renderer release from before db.sqlite links, served through db/current.sqlite.
  const legacy = path.join(t.base, "releases", "20261215T050404Z");
  fs.mkdirSync(path.join(legacy, "app"), { recursive: true });
  fs.writeFileSync(path.join(legacy, "app", "renderer.php"), "<?php");
  fs.mkdirSync(path.join(t.base, "db"));
  fs.writeFileSync(path.join(t.base, "db", "fcc-wireless-2026-12-14.20261215T050404Z.sqlite"), "old");
  fs.symlinkSync("fcc-wireless-2026-12-14.20261215T050404Z.sqlite", path.join(t.base, "db", "current.sqlite"));
  fs.writeFileSync(path.join(t.base, "db", "fcc-wireless-2026-12-01.orphan.sqlite"), "orphan");
  for (const r of ["r1", "r2", "r3", "r4"]) assert.equal(t.run("--release", r, "--keep", "2", "--execute").status, 0, r);
  const rels = fs.readdirSync(path.join(t.base, "releases")).sort();
  assert.deepEqual(rels, ["20261215T023356Z", "20261215T050404Z", "r3", "r4"]);
  const dbs = fs.readdirSync(path.join(t.base, "db")).sort();
  assert.deepEqual(dbs.filter((f) => f !== "current.sqlite").map((f) => f.replace(/^fcc-wireless-\d{4}-\d{2}-\d{2}\./, "")).sort(),
    ["r3.sqlite", "r4.sqlite", "20261215T050404Z.sqlite"].sort());
  for (const r of ["r3", "r4"]) assert.ok(fs.existsSync(path.join(t.base, "releases", r, "db.sqlite")), `${r} can still be switched to`);
  assert.equal(t.run("--release", "r5", "--keep", "x").status, 2);
});

test("the first deploy to a new subdomain folder, with no live release yet, goes live and prints no way back", { skip }, () => {
  const t = setup();
  fs.rmSync(t.base, { recursive: true, force: true });
  const r = t.run("--release", "first", "--execute");
  assert.equal(r.status, 0, r.stderr + r.stdout);
  assert.equal(fs.readlinkSync(path.join(t.base, "current")), "releases/first");
  assert.doesNotMatch(r.stdout, /To switch back/);
  const page = spawnSync("php", ["app/check.php", "--show", "/states/"], { cwd: path.join(t.base, "current"), encoding: "utf8" });
  assert.match(page.stderr, /^200/);
});
