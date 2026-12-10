// Browser verification only; the dashboard requires no JavaScript runtime.
const assert = require('node:assert/strict');
const { chromium } = require(process.env.S06_PLAYWRIGHT_MODULE || '../dashboard/node_modules/playwright-core');

async function check() {
  const url = process.env.S06_DASHBOARD_TEST_URL;
  assert(url, 'Set S06_DASHBOARD_TEST_URL to the running fixture dashboard');
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    for (const width of [390, 1440]) {
      const page = await browser.newPage({ viewport: { width, height: 900 } });
      const errors = [];
      page.on('pageerror', error => errors.push(String(error)));
      await page.goto(`${url}/monitoring`);
      assert.equal(await page.locator('.reading-card').count(), 5);
      assert(await page.getByRole('form', { name: 'Reading filters' }).isVisible());
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      const boxes = await page.locator('.reading-card').evaluateAll(elements => elements.map(element => {
        const r = element.getBoundingClientRect();
        return { x: r.x, y: r.y, height: r.height };
      }));
      if (width === 390) {
        assert.equal(new Set(boxes.map(b => b.x)).size, 1);
        for (let i = 1; i < boxes.length; i++) assert(boxes[i].y >= boxes[i - 1].y + boxes[i - 1].height);
      }
      for (const link of await page.locator('nav a, .brand, .filters input, .filters select, .filters button').all()) assert((await link.boundingBox()).height >= 44);
      await page.keyboard.press('Tab');
      assert.equal(await page.locator(':focus').innerText(), 'Skip to readings');
      assert((await page.locator(':focus').boundingBox()).y >= 0);
      await page.keyboard.press('Enter');
      assert.equal(await page.locator(':focus').getAttribute('id'), 'main');
      await page.locator('.metadata dd').first().evaluate(el => el.textContent = 'site-' + 'x'.repeat(250));
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.locator('input[name="event_id"]').fill('s06-trace-01');
      await page.getByRole('button', { name: 'Retrieve readings' }).click();
      await page.waitForURL('**event_id=s06-trace-01');
      assert.equal(await page.locator('.reading-card').count(), 1);
      await page.locator('select[name="device_id"]').selectOption('SITE-02');
      await page.getByRole('button', { name: 'Retrieve readings' }).click();
      await page.getByText('No matching readings', { exact: true }).waitFor();
      await page.goto(`${url}/monitoring?run_id=synthetic-run-01&event_id=unavailable`);
      assert(await page.getByRole('alert').isVisible());
      assert.equal(await page.locator('.reading-card').count(), 0);
      assert(!(await page.content()).includes('private test failure'));
      assert((await page.getByRole('link', { name: 'Retry same request' }).getAttribute('href')).includes('event_id=unavailable'));
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.locator('.filters').evaluate(form => form.dispatchEvent(new Event('submit')));
      assert.equal(await page.locator('.filters').getAttribute('aria-busy'), 'true');
      assert(await page.getByRole('status').isVisible());
      await page.reload();
      assert.equal(await page.locator('.filters').getAttribute('aria-busy'), null);
      assert.deepEqual(errors, []);
      console.log(`${width} px: layout, keyboard, target sizes and long identifiers passed`);
      await page.close();
    }
  } finally {
    await browser.close();
  }
}
check().catch(error => { console.error(error); process.exitCode = 1; });
