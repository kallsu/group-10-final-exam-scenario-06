const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require(process.env.S06_PLAYWRIGHT_MODULE);
const root=process.cwd(),work=process.argv[2];
(async()=>{const browser=await chromium.launch({channel:'msedge',headless:true});
try{while(!fs.existsSync(path.join(work,'stop'))){for(const name of fs.readdirSync(work).filter(n=>n.endsWith('.json')&&!n.endsWith('.result.json'))){
const file=path.join(work,name),resultFile=file.replace(/\.json$/,'.result.json');if(fs.existsSync(resultFile))continue;
const task=JSON.parse(fs.readFileSync(file,'utf8'));let page=await browser.newPage({viewport:{width:390,height:844}}),result={status:'pass',case_id:task.case_id,run_id:task.run_id,observed_at:new Date().toISOString(),readings:[]};
try{for(const item of task.events){const response=await page.goto(task.url+'/monitoring?'+new URLSearchParams({run_id:task.run_id,event_id:item.event_id}));
if(task.outage){assert.equal(response.status(),503);assert(await page.getByRole('alert').isVisible());assert.equal(await page.locator('.reading-card').count(),0);}
else{assert.equal(response.status(),200);assert.equal(await page.locator('.reading-card').count(),item.processed?1:0);
if(item.processed){const r=item.processed;const text=await page.locator('.reading-card').innerText();assert(text.includes(item.event_id));assert(text.includes(r.unit));assert(text.includes(r.status));
const displayed=await page.locator('.reading-value').innerText();const expected=r.numeric_value===null?String(r.boolean_value):Number(r.numeric_value).toLocaleString('en-US');assert(displayed.includes(expected));}}
result.readings.push({event_id:item.event_id,http_status:response.status(),displayed_text:await page.locator('main').innerText()});
assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));}
if(task.history&&task.history.length){await page.goto(task.url+'/control');await page.locator('#history-run').fill(task.run_id);await page.getByRole('button',{name:'Retrieve history',exact:true}).click();await page.waitForFunction(()=>document.querySelectorAll('#history article').length>0);
const text=await page.locator('#history').innerText();for(const row of task.history){assert(text.includes(row.command_event_id));assert(text.includes(row.command));if(row.metadata.selected)assert(text.includes(row.latest_report.event_id));}
result.history_text=text;assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));}
const screenshot=path.resolve(root,task.screenshot);assert(screenshot.startsWith(path.join(root,'docs','pr18')+path.sep));fs.mkdirSync(path.dirname(screenshot),{recursive:true});await page.screenshot({path:screenshot,fullPage:true});result.screenshot=task.screenshot;
}catch(error){result.status='fail';result.error=String(error);}finally{await page.close();fs.writeFileSync(resultFile,JSON.stringify(result));console.log(task.case_id,result.status);}}
await new Promise(r=>setTimeout(r,200));}}finally{await browser.close();}})().catch(e=>{console.error(e);process.exitCode=1});
