// Opt-in F-04 check against a disposable live stack; never mocks SQL or HTTP.
// S06_F04_CONTROL is a JSON argv prefix for the existing fault proxy control CLI.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { chromium } = require(process.env.S06_PLAYWRIGHT_MODULE || '../dashboard/node_modules/playwright-core');

async function main() {
  const { S06_F04_DASHBOARD: dashboard, S06_F04_API: api,
    S06_F04_RUN_ID: run, S06_F04_OUTPUT: output, S06_F04_PHASE: phase } = process.env;
  assert(dashboard && api && run && output && /^(initial|clean-rerun)$/.test(phase), 'Set all F-04 environment variables');
  const control = JSON.parse(process.env.S06_F04_CONTROL);
  assert(Array.isArray(control) && control.length > 1);
  fs.mkdirSync(output, { recursive: true });
  const records = [];
  function gate(action) {
    const stdout = execFileSync(control[0], [...control.slice(1), action, 'read'], { encoding: 'utf8', timeout: 20000 });
    records.push({ at: new Date().toISOString(), action, stdout });
  }
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    const errors = [];
    page.on('pageerror', error => errors.push(String(error)));
    const params = new URLSearchParams({ run_id: run, event_id: 's06-failure-04' });
    const url = `${dashboard}/monitoring?${params}`;
    async function capture(label, status, event) {
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), '390 px horizontal overflow');
      assert.equal(await page.locator('input[name=run_id]').inputValue(), run);
      assert.equal(await page.locator('input[name=event_id]').inputValue(), event);
      if (status === 200) {
        assert.equal(await page.locator('.reading-card').count(), 1);
        assert.equal(await page.locator('.reading-value > span').innerText(), '31');
        assert.equal(await page.locator('.reading-value small').innerText(), 'deg C');
        assert(await page.getByText(event, { exact: true }).isVisible());
      } else {
        assert.equal(await page.locator('.reading-card').count(), 0);
        assert(await page.getByRole('alert').isVisible());
        assert(await page.getByText('Readings could not be retrieved. Retry after the read service is restored.').isVisible());
        assert(!/postgresql:|synthetic|Traceback|OperationalError|SELECT /i.test(await page.locator('body').innerText()));
      }
      const response = await page.request.get(`${api}/api/v1/s06/readings?${new URLSearchParams({run_id: run, event_id: event})}`);
      assert.equal(response.status(), status);
      assert.equal(response.headers()['cache-control'], 'no-store');
      const body = await response.json();
      if (status === 503) assert.deepEqual(body, { error: 'Read service unavailable' });
      else {
        assert.equal(body.readings.length, 1);
        assert.equal(body.readings[0].event_id, event);
        assert.equal(body.readings[0].numeric_value, '31');
        assert.equal(body.readings[0].unit, 'deg C');
        assert.equal(body.readings[0].run_id, run);
      }
      const screenshot = `${phase}-${label}-390.png`;
      await page.screenshot({ path: path.join(output, screenshot), fullPage: true });
      records.push({ at: new Date().toISOString(), label, status, event_id: event, api: body,
        screenshot, viewport: {width: 390, height: 844}, horizontal_overflow: false });
    }
    assert.equal((await page.goto(`${dashboard}/monitoring?${new URLSearchParams({run_id: run,event_id:'s06-trace-01'})}`)).status(), 200);
    await capture('trace', 200, 's06-trace-01');
    assert.equal((await page.goto(url)).status(), 200);
    await capture('before', 200, 's06-failure-04');
    gate('interrupt');
    assert.equal((await page.reload()).status(), 503);
    await capture('outage', 503, 's06-failure-04');
    gate('restore');
    const [response] = await Promise.all([page.waitForNavigation(), page.getByRole('link', {name:'Retry same request'}).click()]);
    assert.equal(response.status(), 200);
    assert.equal(page.url(), url);
    await capture('restored', 200, 's06-failure-04');
    assert.deepEqual(errors, []);
    console.log(`${phase}: C20 trace and F-04 same-page 503/retry passed at 390 px`);
  } finally {
    try { gate('restore'); }
    finally {
      await browser.close();
      fs.writeFileSync(path.join(output, `${phase}-browser.json`), JSON.stringify(records, null, 2) + '\n');
    }
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
