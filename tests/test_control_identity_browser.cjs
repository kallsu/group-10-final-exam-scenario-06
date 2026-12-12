// Identity-change races: delayed completions deliberately ignore abort signals.
const assert = require('node:assert/strict');
const {chromium} = require(process.env.S06_PLAYWRIGHT_MODULE || '../dashboard/node_modules/playwright-core');
const url = process.env.S06_CONTROL_BROWSER_URL || 'http://127.0.0.1:18111';

async function check() {
  const browser = await chromium.launch({channel:'msedge',headless:true});
  try {
    const page = await browser.newPage({viewport:{width:390,height:1000}});
    const errors = [];
    page.on('pageerror', error => errors.push(String(error)));
    await page.addInitScript(() => {
      const original = window.fetch;
      window.pendingIdentityRequests = [];
      window.fetch = (path, options) => {
        if (!String(path).startsWith('/control/api/')) return original(path, options);
        return new Promise((resolve, reject) => {
          window.pendingIdentityRequests.push({path, options, resolve, reject, settled:false});
        });
      };
    });
    await page.goto(url + '/control');
    const credential = page.locator('#credential');
    const requests = async () => page.evaluate(() => window.pendingIdentityRequests.length);
    const waitForRequest = async count => page.waitForFunction(
      count => window.pendingIdentityRequests.length === count, count);
    const finish = async (index, body, error = false) => page.evaluate(({index,body,error}) => {
      const pending = window.pendingIdentityRequests[index]; pending.settled = true;
      if (error) pending.reject(new Error(body));
      else pending.resolve({ok:true,json:async () => body});
    }, {index,body,error});
    const submit = name => page.getByRole('button',{name,exact:true}).click();
    const decision = marker => ({run_id:marker,tick_id:marker,devices:[{device_id:'SITE-01',
      candidates:[{command_event_id:'old-command',command:'cool',source:'manual',reason:'manual_request',selected:true,dispatch_status:'acknowledged'}],
      selected_commands:[{command:'cool',reason:'manual_request'}]}]});
    const assertCleared = async () => {
      assert.equal(await page.locator('#results').innerText(),'');
      assert.equal(await page.locator('#history').innerText(),'');
      assert.equal(await page.locator('#control-status').innerText(),'');
      assert.equal(await page.locator('#history-status').innerText(),'');
      assert(await page.locator('#control-error').isHidden());
      assert(await page.locator('#refresh-reports').isDisabled());
      assert.equal(await page.locator('#control-form').getAttribute('aria-busy'),null);
    };

    // Populate a decision and leave its first report request pending.
    await credential.fill('operator-one');
    await submit('Resolve and send'); await waitForRequest(1);
    await finish(0,decision('previous-identity'));
    await waitForRequest(2);
    assert((await page.locator('#results').innerText()).includes('previous-identity'));
    await credential.fill('operator-two'); await assertCleared();
    assert(await page.evaluate(() => window.pendingIdentityRequests[1].options.signal.aborted));
    await finish(1,{run_id:'previous-identity',report:null,report_status:'awaiting_report'});
    await assertCleared();
    await page.waitForTimeout(1200);
    assert.equal(await requests(),2,'Previous identity polling must stop');

    // A finalization can complete after cancellation; it must not render or poll.
    await submit('Resolve and send'); await waitForRequest(3);
    await credential.fill('operator-three');
    await finish(2,decision('late-finalization')); await assertCleared();
    assert.equal(await requests(),3,'Stale finalization must not start report reads');

    // Stale open/queue successes and errors cannot replace the new identity UI.
    for (const [button, failure] of [['Open decision window',false],['Queue command',false],['Queue command',true]]) {
      const index = await requests();
      await submit(button); await waitForRequest(index+1);
      await credential.fill('operator-' + index);
      await finish(index, failure ? 'old identity failure' : {status:'collecting'}, failure);
      await assertCleared();
    }

    // An old finally block must not unlock a newer pending submit.
    let index = await requests();
    await submit('Queue command'); await waitForRequest(index+1);
    await credential.fill('new-submit-owner');
    await submit('Open decision window'); await waitForRequest(index+2);
    await finish(index,{status:'collecting'});
    assert.equal(await page.locator('#control-form').getAttribute('aria-busy'),'true');
    assert(await page.getByRole('button',{name:'Queue command',exact:true}).isDisabled());
    await finish(index+1,{status:'collecting'});
    await page.getByText('Decision window opened. Queue intended commands before resolving.',{exact:true}).waitFor();

    // Previously rendered history and a late history response are also cleared.
    await page.locator('#history-run').fill('identity-test');
    index = await requests(); await submit('Retrieve history'); await waitForRequest(index+1);
    const history = {commands:[{run_id:'identity-test',device_id:'SITE-01',command_event_id:'old-command',
      command:'cool',metadata:{selected:false},report_status:'awaiting_report'}]};
    await finish(index,history);
    await page.locator('#history article').waitFor();
    await credential.fill('history-reader'); await assertCleared();
    index = await requests(); await submit('Retrieve history'); await waitForRequest(index+1);
    await credential.fill('another-reader'); await finish(index,history); await assertCleared();

    // Exercise cancellation of an already scheduled poll, not only an in-flight one.
    index = await requests(); await submit('Resolve and send'); await waitForRequest(index+1);
    await finish(index,decision('scheduled-poll')); await waitForRequest(index+2);
    await finish(index+1,{run_id:'scheduled-poll',report:null,report_status:'awaiting_report'});
    await page.getByText('No device report received. State and effect remain unconfirmed.',{exact:true}).waitFor();
    await credential.fill('last-reader'); await assertCleared();
    await page.waitForTimeout(1200); assert.equal(await requests(),index+2);

    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.deepEqual(errors,[]);
    console.log('390px: identity clearing, abort signals, stale success/error/finally/history, in-flight and scheduled poll regressions passed');
    await page.close();
  } finally { await browser.close(); }
}
check().catch(error => {console.error(error);process.exitCode=1;});
