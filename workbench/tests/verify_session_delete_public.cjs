/* Production verification without deleting user sessions or sending messages. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
(async()=>{
 const base=path.resolve(__dirname,'..');
 const domain=JSON.parse(fs.readFileSync(path.join(base,'public-access/config.json'),'utf8').replace(/^\uFEFF/,'')).hosts.slice().sort()[0];
 const origin='https://'+domain;
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
 try{
  const page=await browser.newPage();page.setDefaultTimeout(45000);const errors=[];const deletes=[];
  page.on('pageerror',e=>errors.push(e.message));page.on('request',r=>{if(r.url().endsWith('/sessions/delete'))deletes.push(r.url());});
  await page.goto(origin+'/login',{waitUntil:'domcontentloaded'});
  await page.locator('input[name=password]').fill(fs.readFileSync(path.join(base,'remote-access.key'),'utf8').trim());
  await Promise.all([page.waitForURL(origin+'/'),page.locator('form button').click()]);
  await page.locator('.nav[data-section=chat]').click();
  const checks=[];
  for(const id of ['bailong','daxiaojie']){
   await page.locator('.section-link[data-view='+id+']').click();
   await page.locator('#'+id+' .agent-session-delete').first().waitFor();
   const count=await page.locator('#'+id+' .agent-session-delete').count();
   page.once('dialog',dialog=>{assert(dialog.message().includes('永久删除'));assert(dialog.message().includes('飞书'));dialog.dismiss();});
   await page.locator('#'+id+' .agent-session-delete').first().click();
   assert.equal(await page.locator('#'+id+' .agent-session-delete').count(),count);
   checks.push({agent:id,deleteButtons:count,cancelPreservesSessions:true});
  }
  assert.equal(deletes.length,0);
  const boundary=await page.evaluate(async()=>{
   const post=async(token)=>{const r=await fetch('/api/agents/bailong/send',{method:'POST',headers:{'Content-Type':'application/json','X-Reminder-Token':token},body:JSON.stringify({text:''})});return {status:r.status,data:await r.json()};};
   const stale=await post('outdated-page-token');
   const current=await post(document.querySelector('meta[name=reminder-token]').content);
   return {staleStatus:stale.status,staleCode:stale.data.code,staleMessage:stale.data.error,currentStatus:current.status};
  });
  assert.equal(boundary.staleStatus,403);assert.equal(boundary.staleCode,'page_token_expired');
  assert(boundary.staleMessage.includes('刷新'));assert.equal(boundary.currentStatus,400);
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({domainLogin:true,checks,stalePageGetsClearRefreshMessage:true,currentPagePassesSendAuth:true,pageErrors:errors,userSessionsDeleted:0,messagesSent:0}));
 }finally{await browser.close();}
})().catch(e=>{console.error(e.message);process.exitCode=1;});
