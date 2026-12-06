// Headless check for #33: the page's own version helpers, run on a few version.json shapes.
// Usage: node version_check.mjs <index.html>. Prints JSON of the results; the pytest side asserts on it.
import {readFileSync} from 'node:fs';

const html = readFileSync(process.argv[2], 'utf8');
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
const api = new Function(`${['fmt', 'esc', 'DAY_MS', 'freshness', 'versionTag', 'versionRows'].map(grab).join('\n')}
  return {freshness, versionTag, versionRows};`)();

const sha = 'a1b2c3d4e5f60718293a4b5c6d7e8f9012345678';
const real = {schema: 1, synthetic: false, stale_after_days: 14, rendered_at: '2026-12-06T20:00:00+00:00',
  data: {asr: {snapshot_date: '2026-11-29', downloaded_at: '2026-11-30T03:00:00+00:00'},
         uls: {snapshot_date: '2026-11-22', downloaded_at: null}, grid: {snapshot_date: '2026-11-29'},
         same_snapshot: false},
  counts: {structures: 160759, antennas: 259790, paths: 150690, sites: 12},
  code: {commit: sha, short: sha.slice(0, 7), commit_date: '2026-12-06T19:00:00+00:00', branch: null, dirty: true}};
const now = Date.parse('2026-12-05T12:00:00Z');
const out = {
  fresh: api.freshness(real, now),
  stale: api.freshness(real, Date.parse('2026-12-20T00:00:00Z')),
  synthetic: api.freshness({...real, synthetic: true}, now),
  none: api.freshness({}, now),
  tag: api.versionTag(real),
  synTag: api.versionTag({...real, synthetic: true}),
  rows: api.versionRows(real),
  hostile: api.versionRows({...real, data: {...real.data, asr: {snapshot_date: '<img src=x onerror=alert(1)>'}},
                            code: {commit: 'javascript:alert(1)', short: 'x'}}),
};
console.log(JSON.stringify(out));
