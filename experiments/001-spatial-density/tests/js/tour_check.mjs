// Headless check for the walkthrough's card placement and the background default.
// Usage: node tour_check.mjs <index.html>. Pulls the page's own functions out of index.html,
// runs them on fixed cases, prints "ok" lines and exits 1 on the first wrong answer.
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
// BASEMAPS spans several lines: take it up to its closing "};".
const bm = html.slice(html.indexOf('\nconst BASEMAPS = {'), html.indexOf('\n};', html.indexOf('\nconst BASEMAPS = {')) + 3);
const api = new Function(`${bm}\n${['clamp', 'DEFAULT_BG', 'bgFromParam', 'tourPlace'].map(grab).join('\n')}
  return {bgFromParam, tourPlace, DEFAULT_BG};`)();

let bad = 0;
const eq = (got, want, what) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}: ${JSON.stringify(got)}${ok ? '' : ' want ' + JSON.stringify(want)}`);
  if (!ok) bad++;
};
const {bgFromParam, tourPlace, DEFAULT_BG} = api;
eq(DEFAULT_BG, 'streets', 'default background');
eq(bgFromParam(null), 'streets', 'no bg in the address');
eq(bgFromParam('none'), '', 'bg=none');
eq(bgFromParam('terrain'), 'terrain', 'bg=terrain');
eq(bgFromParam('constructor'), 'streets', 'bg naming an object property');
eq(bgFromParam('x'), 'streets', 'unknown bg');

const box = (left, top, width, height) => ({left, top, width, height, right: left + width, bottom: top + height});
const W = 340, H = 200, VW = 1440, VH = 900;
const inView = p => p.left >= 8 && p.top >= 8 && p.left + W <= VW - 8 && p.top + H <= VH - 8;
eq(tourPlace(null, W, H, VW, VH, false), {left: 550, top: 350}, 'no box: centred');
eq(tourPlace(box(20, 300, 280, 40), W, H, VW, VH, false), {left: 312, top: 300}, 'panel control: to its right');
eq(tourPlace(box(1300, 10, 60, 30), W, H, VW, VH, false), {left: 948, top: 10}, 'top-right button: to its left');
const big = tourPlace(box(320, 48, 1120, 852), W, H, VW, VH, false);
eq(inView(big), true, 'the whole map: card stays in the window');
eq(tourPlace(box(0, 60, 390, 500), W, H, 390, 800, true), {left: 8, top: 592}, 'phone, box high: card at the bottom');
eq(tourPlace(box(0, 600, 390, 40), W, H, 390, 800, true), {left: 8, top: 8}, 'phone, box low: card at the top');
eq(tourPlace(box(10, 10, 20, 20), W, 1000, 600, 500, false).top, 8, 'card taller than the window: pinned to the top');
process.exit(bad ? 1 : 0);
