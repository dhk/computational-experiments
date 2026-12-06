// Headless check for #32: licence sites follow the address search ring and the drawn area.
// Usage: node site_geo_check.mjs <index.html> <rendered site folder>
// Pulls the page's own functions out of index.html, feeds them every site tile of a render,
// and compares the counts they give against a brute-force count. Prints JSON; exits 1 on a mismatch.
import {readFileSync, readdirSync} from 'node:fs';
import {join} from 'node:path';

const [page, site] = process.argv.slice(2);
const html = readFileSync(page, 'utf8');

// The source of a top-level `function name(...) {...}` or `const name = ...;` line from the page.
function grab(name) {
  let i = html.indexOf(`\nfunction ${name}(`);
  if (i >= 0) {
    let k = html.indexOf('{', html.indexOf(')', i)), depth = 0;
    for (; k < html.length; k++) {
      if (html[k] === '{') depth++;
      else if (html[k] === '}' && --depth === 0) return html.slice(i, k + 1);
    }
  }
  i = html.indexOf(`\nconst ${name} =`);
  if (i >= 0) return html.slice(i, html.indexOf('\n', i + 1));
  throw new Error(`${name} not found in the page`);
}
const names = ['distM', 'geoOn', 'inGeo', 'siteOk', 'geoSiteKeys', 'clusterSites', 'clusterSitesInGeo',
               'cluster', 'inPoly', 'circlePoly', 'cacheKey'];
const R_EARTH = 6371008.8, RADIUS_PX = 40;
const B = JSON.parse(readFileSync(join(site, 'beams', 'index.json'), 'utf8'));
const tiles = new Map();
for (const f of readdirSync(join(site, 'beams', 's'))) {
  tiles.set('s:' + f.replace(/\.json$/, ''), JSON.parse(readFileSync(join(site, 'beams', 's', f), 'utf8')));
}
const siteSet = new Set(Object.keys(B.site_tiles || {}));
const state = {nearGeo: null, areaPoly: null};
const api = new Function('B', 'tiles', 'siteSet', 'state', 'R_EARTH', 'RADIUS_PX', `
  let view = {zoom: 5};
  const get = () => state;
  ${names.map(grab).join('\n').replace(/\bnearGeo\b/g, 'state.nearGeo').replace(/\bareaPoly\b/g, 'state.areaPoly')}
  return {siteOk, geoSiteKeys, clusterSites, clusterSitesInGeo, circlePoly, geoOn};`)(B, tiles, siteSet, state, R_EARTH, RADIUS_PX);

// Brute force, written independently of the page.
function hav(a, b, c, d) {
  const r = Math.PI / 180, x = Math.sin((c - a) * r / 2) ** 2 + Math.cos(a * r) * Math.cos(c * r) * Math.sin((d - b) * r / 2) ** 2;
  return 2 * R_EARTH * Math.asin(Math.sqrt(x));
}
function inside(P, x, y) {
  let c = false;
  for (let i = 0, j = P.length - 1; i < P.length; j = i++)
    if ((P[i][1] > y) !== (P[j][1] > y) && x < (P[j][0] - P[i][0]) * (y - P[i][1]) / (P[j][1] - P[i][1]) + P[i][0]) c = !c;
  return c;
}
function brute() {
  let n = 0;
  for (const t of tiles.values()) for (let j = 0; j < t.sites.lat.length; j++) {
    const la = t.sites.lat[j], lo = t.sites.lon[j];
    if (state.nearGeo && hav(state.nearGeo.lat, state.nearGeo.lon, la, lo) > state.nearGeo.m) continue;
    if (state.areaPoly && !inside(state.areaPoly, lo, la)) continue;
    n++;
  }
  return n;
}
const sum = a => a.reduce((s, g) => s + g.n, 0);
// Zoomed in: the per-tile masks, summed over every tile.
function maskCount() {
  let n = 0;
  for (const t of tiles.values()) { const ok = api.siteOk(t); n += ok ? ok.reduce((s, v) => s + v, 0) : t.sites.lat.length; }
  return n;
}
// Put the ring on the densest site tile's mean position, so it holds sites.
const [, dense] = Object.entries(B.site_tiles).sort((a, b) => b[1][0] - a[1][0])[0];
const ring = (lat, lon, m) => ({lat, lon, m, ring: api.circlePoly(lat, lon, m)});
const area = [[dense[4] - 0.6, dense[3] - 0.4], [dense[4] + 0.5, dense[3] - 0.5], [dense[4] + 0.3, dense[3] + 0.6], [dense[4] - 0.4, dense[3] + 0.3]];
const cases = {
  ring: [ring(dense[3], dense[4], 40000), null],
  area: [null, area],
  both: [ring(dense[3] + 0.2, dense[4] + 0.2, 30000), area],
  cleared: [null, null],
  empty_ring: [ring(0, -150, 5000), null],
};
const out = {}; let fail = false;
for (const [name, [nearGeo, areaPoly]] of Object.entries(cases)) {
  state.nearGeo = nearGeo; state.areaPoly = areaPoly;
  const want = brute();
  const zoomedOut = api.geoOn() ? sum(api.clusterSitesInGeo()) : sum(api.clusterSites());
  const zoomedIn = maskCount();
  out[name] = {brute: want, zoomed_out: zoomedOut, zoomed_in: zoomedIn};
  if (zoomedOut !== want || zoomedIn !== want) fail = true;
}
// The ring and area cases must actually exclude sites, or the check proves nothing.
const total = out.cleared.brute;
for (const k of ['ring', 'area', 'both']) if (!(out[k].brute > 0 && out[k].brute < total)) fail = true;
console.log(JSON.stringify(out));
process.exit(fail ? 1 : 0);
