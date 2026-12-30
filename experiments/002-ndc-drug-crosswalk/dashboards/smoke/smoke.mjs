// Opens each dashboard in headless Chromium and checks that the in-browser queries answer.
// Prints console errors and timings so a failure says why, not only that it failed.
import { chromium } from 'playwright';

const base = process.argv[2] ?? 'http://localhost:4173/dashboards';
const LIMIT = 120_000;
const browser = await chromium.launch();
let failed = 0;

async function open(path) {
  const page = await browser.newPage();
  const log = [];
  page.on('console', (m) => { if (['error', 'warning'].includes(m.type())) log.push(`${m.type()}: ${m.text()}`); });
  page.on('pageerror', (e) => log.push(`pageerror: ${e.message}`));
  page.on('requestfailed', (r) => log.push(`requestfailed: ${r.url()} ${r.failure()?.errorText}`));
  await page.goto(`${base}${path}`, { waitUntil: 'networkidle' });
  return { page, log };
}

async function check(name, fn) {
  const t0 = Date.now();
  const { page, log } = await open(name.split(' ')[0]);
  let ok = false, note = '';
  try { note = (await fn(page)) ?? ''; ok = true; } catch (e) { note = e.message.split('\n')[0]; }
  // A page error or a failed query breaks rendering silently, so it fails the check even if the text appeared.
  if (log.some((l) => l.startsWith('pageerror') || l.includes('Error in Query'))) { ok = false; note += ' page or query error'; }
  const secs = ((Date.now() - t0) / 1000).toFixed(1);
  console.log(`${ok ? 'PASS' : 'FAIL'} ${name} (${secs}s) ${note}`);
  for (const l of log.slice(0, 20)) console.log(`    ${l}`);
  if (!ok) failed++;
  await page.close();
}

const noLoading = (page) => page.waitForFunction(() => !document.body.innerText.includes('Loading...'), null, { timeout: LIMIT });

async function search(page, text, expect) {
  await page.getByPlaceholder('e.g. 0002-1433-80 or 00002143380').fill(text);
  await page.getByText(expect).first().waitFor({ timeout: LIMIT });
}

await check('/drill-down/ hyphenated NDC', async (p) => {
  await search(p, '0002-1442-11', 'match(es)');
  // The package heading and the drill-down table only render once the pick and its queries resolve.
  await p.getByRole('heading', { name: /Package 00002-1442-11/ }).waitFor({ timeout: LIMIT });
  await p.getByText('Substances, classes, RxNorm and Part B').waitFor({ timeout: LIMIT });
  await noLoading(p);
});
await check('/drill-down/ 11-digit NDC', (p) => search(p, '00002311611', 'match(es)'));
await check('/drill-down/ name search', (p) => search(p, 'trulicity', 'name search'));
await check('/drill-down/ no match', (p) => search(p, '9999-9999-99', 'No package matches'));
for (const path of ['/', '/price-by-class/', '/part-b-vs-nadac/', '/churn/', '/medicaid-map/', '/data-quality/']) {
  await check(`${path} loads`, noLoading);
}
await browser.close();
process.exit(failed ? 1 : 0);
