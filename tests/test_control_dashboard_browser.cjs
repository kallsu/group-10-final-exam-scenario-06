// PR 11 only: actual controller -> external MQTT -> device -> SQL -> browser.
const assert = require('node:assert/strict');
const { chromium } = require(process.env.S06_PLAYWRIGHT_MODULE || '../dashboard/node_modules/playwright-core');
const url = process.env.S06_CONTROL_BROWSER_URL || 'http://127.0.0.1:18111';

async function check() {
  const browser = await chromium.launch({channel:'msedge', headless:true});
  try {
    for (const width of [390,1440]) {
      const page = await browser.newPage({viewport:{width,height:1000}});
      const errors = [], requestUrls = [];
      page.on('pageerror', error => errors.push(String(error)));
      page.on('request', request => requestUrls.push(request.url()));
      await page.goto(url + '/control');
      await page.keyboard.press('Tab');
      assert.equal(await page.locator(':focus').innerText(),'Skip to readings');
      await page.keyboard.press('Enter');
      assert.equal(await page.locator(':focus').getAttribute('id'),'main');
      assert(await page.getByRole('link',{name:'Control',exact:true}).getAttribute('aria-current'));
      for (const control of await page.locator('#control-form > label input, #control-form > label select, button').all()) {
        if (await control.isVisible()) assert((await control.boundingBox()).height >= 44);
      }
      const run = await page.locator('#history-run').inputValue();
      const history = () => page.getByRole('button',{name:'Retrieve history'}).click();
      const newWindow = async (target='groups/GROUP-01', command='cool') => {
        await page.getByRole('button',{name:'New window ID',exact:true}).click();
        await page.locator('#credential').fill('authorized');
        await page.locator('#target').selectOption(target);
        await page.locator('#command').selectOption(command);
        await page.locator('#utc-time').fill('2026-12-12T12:00:00');
      };
      const submit = async name => {
        await page.getByRole('button',{name,exact:true}).click();
        await page.waitForFunction(() => !document.querySelector('#control-form').hasAttribute('aria-busy'));
        assert(await page.locator('#control-error').isHidden(), await page.locator('#control-error').innerText());
      };
      // Non-allowlisted identity: the backend must deny; no optimistic state.
      await page.locator('#credential').fill('other');
      await page.getByRole('button',{name:'Open decision window',exact:true}).click();
      await page.getByRole('alert').filter({hasText:'Permission denied'}).waitFor();
      const deniedHistory = await page.request.get(url + '/control/api/history?run_id=' + run);
      const before = (await deniedHistory.json()).commands.length;
      assert.equal(await page.locator('#results article').count(),0);

      // C06: one selected group command, independent report from each site.
      await newWindow();
      await submit('Open decision window');
      await submit('Queue command');
      assert((await page.locator('#control-status').innerText()).includes('not been dispatched'));
      await submit('Resolve and send');
      await page.waitForFunction(() => [...document.querySelectorAll('#results dd')].filter(el => el.textContent === 'applied').length >= 4, {timeout:30000});
      assert.equal(await page.locator('#results article').count(),2);
      assert((await page.locator('#results').innerText()).includes('SITE-01'));
      assert((await page.locator('#results').innerText()).includes('SITE-02'));
      assert.equal(await page.getByText('room_temperature: 29 deg C',{exact:true}).count(),2);
      assert.equal(await page.getByText('Answers command ID',{exact:true}).count(),2);

      // C22: single-device command is correlated to that device's actual report.
      // First withhold reports at the browser boundary to check unknown/timeout UI.
      await page.route('**/control/api/devices/*/commands/*', async route => {
        const response = await route.fetch(); const body = await response.json();
        body.report = null; body.report_count = 0; body.report_status = 'awaiting_report';
        await route.fulfill({response,json:body});
      });
      await newWindow('devices/SITE-01');
      await submit('Open decision window'); await submit('Queue command'); await submit('Resolve and send');
      await page.getByText(/Report wait timed out/).waitFor({timeout:20000});
      assert.equal(await page.getByText('room_temperature: 29 deg C',{exact:true}).count(),0);
      assert((await page.locator('#results').innerText()).includes('State and effect remain unconfirmed'));
      await page.unroute('**/control/api/devices/*/commands/*');
      await page.getByRole('button',{name:'Refresh device reports',exact:true}).click();
      await page.getByText('room_temperature: 29 deg C',{exact:true}).waitFor({timeout:30000});
      assert.equal(await page.locator('#results .candidate').count(),1);
      assert.equal(await page.getByText('Answers command ID',{exact:true}).count(),1);

      // C09/C04: backend safety OFF defeats manual ON; both candidates visible.
      await newWindow('groups/GROUP-01','switch non-essential load on');
      await page.locator('summary').click();
      await page.locator('#power').fill('1200');
      await submit('Open decision window'); await submit('Queue command'); await submit('Resolve and send');
      await page.waitForFunction(() => [...document.querySelectorAll('#results p')].filter(el => el.textContent === 'electricity_consumption: 900 W').length === 2, {timeout:30000});
      assert.equal(await page.locator('#results .candidate').count(),4);
      assert.equal(await page.locator('#results .candidate.selected').count(),2);
      assert((await page.locator('#results').innerText()).includes('Not selected — not dispatched'));
      await history();
      await page.waitForFunction(() => document.querySelectorAll('#history article').length > 0);
      const historyText = await page.locator('#history').innerText();
      assert(historyText.includes('switch non-essential load on'));
      assert(historyText.includes('switch non-essential load off'));
      assert(historyText.includes('Selection reason'));
      assert(historyText.includes('off'));
      assert((await page.request.get(url + '/control/api/history?run_id=' + run)).ok());
      const after = await (await page.request.get(url + '/control/api/history?run_id=' + run)).json();
      assert.equal(after.commands.length,before+7); // 2 group + 1 device + 4 conflict candidates
      const conflictTick = await page.locator('#tick').inputValue();
      const conflicts = after.commands.filter(row => row.metadata.automation.tick_id === conflictTick);
      assert.equal(conflicts.length,4);
      assert(conflicts.filter(row => row.metadata.selected).every(row => row.latest_report.reported_state === 'off'));
      assert(conflicts.filter(row => !row.metadata.selected).every(row => row.latest_report === null));

      // Explicitly simulated read failure: no stale history; recovery re-queries SQL.
      await page.route('**/control/api/history?**', route => route.fulfill({status:503,contentType:'application/json',body:'{"error":"The service is temporarily unavailable."}'}));
      await history(); await page.locator('#history-error').waitFor({state:'visible'});
      assert.equal(await page.locator('#history article').count(),0);
      await page.unroute('**/control/api/history?**'); await history();
      await page.waitForFunction(() => document.querySelectorAll('#history article').length > 0);
      // Empty history, long filters, input escaping and page width.
      await page.locator('#history-command').fill('missing-' + 'x'.repeat(150)); await history();
      await page.getByText('No matching command history.',{exact:true}).waitFor();
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      assert.equal(await page.evaluate(() => localStorage.length+sessionStorage.length),0);
      assert(requestUrls.every(value => !value.includes('authorized')));
      await page.goto(url + '/monitoring?run_id=' + run);
      const originals = await page.locator('.reading-value').allTextContents();
      for (const expected of ['31','75','true','1,200']) assert(originals.some(value => value.includes(expected)));
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      assert.deepEqual(errors,[]);
      console.log(`${width}px: C06 group reports, C22 correlation, C09 candidates/OFF, permission denial, history/error recovery and layout passed`);
      await page.close();
    }
  } finally { await browser.close(); }
}
check().catch(error => { console.error(error); process.exitCode=1; });
