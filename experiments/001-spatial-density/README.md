# Experiment 001: incremental multiscale spatial density discovery

Research specification: [Open Research Ledger #3](https://github.com/dhk/open-research-ledger/issues/3). Tracking issue: #2.

This directory holds the data pipeline for the experiment's point corpus, the FCC Antenna Structure Registration (ASR) database, and the density methods compared on it.

## Data pipeline

Medallion layers with a star schema in gold, built locally in DuckDB and loaded to BigQuery as Parquet. Design and rationale: [`docs/design/001-bigquery-public-dataset.md`](docs/design/001-bigquery-public-dataset.md).

- **Bronze:** all 12 FCC record types across the registrations, applications and determinations files, every field kept as text, with lineage (source SHA-256, line number, fields beyond the published layout).
- **Silver:** typed tables, a rejects table for values that fail to parse, one current `registration` per registration number with its point, and SCD Type 2 histories of ownership and status. Contact details and the names of people (contacts, signers, people in FAA determinations) are withheld here and stay only in bronze, as is an entity name whose entity type is Individual or not given.
- **Gold:** `fact_registration_snapshot` (the point corpus at every snapshot date), `fact_registration_change` (the weekly delta: inserts, deletes, relocations, status, owner and height changes), and denormalised dimensions `dim_structure`, `dim_owner` (SCD2), `dim_status` (SCD2) and `dim_date`.

Record layouts come from the FCC's published table definitions; see `src/fccasr/schema.py` for sources.

```
uv sync --extra dev                   # uses uv.lock
uv run pytest                         # runs on synthetic data, no network
uv run fccasr sample && uv run fccasr rebuild   # try the whole pipeline on synthetic data
uv run fccasr acquire                 # real FCC files (about 300 MB compressed), via curl if installed
uv run fccasr build <snapshot-date>
```

`acquire` downloads with curl when it is installed, because data.fcc.gov has refused Python's urllib with HTTP 403 while serving curl. Pass `--via python` to force urllib. To download by hand instead, put the three zips in `data/raw/<snapshot-date>/` and run `uv run fccasr register <snapshot-date> --downloaded-at <date>`; the snapshot date is the files' own date (`curl -R` keeps it), and `--downloaded-at` is when you downloaded them, a date or an ISO time with an offset. It is recorded as `retrieved_at` and shown on the map's About panel; without it the panel shows only the snapshot date. `uls-register` takes the same option. Registering again keeps what was recorded for files whose bytes have not changed.

BigQuery setup and loading: [`bigquery/README.md`](bigquery/README.md).

On lobster, start each session with `source /home/dhk/src/ce-publish/scripts/lobster-sync.sh` ([`scripts/lobster-sync.sh`](../../scripts/lobster-sync.sh)). It needs `$D` set to the data folder, refuses to run over uncommitted changes, fetches and detaches at `origin/main` (main itself is checked out in another worktree), runs `uv sync --extra dev --extra density`, and leaves you in this folder with the commit it is on.

## Grid overlays and comparators

The reference method and its comparators, as the specification defines them: overlapping square windows 100, 10 and 3 miles wide at half-width stride (twelve memberships per point), plain grids at the same widths, native H3 cells, H3 k=1 neighbourhoods, and K-means and MiniBatch K-means. All are built on the contiguous-US corpus; the squares run north–south and east–west and are exactly their width tall on the ground, and the common objective and K-means work in an equal-area plane (EPSG:5070, miles). Incremental counts are checked against a full recount under a simulated update stream, and every method is scored on a common fixed-area objective. Choices and definitions: [`docs/design/001-grid-overlays.md`](docs/design/001-grid-overlays.md).

```
uv sync --extra dev --extra density
uv run fccasr density                          # from local gold Parquet; writes results/<snapshot>/grid-overlays.{md,json}
uv run fccasr density --source bigquery        # from the published fcc_wireless dataset
uv run fccasr density --source pack --pack towers.json   # from the published map's data
uv run fccasr density --squares plane         # the first run's squares on the Albers plane (2026-11-29 results)
uv run fccasr density-bq                       # print the bq commands that load the grid cells; --execute runs them
```

`density` also writes every grid's cells to `data/density/<snapshot>/`:

- `grid_cells.parquet`: one row per occupied cell of all 15 layouts, with its count, rank, centre, area and outline as WKT. `density-bq` loads it as `fcc_wireless.exp001_grid_cells` and creates the view `fcc_wireless.v_grid_cells`, which turns the outline into a GEOGRAPHY for Data Studio and GIS tools.
- `grids.json`: the map's grid layer, the densest 4,000 cells of each window, grid and native H3 layout, with the 10 most distinct outlined. `fccasr render` and `fccasr publish` pick it up and add a "Density grid" picker to the tower map, with an opacity slider and a minimum count per cell. Counts cover every structure in the contiguous US, not the map's filters.
- `grids/<layout>.json`: every occupied cell of the six square layouts, for the map's "Every cell" option, loaded only when it is ticked.

First results, snapshot 2026-11-29: [`results/2026-11-29/grid-overlays.md`](results/2026-11-29/grid-overlays.md), with squares on the Albers plane (rerun `fccasr density` for north-up squares). Run from gold Parquet on lobster; its timings are not the controlled benchmark the specification calls for.

## Renderers

A filterable tower map: owner search, status, structure type, height and state, with counts that update as you filter. Licensed transmitters on each structure are drawn as nominal beam wedges (azimuth and horizontal beamwidth at a fixed length you choose) and microwave links as lines. **Wedges are not coverage**: no power, terrain or propagation model is applied.

```
uv run fccasr render --serve                    # latest snapshot from local gold Parquet, at http://127.0.0.1:8001/
uv run fccasr render --source bigquery --serve  # the same from BigQuery (needs an authenticated bq CLI)
uv run fccasr render --source demo --serve      # synthetic national-scale data, labelled as such on the page
uv run fccasr views                             # print the Data Studio view DDL; --execute runs it
```

### Publishing

The public map is the `gh-pages` branch of this repository, served by GitHub Pages at [fcc-wireless.dhk.io](https://fcc-wireless.dhk.io/) (dhk.github.io/computational-experiments/ redirects there once the custom domain is set). Run on the machine that holds the real gold Parquet:

```
uv run fccasr publish             # render with real data, build data/pages/, check GitHub's size limits, print the push
uv run fccasr publish --execute   # push data/pages/ to gh-pages as a single commit, replacing the last publish
```

`publish` refuses synthetic data and any file over GitHub's 100 MB limit. Each publish replaces `gh-pages` with one fresh commit, so map data never accumulates in history.

One-time setup, in this order so the certificate can be issued: add a DNS record `fcc-wireless CNAME dhk.github.io.` at the dhk.io DNS host; in the repository's Settings → Pages, deploy from the `gh-pages` branch, root folder; set the custom domain to `fcc-wireless.dhk.io` and tick Enforce HTTPS once it is offered ([GitHub's guide](https://docs.github.com/en/pages/configuring-a-custom-domain-for-your-github-pages-site/managing-a-custom-domain-for-your-github-pages-site#configuring-a-subdomain)). The map was at `fccasr.dhk.io` until December 2026, before it was shared; that address has no redirect, and its DNS record should be removed once the new one serves, so the name can't be claimed by another Pages site.

`render` writes `data/site/`: `index.html`, `towers.json`, a US states outline, and the licence data as `beams/index.json` (per-structure antenna and path counts) plus one file per 1° tile under `beams/t/`. Zoomed out, the page draws structure counts per area; from zoom 7 it draws each structure, and from zoom 8 it fetches only the tiles in view and draws their beams and microwave paths. Licences whose location cites no ASR structure (rooftops, short poles: most of them) are grouped by filed position into licence sites under `beams/s/`; the page draws them as a layer of their own, off by default, counted per area zoomed out and as rings with their beams from zoom 8. Of the filters, only the address search ring and the drawn area apply to them, since the licence records hold no owner, type or height for the structure; with either set, zoomed out, the page fetches the site tiles the ring or area touches and counts only the sites inside. The page draws with [deck.gl](https://deck.gl) and needs no map tiles, so the folder can be published as a static page anywhere. Browsers refuse `fetch()` from `file://`, hence `--serve`.

An optional **Background map** (streets from OpenStreetMap, terrain from USGS The National Map's shaded relief) is off by default; with it off the page requests no tiles. Sources, licences and the reasons for these two are in [docs/basemaps.md](docs/basemaps.md); the sources are one constant, `BASEMAPS`, in `index.html`.

The filters combine: owner, status, structure type (grouped into towers, tower arrays, poles and masts, on buildings, and other structures), height, state, a radius round an address, and an area drawn on the map. Address search sends the typed text, and nothing else, to OpenStreetMap's [Nominatim](https://nominatim.org/) geocoder, whose [usage policy](https://operations.osmfoundation.org/policies/nominatim/) allows searches a person triggers at up to one a second with attribution; the page waits a second between searches and caches answers. The geocoder is one constant, `GEOCODER`, in `index.html`, so it can be swapped.

Beam data comes from the FCC's ULS licence files (next section). Without them a real-data render shows structures only; the demo shows synthetic beams.

## Licences and beams (ULS)

The FCC's Universal Licensing System says what transmits from each structure: its antennas' bearings and beamwidths, frequencies and microwave paths. The licence pipeline runs alongside the ASR one, under `data/uls/`, and links each licensed site to an ASR structure by the registration number the licence cites, checked against distance.

- **Bronze:** record types HD, EN, LO, AN, FR, PA and EM from the micro, cell, private and commercial land mobile and paging complete files, every field as text with lineage. Layouts are generated from the FCC's own table definitions (edition 2026-07-07), cited in `src/fccasr/uls/layouts.py`.
- **Silver:** typed tables, rejects, and SCD Type 2 histories of licences, locations, antennas, frequencies and paths. Licensee names where the applicant type is Individual or not given, every contact detail, and the HD demographic and qualification answers, stay only in bronze.
- **Gold:** `uls_dim_licence`, `uls_bridge_structure_location` (with match quality and distance), `uls_fact_antenna_snapshot`, `uls_fact_microwave_path` and `uls_fact_change` (the weekly delta: licence, location, antenna, frequency and path records added, removed or edited).

Build ASR first, because the licence gold reads ASR gold:

```
uv run fccasr acquire && uv run fccasr build <snapshot-date>
uv run fccasr uls-acquire                 # real ULS complete files, via curl
uv run fccasr uls-build <snapshot-date>   # bronze, silver, gold and data/uls/reports/<date>.json
uv run fccasr uls-ddl --apply --execute   # BigQuery tables, prefixed uls_
uv run fccasr uls-bq-load <snapshot-date> --execute
uv run fccasr views --beams --execute     # v_beam_wedge and v_microwave_path for Data Studio
uv run fccasr render --serve              # the map, now with beams
```

`uv run fccasr uls-sample && uv run fccasr uls-rebuild` tries it on synthetic data. Column descriptions: [`docs/uls-data-dictionary.md`](docs/uls-data-dictionary.md).

For dashboards, `fccasr views` creates `fcc_wireless.v_tower_map` in BigQuery: one row per structure at the latest snapshot with a `position` GEOGRAPHY, readable structure type and the filter fields, shaped for Data Studio's Google Maps chart (up to 1 million latitude/longitude bubbles, or 1 million GEOGRAPHY vertices per layer, per [Google's reference](https://docs.cloud.google.com/looker/docs/studio/google-maps-reference)). `fccasr views --beams` adds `v_beam_wedge` and `v_microwave_path`.

## Releases: one manifest, two destinations in lock step

Each snapshot is published from one `release-manifest.json` (issue #66), written after both builds:

```
uv run fccasr --data <data> release <snapshot>                # data/release/<snapshot>/release-manifest.json
uv run fccasr --data <data> bq-load <snapshot> --execute      # refuses unless silver and gold match it
uv run fccasr --data <data> uls-bq-load <snapshot> --execute  # same
uv run fccasr --data <data> release-mark <snapshot> --execute # its SHA-256 in the gold and silver dataset descriptions
uv run fccasr --data <data> release-stage <snapshot> <stage>  # checks the Hugging Face stage, adds the manifest to it
uv run fccasr --data <data> parity <snapshot> --expect-public --execute  # BigQuery and the Hub; non-zero on any difference
```

The manifest records the FCC archives (name, SHA-256, download time), the commit that built the data, and for every silver and gold table its file SHA-256, row count, schema, snapshot range and a row fingerprint that DuckDB and BigQuery compute the same way. Gold tables with no rows are left off the Hub, with the reason, and stay in BigQuery. `parity` also fails on any partition expiration, on public bronze or legacy `fcc_asr*` datasets, and, with `--expect-public`, on private gold or silver. The manifest ships at the top of the Hugging Face repo, so anyone can check a download against it.

## Access and licence

Bronze stays private because it holds owners' contact details. Silver and gold are published in BigQuery under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), crediting the FCC as the source; details in [`bigquery/README.md`](bigquery/README.md#licence). The code is [MIT](LICENSE).

## Known limits

- The licence pipeline was also written without the real files. Check `data/uls/reports/<date>.json` on the first run for link rates, duplicate keys and the service mix, and treat the BigQuery views as untested until they run.
- Written without access to the real files (the build environment could not reach fcc.gov). The parser tolerates embedded line breaks, extra or missing trailing fields and non-UTF-8 bytes, and reports each in `data/reports/<date>.json`. The first real run should be checked against those counts.
- The ownership backfill from the applications file assumes application statuses D, W, R and P never took effect. Verify on real data.
- Status history has no backfill yet; the `HS` history wording needs inspecting first.
- `valid_from` and `valid_to` are observation dates at weekly grain; the FCC's own action dates are carried as attributes.
