# Background maps for the tower map

Issue [#16](https://github.com/dhk/computational-experiments/issues/16). The tower map draws with deck.gl over a US
states outline and needs no tiles. This note compares open and public-domain sources for an optional background,
recommends two, and records how the toggle works. Policies were read on 2026-12-05; the links below are the sources
for every licence and usage claim, so check them again before relying on this later.

## Comparison

| Source | Layers | Licence and attribution | Key, limits, public site | Format and deck.gl | Cost |
|---|---|---|---|---|---|
| **OpenStreetMap standard tiles** (`tile.openstreetmap.org`) | Streets | Data ODbL. Show "© OpenStreetMap contributors" on the map, normally bottom right, not hidden behind a toggle [1] | No key. Allowed: interactive viewing that loads only the tiles in view. Banned: bulk or offline download. Needs a valid Referer and honoured cache headers. Best effort, no SLA, may block without notice, and "access may be withdrawn at any point" for commercial services [1] | Raster XYZ PNG, 256 px. deck.gl `TileLayer` + `BitmapLayer`, no extra library [8] | Free |
| **OSMF vector tiles** (`vector.openstreetmap.org`) | Streets | As above [2] | Same rules as the raster tiles, plus versioned URLs that are retired a few months after each new Shortbread version [2] | Vector MVT (Shortbread schema). Needs MapLibre GL and a style | Free |
| **OpenFreeMap** (`tiles.openfreemap.org`) | Streets in light (Positron), Bright, Liberty, Dark, Fiord, 3D | OpenMapTiles schema on OSM data. Attribution "OpenFreeMap © OpenMapTiles Data from OpenStreetMap", added by MapLibre automatically [3] | No key, no registration, no stated view limits; commercial use allowed. Offline downloads capped at 3,000 tiles [3]. Terms: as is, no warranty, may stop without notice [4] | Vector tiles with MapLibre style URLs, such as `/styles/positron` [5]. Needs MapLibre GL | Free, or self-host (MIT) |
| **Protomaps** | Streets in light, dark and other flavours | Basemap built from OSM, so ODbL attribution applies [6] | Hosted API needs a key, soft limit 1,000,000 tiles a month; commercial use needs a GitHub sponsorship [6]. Self-hosted PMTiles need no key | PMTiles (vector) via the `pmtiles` protocol in MapLibre GL | Self-host: about $1.65 a month to store 110 GB on Cloudflare R2, egress listed at $0; $119.56 a month on AWS with CloudFront at 1 TB out [7]. A US-only extract would be smaller |
| **USGS The National Map** (`basemap.nationalmap.gov`) | Topo (streets, contours, hydrography, names), Shaded Relief, Imagery Only, Imagery Topo, Hydrography [9] | "Free and in the public domain." USGS asks for the credit "Map services and data available from U.S. Geological Survey, National Geospatial Program" [10] | No key and no published rate limit. Coverage: United States and territories; relief also covers Canada, Mexico and Central America at 30 m [11] | ArcGIS cached tiles in Web Mercator, 256 px, path `/tile/{z}/{y}/{x}` [12]. Topo and relief are cached to about zoom 16 (scale 1:9,028) [11][13]. deck.gl `TileLayer` + `BitmapLayer` | Free |
| **AWS Terrain Tiles** (Mapzen, `elevation-tiles-prod`) | Elevation data (not a picture) | Mixed open sources; US data is USGS 3DEP and public domain. Required attribution is a long list of national agencies [14][15] | No key; served from S3 with `Access-Control-Allow-Origin: *` (checked 2026-12-05) | Terrarium-encoded PNG heights. Needs deck.gl `TerrainLayer` or a hillshade shader, so more work than a picture | Free |
| **CARTO basemaps** | Light, dark, Voyager | Credit both OpenStreetMap and CARTO, "prominent and conspicuous" [16] | Free tier now requires a CARTO-issued API key. Fair use 5,000,000 tiles a month non-commercial, 1,000,000 commercial; revocable [16] | Raster XYZ or vector | Free under the caps |
| **Stadia Maps** (Stamen styles) | Light, dark, terrain, watercolour, satellite | OSM and provider credits | Account needed for a public site (domain allow-list); keyless only on localhost [17]. Free plan 200,000 credits a month, "Commercial use not allowed" [18] | Raster XYZ or vector | Free (non-commercial) or $20 a month [18] |

## Recommendation

**Default base: OpenStreetMap standard tiles, drawn desaturated and at 70% opacity.** It is the only keyless streets
source that deck.gl can draw as it is, with no new library on the page. Its attribution is one line that fits on the
map. Its policy fits this page: every tile request comes from a person panning the map. The risk is that service is
best effort and can be withdrawn from commercial sites [1]. The page footer names DHK Consulting, so if traffic grows,
plan to move rather than argue the point.

**Terrain option: USGS Shaded Relief.** It is public domain, needs no key, is built from 3DEP elevation, and covers
the same country as the data. It is cached to about zoom 16 and the map stops at zoom 14, so it never runs out of
detail.

**Not now: OpenFreeMap or self-hosted Protomaps.** Both look better under 160,000 dots (Positron especially), but
vector tiles need MapLibre GL on the page and would move deck.gl into a MapLibre overlay. That touches the lasso
code, which switches deck.gl's own controller on and off, and every other thread editing this page. They are the
upgrade path if OpenStreetMap ever blocks the site or a nicer base becomes worth a dependency: Protomaps' cost calculator puts a
planet-sized archive on Cloudflare at about $11 a month, $5 of it a Workers plan [7], and OpenFreeMap costs nothing but carries no guarantee [4].

**Not recommended:** CARTO now needs a key [16]. Stadia's free plan bans commercial use and needs an account [18].
AWS Terrain Tiles are heights, not a picture, so they would need a renderer of their own.

## How the toggle works

`render/assets/index.html` has a `BASEMAPS` constant with one entry per source: URL template, highest zoom, opacity,
desaturation and attribution. A **Background map** select on the Layers tab offers None, Streets and Terrain.
**Streets is the default** (DHK, 2026-12-06; until then the default was None). With a background on, the page:

- adds a deck.gl `TileLayer` under everything else, with a `BitmapLayer` per tile, from the first paint;
- drops the fill from the states layer, keeping the outlines, so the tiles show through;
- shows the source's attribution in a box at the bottom right of the map from the first paint, as OpenStreetMap's
  policy asks [1].

The choice is kept in the address: no `bg` means Streets, `bg=terrain` means Terrain and `bg=none` means no tiles,
so a shared link keeps what its sender saw. Links made before the default changed, with no `bg`, now open on Streets.

With None selected the page makes no tile requests at all, so it still works as a tile-free static page. With the
Streets default, every visitor's browser now asks `tile.openstreetmap.org` for the tiles in view, so the visitor's
IP address and the page's address (as Referer) reach the OpenStreetMap Foundation; the page sets no Referrer-Policy,
which the tile policy asks for [1]. If tiles fail to load, the hint under the select says so and the map carries on
without them. To swap or add a source, edit `BASEMAPS` and the select; `DEFAULT_BG` names the default.

### Not yet checked

- **Browser rendering.** This was built in a cloud session with no browser and no route to the tile hosts, so the
  toggle has not been seen working. Check both options at `uv run fccasr render --serve` before publishing.
- **CORS.** deck.gl loads tiles with `fetch`, so a tile host must send `Access-Control-Allow-Origin`. OpenStreetMap's
  tiles are widely used this way in deck.gl's own example [8]; USGS's ArcGIS server could not be checked from here.
  If Terrain stays blank and the console shows a CORS error, that host is the cause.

## Sources

1. OSMF, Tile usage policy: https://operations.osmfoundation.org/policies/tiles/
2. OSMF, Vector tile usage policy: https://operations.osmfoundation.org/policies/vector/
3. OpenFreeMap: https://openfreemap.org
4. OpenFreeMap, Terms of service: https://openfreemap.org/tos/
5. OpenFreeMap, Quick start: https://openfreemap.org/quick_start/
6. Protomaps, FAQ: https://protomaps.com/faq
7. Protomaps, Cost calculator: https://docs.protomaps.com/deploy/cost
8. deck.gl, TileLayer: https://deck.gl/docs/api-reference/geo-layers/tile-layer
9. USGS, What are the base map services used in The National Map?: https://www.usgs.gov/faqs/what-are-base-map-services-or-urls-used-national-map
10. USGS, Terms of use and licensing for The National Map: https://www.usgs.gov/faqs/what-are-terms-uselicensing-map-services-and-data-national-map
11. USGS Shaded Relief item info: https://basemap.nationalmap.gov/arcgis/rest/services/USGSShadedReliefOnly/MapServer/info/iteminfo
12. USGS Shaded Relief service: https://basemap.nationalmap.gov/arcgis/rest/services/USGSShadedReliefOnly/MapServer?f=pjson
13. USGS Topo service: https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer?f=pjson
14. Registry of Open Data on AWS, Terrain Tiles: https://registry.opendata.aws/terrain-tiles
15. Tilezen joerd, attribution: https://github.com/tilezen/joerd/blob/master/docs/attribution.md
16. CARTO, Basemap terms: https://www.carto.com/legal/basemap-terms/
17. Stadia Maps, Authentication: https://docs.stadiamaps.com/authentication/
18. Stadia Maps, Pricing: https://stadiamaps.com/pricing/
