#!/usr/bin/env node
/**
 * Vendors the DHK design system's global.css from a local DHK-website checkout.
 *
 *   node scripts/sync-design-system.mjs            copy it and record the commit and hash
 *   node scripts/sync-design-system.mjs --check    fail if the vendored file was edited by hand
 *
 * DHK-website is private, so CI cannot fetch it. The copy is pinned in
 * design-system.json; edit tokens in DHK-website, never here.
 * Set DHK_WEBSITE to the checkout (default ../DHK-website).
 */
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";

const LOCK = "design-system.json";
const TARGET = join("src", "styles", "global.css");
const sha = (buf) => createHash("sha256").update(buf).digest("hex");

if (process.argv.includes("--check")) {
  const lock = JSON.parse(readFileSync(LOCK, "utf8"));
  const got = sha(readFileSync(TARGET));
  if (got !== lock.sha256) {
    console.error(`${TARGET} differs from ${lock.source}@${lock.commit.slice(0, 7)}. Run npm run ds:sync instead of editing it.`);
    process.exit(1);
  }
  console.log(`${TARGET} matches ${lock.source}@${lock.commit.slice(0, 7)}`);
} else {
  const src = resolve(process.env.DHK_WEBSITE ?? "../DHK-website");
  const css = readFileSync(join(src, TARGET));
  const commit = execFileSync("git", ["-C", src, "rev-parse", "HEAD"], { encoding: "utf8" }).trim();
  writeFileSync(TARGET, css);
  writeFileSync(LOCK, JSON.stringify({ source: "dhk/DHK-website", path: "src/styles/global.css", commit, sha256: sha(css) }, null, 2) + "\n");
  console.log(`vendored ${TARGET} from dhk/DHK-website@${commit.slice(0, 7)}`);
}
