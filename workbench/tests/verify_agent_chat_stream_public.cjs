/* Read-only domain/SSE checks. No real chat is submitted. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
(async()=>{
 const base=path.resolve(__dirname,'..');
 const domain=JSON.parse(fs.readFileSync(path.join(base,'public-access/config.json'),'utf8').replace(/^\uFEFF/,'')).hosts.slice().sort()[0];
 const origin='https://'+domain;
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
 try{
  const page=await browser.newPage();page.setDefaultTimeout(45000);
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(origin+'/login',{waitUntil:'domcontentloaded'});
  const unauthorized=await page.evaluate(async()=>{const r=await fetch('/api/agents/bailong/events');return r.status;});
  assert.equal(unauthorized,401);
  await page.locator('input[name=password]').fill(fs.readFileSync(path.join(base,'remote-access.key'),'utf8').trim());
  await Promise.all([page.waitForURL(origin+'/'),page.locator('form button').click()]);
  const streams=await page.evaluate(async()=>Promise.all(['bailong','daxiaojie'].map(id=>new Promise((resolve,reject)=>{
   const source=new EventSource('/api/agents/'+id+'/events');
   const timeout=setTimeout(()=>{source.close();reject(Error('SSE connection timed out: '+id));},15000);
   source.addEventListener('reset',event=>{const data=JSON.parse(event.data);clearTimeout(timeout);source.close();resolve({agent:id,resetReceived:true,cursor:Number(event.lastEventId),snapshotMessages:data.messages.length});});
   source.onerror=()=>{clearTimeout(timeout);source.close();reject(Error('SSE connection failed: '+id));};
  }))));
  await page.locator('.nav[data-section=chat]').click();
  await page.locator('.section-link[data-view=bailong]').click();
  await page.locator('#bailong .agent-msg').first().waitFor();
  await page.waitForFunction(()=>document.querySelector('#bailong .agent-presence').textContent.includes('在线'));
  assert(await page.locator('#bailong .agent-connection').textContent().then(t=>t.includes('回复会自动显示')));
  const unique=await page.locator('#bailong .agent-msg').evaluateAll(nodes=>new Set(nodes.map(n=>n.dataset.messageId)).size===nodes.length);
  assert(unique);assert.deepEqual(errors,[]);
  console.log(JSON.stringify({domainLogin:true,unauthenticatedStreamBlocked:true,streams,visibleStreamOnline:true,uniqueMessageIds:true,pageErrors:errors,messagesSent:0}));
 }finally{await browser.close();}
})().catch(e=>{console.error(e.message);process.exitCode=1;});
