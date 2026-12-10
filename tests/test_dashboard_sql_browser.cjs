// Live browser agreement against expected rows read directly from disposable SQL.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require(process.env.S06_PLAYWRIGHT_MODULE || '../dashboard/node_modules/playwright-core');

async function check() {
  const url = process.env.S06_DASHBOARD_TEST_URL;
  const expected = JSON.parse(fs.readFileSync(process.env.S06_DASHBOARD_EXPECTED_ROWS, 'utf8'));
  assert(url && expected.length > 0, 'Requires SQL browser harness and expected SQL rows');
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    for (const width of [390, 1440]) {
      const page = await browser.newPage({ viewport: { width, height: 844 } });
      const errors = [];
      page.on('pageerror', error => errors.push(String(error)));
      for (const row of expected) {
        const response = await page.goto(`${url}/monitoring?${new URLSearchParams({ run_id: row.run_id, event_id: row.event_id })}`);
        assert.equal(response.status(), 200);
        assert.equal(await page.locator('.reading-card').count(), 1);
        assert.equal((await page.locator('.reading-value > span').innerText()).replaceAll(',', ''), row.value);
        assert.equal(await page.locator('.reading-value small').innerText(), row.unit);
        assert.equal(await page.locator('.badge').innerText(), `Telemetry ${row.status}`);
        const metadata = Object.fromEntries(await page.locator('.metadata > div').evaluateAll(elements =>
          elements.map(el => [el.querySelector('dt').textContent, el.querySelector('dd').textContent])));
        assert.equal(metadata['Event ID'], row.event_id);
        assert.equal(metadata['Run ID'], row.run_id);
        assert.equal(metadata['Device / site'], row.device_id);
        assert.equal(metadata['Observed at (UTC)'], row.observed_at);
        for (const [label, field] of [['Source ID', 'source_id'], ['Source status', 'source_status'], ['Supplier', 'supplier']]) {
          assert.equal(metadata[label], row[field] ?? 'Not supplied');
        }
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      }
      await page.goto(`${url}/monitoring?run_id=synthetic-run-01&device_id=SITE-02`);
      assert.equal(await page.locator('.reading-card').count(), 1);
      assert(await page.getByText('site2-event', { exact: true }).isVisible());
      await page.goto(`${url}/monitoring?run_id=synthetic-run-01&event_id=other-run-event`);
      assert(await page.getByText('No matching readings', { exact: true }).isVisible());
      await page.goto(`${url}/monitoring?run_id=synthetic-run-01`);
      assert.equal(await page.locator('.reading-card').count(), expected.length);
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      const boxes = await page.locator('.reading-card').evaluateAll(elements => elements.map(el => {
        const r = el.getBoundingClientRect(); return { x: r.x, y: r.y, height: r.height };
      }));
      if (width === 390) {
        assert.equal(new Set(boxes.map(b => b.x)).size, 1);
        for (let i = 1; i < boxes.length; i++) assert(boxes[i].y >= boxes[i - 1].y + boxes[i - 1].height);
      }
      assert.deepEqual(errors, []);
      console.log(`${width} px: ${expected.length} SQL rows agree with browser values, metadata, filters and layout`);
      await page.close();
    }
  } finally {
    await browser.close();
  }
}
check().catch(error => { console.error(error); process.exitCode = 1; });
