#!/usr/bin/env python3
"""Pack a built site (dist/) into what the renderer serves.

Writes into --out:
  fcc-wireless-<snapshot>.sqlite   every page, Markdown twin, JSON and text file, gzipped, one row per address
  release/                  the renderer (index.php, app/, .htaccess), the stylesheet and any file
                            too large for the database (served as a plain file)
  expected.tsv              status, sha256 and path for every stored address, from dist/ itself, for the trial check

HTML pages are stored without the menu: the build leaves <!--#site-header--> where it goes and
the renderer adds it from app/menu.php. The pack stops if a page has no placeholder or still
carries a menu, so one copy of the menu is guaranteed.

  python3 scripts/pack-site.py --dist /abs/dist --out /abs/pack [--map /abs/map] [--previous-db /abs/earlier.sqlite ...] [--server /abs/server] [--max-row-mb 8]

--previous-db (repeatable) names databases of earlier packs. Structure pages that were in one of them
and are not in this build go into a `gone` table, and entries in their own gone tables carry forward
unless the structure is back. The renderer answers those addresses (page, Markdown twin, data.json)
with 410 Gone instead of 404, so search engines drop them (Search Console, 2026-12-30: 11 of the 14
Googlebot 404s were structure pages that left between the 12-06 and 12-27 releases). A database whose
snapshot is later than this build's is skipped with a warning.

--map is a folder written by `fccasr render --canonical https://fcc-wireless.dhk.io/ --site-links`: the tower
map viewer and its data. The map is the home page: its files are copied into the top of release/ as plain
files (its page has its own header, not the site menu), its page is listed in the sitemap as /, and the web
server serves them with gzip where it offers it. A map file may not share an address with a stored page.
Only the Python standard library is used.
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys

PLACEHOLDER = b"<!--#site-header-->"
STORED = {".html": "text/html; charset=utf-8", ".md": "text/markdown; charset=utf-8",
          ".json": "application/json; charset=utf-8", ".txt": "text/plain; charset=utf-8",
          ".csv": "text/csv; charset=utf-8", ".xml": "application/xml; charset=utf-8"}
ATOM = "application/atom+xml; charset=utf-8"  # /changes/feed.xml


def address(rel):
    """dist-relative file -> the address it is served at."""
    rel = "/" + rel.replace(os.sep, "/")
    if rel == "/index.html":
        return "/"
    if rel == "/410/index.html":
        return "/410"
    if rel.endswith("/index.html"):
        return rel[: -len("index.html")]
    if rel == "/404.html":
        return "/404"
    return rel


STRUCTURE_PAGE = re.compile(r"^/structures/[0-9]+/$")


def gone_rows(previous_dbs, current_paths, snapshot):
    """(path, last_seen, gone_since) for each structure page in an earlier pack, or in its gone
    table, that this build does not have."""
    gone = {}
    for prev in previous_dbs:
        old = sqlite3.connect(f"file:{prev}?mode=ro", uri=True)
        try:
            old_snapshot = dict(old.execute("SELECT key, value FROM info"))["snapshot_date"]
            if old_snapshot > snapshot:
                print(f"pack-site: skipping --previous-db {prev}: snapshot {old_snapshot} is later than {snapshot}", file=sys.stderr)
                continue
            if old.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'gone'").fetchone():
                for path, last_seen, since in old.execute("SELECT path, last_seen, gone_since FROM gone"):
                    if path not in current_paths:
                        g = gone.get(path)
                        gone[path] = (max(g[0], last_seen), min(g[1], since)) if g else (last_seen, since)
            for (path,) in old.execute("SELECT path FROM pages WHERE html = 1"):
                if STRUCTURE_PAGE.match(path) and path not in current_paths:
                    g = gone.get(path)
                    gone[path] = (max(g[0], old_snapshot), g[1]) if g else (old_snapshot, snapshot)
        finally:
            old.close()
    return sorted((p, ls, gs) for p, (ls, gs) in gone.items())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--server", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))
    ap.add_argument("--max-row-mb", type=float, default=8.0)
    ap.add_argument("--site-url", default="https://fcc-wireless.dhk.io")
    ap.add_argument("--previous-db", action="append", default=[],
                    help="an earlier pack's database (repeatable); its structure pages missing here answer 410")
    ap.add_argument("--map", help="the rendered map folder (fccasr render --out); copied into release/ as the home page")
    a = ap.parse_args()
    for name, p in (("--dist", a.dist), ("--out", a.out), ("--map", a.map), *(("--previous-db", p) for p in a.previous_db)):
        if p is not None and not os.path.isabs(p):
            sys.exit(f"{name} must be an absolute path")
    for p in a.previous_db:
        if not os.path.isfile(p):
            sys.exit(f"--previous-db {p} is not a file")
        if os.path.dirname(os.path.realpath(p)) == os.path.realpath(a.out):
            sys.exit(f"--previous-db {p} is in --out, which the pack clears; copy it elsewhere first")
    meta = json.load(open(os.path.join(a.dist, "meta.json")))
    snapshot = meta["snapshot_date"]
    if a.map and os.path.exists(os.path.join(a.dist, "index.html")):
        sys.exit("dist/ has its own index.html; with --map the home page is the map, and search is at /search/")
    # A sample build marks every page noindex; read it from the search page (the site's own front page).
    front = os.path.join(a.dist, "search", "index.html")
    if not os.path.exists(front):
        front = os.path.join(a.dist, "index.html")
    sample = b'<meta name="robots" content="noindex"' in open(front, "rb").read()

    os.makedirs(a.out, exist_ok=True)
    db_path = os.path.join(a.out, f"fcc-wireless-{snapshot}.sqlite")
    release = os.path.join(a.out, "release")
    # One database per pack: an earlier snapshot's file left here would stop the deploy, which takes exactly one.
    for f in os.listdir(a.out):
        if f.startswith("fcc-wireless-") and (f.endswith(".sqlite") or f.endswith(".sqlite.part")):
            os.remove(os.path.join(a.out, f))
    if os.path.exists(release):
        shutil.rmtree(release)
    shutil.copytree(os.path.abspath(a.server), release)
    plain_pages = []
    if a.map:
        if not os.path.isfile(os.path.join(a.map, "index.html")) or not os.path.isfile(os.path.join(a.map, "towers.json")):
            sys.exit(f"{a.map} is not a rendered map (no index.html and towers.json)")
        for root, _, files in os.walk(a.map):
            for f in files:
                rel = os.path.relpath(os.path.join(root, f), a.map)
                if rel.startswith(".") or os.path.exists(os.path.join(release, rel)) or os.path.exists(os.path.join(a.dist, rel)):
                    sys.exit(f"map file {rel} clashes with a site or renderer file")
        shutil.copytree(a.map, release, dirs_exist_ok=True)
        plain_pages.append("/")

    con = sqlite3.connect(db_path + ".part")
    con.execute("PRAGMA page_size = 8192")
    con.execute("CREATE TABLE pages (path TEXT PRIMARY KEY, type TEXT NOT NULL, hash TEXT NOT NULL, "
                "html INTEGER NOT NULL, gz BLOB NOT NULL) WITHOUT ROWID")
    con.execute("CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    expected, stored, plain, raw_bytes, gz_bytes = [], 0, 0, 0, 0
    max_row = int(a.max_row_mb * 1024 * 1024)
    for root, dirs, files in os.walk(a.dist):
        dirs.sort()
        for f in sorted(files):
            full = os.path.join(root, f)
            rel = os.path.relpath(full, a.dist)
            body = open(full, "rb").read()
            ext = os.path.splitext(f)[1].lower()
            path = address(rel)
            if ext == ".html" and len(body) > max_row:
                # A page must go through the renderer to get its menu and its trial check.
                sys.exit(f"{rel}: {len(body)} bytes is over --max-row-mb; raise it or split the page")
            if ext not in STORED or len(body) > max_row:
                dest = os.path.join(release, rel)
                if os.path.exists(dest):
                    sys.exit(f"{rel} clashes with a renderer file")
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copyfile(full, dest)
                plain += 1
                continue
            html = ext == ".html"
            if html:
                if body.count(PLACEHOLDER) != 1:
                    sys.exit(f"{rel}: expected one menu placeholder, found {body.count(PLACEHOLDER)}")
                if b'class="site-header"' in body or b'class="nav-link' in body:
                    sys.exit(f"{rel}: carries its own menu; the menu belongs in server/app/menu.php")
            expected.append(({"/404": 404, "/410": 410}.get(path, 200), hashlib.sha256(body).hexdigest(), path))
            gz = gzip.compress(body, compresslevel=9, mtime=0)
            con.execute("INSERT INTO pages VALUES (?, ?, ?, ?, ?)",
                        (path, ATOM if path.endswith("/feed.xml") else STORED[ext], hashlib.sha256(body).hexdigest()[:20], 1 if html else 0, gz))
            stored += 1
            raw_bytes += len(body)
            gz_bytes += len(gz)
    current = {r[0] for r in con.execute("SELECT path FROM pages WHERE html = 1")}
    con.execute("CREATE TABLE gone (path TEXT PRIMARY KEY, last_seen TEXT NOT NULL, gone_since TEXT NOT NULL) WITHOUT ROWID")
    gone = gone_rows(a.previous_db, current, snapshot)
    con.executemany("INSERT INTO gone VALUES (?, ?, ?)", gone)
    info = {"gone": "1", "snapshot_date": snapshot, "site_url": a.site_url, "sample": "1" if sample else "0", "pages": str(stored),
            "plain_pages": json.dumps(plain_pages)}
    con.executemany("INSERT INTO info VALUES (?, ?)", sorted(info.items()))
    con.commit()
    con.execute("VACUUM")
    con.close()
    os.replace(db_path + ".part", db_path)
    with open(os.path.join(a.out, "expected.tsv"), "w") as fh:
        for status, h, path in sorted(expected, key=lambda e: e[2]):
            fh.write(f"{status}\t{h}\t{path}\n")
    release_files = sum(len(fs) for _, _, fs in os.walk(release))
    print(json.dumps({"snapshot_date": snapshot, "database": db_path, "addresses": stored,
                      "database_bytes": os.path.getsize(db_path), "raw_bytes": raw_bytes, "gzip_bytes": gz_bytes,
                      "plain_files": plain, "release_files": release_files, "gone_pages": len(gone),
                      "newly_gone": sum(1 for g in gone if g[2] == snapshot)}, indent=2))


if __name__ == "__main__":
    main()
