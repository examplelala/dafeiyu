/* Read-only production checks for meaningful session labels. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
(async()=>{
 const base=path.resolve(__dirname,'..');
 const domain=JSON.parse(fs.readFileSync(path.join(base,'public-access/config.json'),'utf8').replace(/^\uFEFF/,'')).hosts.slice().sort()[0];
 const origin='https://'+domain;
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
 try{
  const page=await browser.newPage();page.setDefaultTimeout(45000);const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(origin+'/login',{waitUntil:'domcontentloaded'});
  await page.locator('input[name=password]').fill(fs.readFileSync(path.join(base,'remote-access.key'),'utf8').trim());
  await Promise.all([page.waitForURL(origin+'/'),page.locator('form button').click()]);
  await page.locator('.nav[data-section=chat]').click();
  const checks=[];
  for(const id of ['bailong','daxiaojie']){
   await page.locator('.section-link[data-view='+id+']').click();
   await page.locator('#'+id+' .agent-session-name').first().waitFor();
   const data=await page.evaluate(async id=>{const r=await fetch('/api/agents/'+id+'/state');if(!r.ok)throw Error('state unavailable');return r.json();},id);
   assert(data.sessions.length>0);
   assert(data.sessions.every(s=>s.name&&!/^(?:会话\s*)?s\d+$/i.test(s.name)));
   assert(data.sessions.some(s=>['title','first_message','custom','name'].includes(s.name_source)));
   for(const s of data.sessions.filter(s=>s.name_source==='empty'))assert.equal(s.name,'新会话');
   const visible=await page.locator('#'+id+' .agent-session-name').allTextContents();
   assert(visible.every(name=>data.sessions.some(s=>s.name===name)));
   assert.equal(await page.locator('#'+id+' .agent-session-name[title]').count(),data.sessions.length);
   const sources={};for(const s of data.sessions)sources[s.name_source]=(sources[s.name_source]||0)+1;
   checks.push({agent:id,sessions:data.sessions.length,nameSources:sources,noNumberOnlyNames:true,fullTitleTooltips:true});
  }
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({domainLogin:true,checks,pageErrors:errors,originalSessionsChanged:0,messagesSent:0}));
 }finally{await browser.close();}
})().catch(e=>{console.error(e.message);process.exitCode=1;});
