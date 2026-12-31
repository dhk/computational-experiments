# fcc-wireless.dhk.io

The public site for Experiment 001, in the same shape as drugs.dhk.io (github.com/dhk/drugs): one page per
structure with a Markdown twin and a data.json, hubs by state and city, `llms.txt`, For agents and Access
pages, all served by a small PHP renderer from one SQLite file per snapshot. The interactive map is the
home page, served as plain files beside it; look-up by number is at `/search/`.

**Status:** live since 2026-12-27 on the Namecheap host that serves drugs.dhk.io. It is released each week
by `../scripts/weekly-release.sh` (see `../docs/weekly-snapshots.md`), which deploys by itself once every
check passes.

## How it fits together

1. `fccasr site-export --out <folder>` reads ASR and ULS gold for one snapshot and writes static JSON:
   `meta.json`, one `structures/<ASR number>.json` per structure page, `places/<state>.json` for the hubs,
   and sharded search files covering every structure. No street address, contact detail or licensee name
   is exported, and withheld owner names stay withheld.
2. This Astro site reads that folder (`SITE_DATA`) and writes, per structure, the page, its Markdown twin
   (`/structures/<n>.md`) and `data.json`; per state and city, a page and a Markdown twin; plus `/llms.txt`,
   `/for-agents/`, `/access/`, `/meta.json` and the search shards. Structure pages carry no snapshot date,
   so a page changes only when its own data does.
3. Pages, twins and JSON call the same functions in `src/lib/view.ts` and `src/lib/twins.ts`;
   `tests/parity.test.mjs` checks the built files agree, and that the hubs reach every structure page.
4. `fccasr render --out <map folder> --canonical https://fcc-wireless.dhk.io/ --site-links` writes the map,
   and `scripts/pack-site.py --map <map folder>` copies it into the top of the release as plain files: the
   map is the home page. Links to `/map/` from the weeks it lived there are sent on to `/` (`.htaccess`), and
   the browser keeps their `#map=...` view.

Without `SITE_DATA`, it builds from `sample-data/`, a made-up export, and every page says so and asks
crawlers to stay away.

## Weekly change report

`/changes/` lists every week the export compares; `/changes/<snapshot date>/` says what changed in sentences
and tables, with a Markdown twin, the week's JSON and CSV files of every structure and licence record change.
`/changes/latest.md` and `/changes/latest.json` are always the newest week, and `/changes/feed.xml` is an Atom
feed. Each week page carries a schema.org `Dataset` with its files. All of it comes from the export's
`changes/` folder (`src/lib/changes.ts`); `tests/changes.test.mjs` checks page, twin, JSON and CSV agree.

## Which structures get a page

`site-export --gate current` (the default) pages every built or granted structure (160,564 on the 2026-12-06
snapshot), so a tower has a page before its licences arrive and the snapshot deltas can show them coming in
(DHK's choice, 2026-12-27). `--gate linked` pages only those that an active FCC licence names, through a
licensed antenna or a microwave path (61,339 on 2026-12-06). Either way every structure is in the search files and on the map. `meta.json` counts both, so
the export itself shows what each gate would publish. A structure the FCC files with no state goes under a
"State not given" hub (`/states/xx/`), so the hubs still reach every page.

## Crawlers

The renderer answers `/robots.txt`, `/sitemap.xml` and `/sitemaps/<n>.xml` (10,000 pages each, the map
first). robots.txt names the search engines and AI crawlers and allows them, with
`Content-Signal: search=yes, ai-input=yes, ai-train=yes`, matching DHK's 2026-12-16 choice for
drugs.dhk.io. Every page has a canonical address, a Markdown twin linked as `rel="alternate"`,
`rel="describedby"` to `/llms.txt`, and schema.org data (a `Place` per structure, a `Dataset` on the home
page).

## Commands

```
npm ci
npm test                                   # build from sample-data, then check pages, twins and JSON agree, and the renderer
SITE_DATA=/abs/export npm test             # the same on a real export
npm run dev                                # local preview (no menu: the renderer adds it)
npm run ds:check                           # vendored design system matches its pinned commit
```

A real build on lobster, from `experiments/001-spatial-density` (paths from the root `CLAUDE.md`):

```
D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
uv sync --extra dev --extra density        # render needs the density extra (numpy)
uv run fccasr --data "$D" site-export --snapshot-date <week> --uls-snapshot-date <week> --out /home/dhk/data/fcc-site/export
uv run fccasr --data "$D" render --snapshot-date <week> --uls-snapshot-date <week> --out /home/dhk/data/fcc-site/map --canonical https://fcc-wireless.dhk.io/ --site-links
cd site && npm ci && SITE_DATA=/home/dhk/data/fcc-site/export npx astro build
python3 scripts/pack-site.py --dist "$PWD/dist" --out /home/dhk/data/fcc-site/pack --map /home/dhk/data/fcc-site/map
cd /home/dhk/data/fcc-site/pack/release && SITE_DB=$(ls ../fcc-wireless-*.sqlite) php -S 127.0.0.1:8098 index.php
scripts/deploy-renderer.sh --user <cpanel user> --host <host> --key /abs/key --pack /home/dhk/data/fcc-site/pack   # dry run; --execute by hand needs DHK's yes
```

The weekly release (`../scripts/site-release.sh`) runs these same steps for one week, then deploys.

Structure pages that leave the data answer 410 Gone, not 404. `pack-site.py --previous-db <earlier pack's
database>` (repeatable) lists every structure page that an earlier pack had and this build does not in a `gone`
table, carrying forward the earlier packs' own gone tables; the renderer answers those addresses (page, Markdown
twin, data.json) with 410 and the `/410` page. The weekly release passes every pack database it still has
(`/home/dhk/data/fcc-site/weekly/*/pack` and the 12-06 pack in `/home/dhk/data/fcc-site-deploy/pack`), plus
any in `SITE_PREVIOUS_DBS` (colon-separated). Search Console reported these as 404s on 2026-12-30.

## The renderer and the deploy

`server/`, `scripts/pack-site.py` and `scripts/deploy-renderer.sh` are drugs.dhk.io's, copied from
dhk/drugs at 0e76d7d with the `drugs_` prefix renamed `site_`. Two additions: robots.txt names crawlers and
carries the content signal, and the pack takes `--map`, puts the map at `/` and lists it in the sitemap. See dhk/drugs'
README for the renderer's behaviour (one menu in `server/app/menu.php`, byte-for-byte parity with the build,
ETags, gzip, the trial check before the one-pointer switch, and what each deploy keeps). The two copies
should become one shared package once both sites are live.

## Design system

`src/styles/global.css` is a byte-for-byte copy of DHK-website's, pinned in `design-system.json`, the same
pin as dhk/drugs. Change tokens there and run `ds:sync`; never edit the copy.

## Licence

Code: MIT. Data: CC BY 4.0, Dave Holmes-Kinsella, from FCC public data. Not affiliated with or endorsed by
the FCC.
