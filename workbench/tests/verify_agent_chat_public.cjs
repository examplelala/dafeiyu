/* Read-only production verification, through the normal domain login. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
(async()=>{
 const base=path.resolve(__dirname,'..');
 const domain=JSON.parse(fs.readFileSync(path.join(base,'public-access/config.json'),'utf8').replace(/^\uFEFF/,'')).hosts.slice().sort()[0];
 const origin='https://'+domain;
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1000}});
  page.setDefaultTimeout(30000);
  const errors=[];page.on('pageerror',error=>errors.push(error.message));
  const login=await page.goto(origin+'/login',{waitUntil:'domcontentloaded',timeout:30000});
  assert.equal(login.status(),200,'domain login page unavailable');
  const unauthorized=await page.evaluate(async()=>{const r=await fetch('/api/agents');await r.text();return r.status;});
  assert.equal(unauthorized,401);
  await page.locator('input[name=password]').fill(fs.readFileSync(path.join(base,'remote-access.key'),'utf8').trim());
  await Promise.all([page.waitForURL(origin+'/',{timeout:30000}),page.locator('form button').click()]);
  await page.waitForFunction(()=>document.querySelector('[data-agent-nav]')?.hidden===false);
  assert.deepEqual(await page.locator('.sidebar-primary>.nav').allTextContents(),['聊天','鱼缸','事项','任务','记录','总览']);
  const status=await page.evaluate(async()=>{
   const paths=['/api/agents','/api/agents/bailong/state','/api/agents/daxiaojie/state',
    '/api/history/codex/sessions?limit=1','/api/history/claude/sessions?limit=1'];
   return Promise.all(paths.map(async path=>{const r=await fetch(path,{signal:AbortSignal.timeout(30000)});await r.arrayBuffer();return {path,status:r.status};}));
  });
  assert(status.every(row=>row.status===200));
  const avatars=await page.evaluate(async()=>Promise.all(['bailong','daxiaojie'].map(async id=>{
   const r=await fetch('/api/agents/'+id+'/avatar',{signal:AbortSignal.timeout(45000)});
   const body=await r.arrayBuffer();return {id,status:r.status,type:r.headers.get('content-type'),bytes:body.byteLength};
  })));
  assert(avatars.every(row=>row.status===200 && row.type.startsWith('image/') && row.bytes>100));
  const geometry=[];
  for(const id of ['fish','bailong','daxiaojie']){
   if(id==='fish')await page.locator('.nav[data-section=chat]').click();
   await page.locator('.section-link[data-view='+id+']').click();
   if(id!=='fish')await page.locator('#'+id+' .agent-msg').first().waitFor({timeout:60000});
   if(id!=='fish')await page.waitForFunction(id=>document.querySelector('#'+id+' .agent-avatar img')?.naturalWidth>0,id);
   geometry.push(await page.locator('#'+id+' .chat-composer').evaluate(form=>{
    const r=form.getBoundingClientRect();return {y:r.y,height:r.height,bottom:r.bottom,viewport:innerHeight};
   }));
  }
  assert(geometry.every(r=>Math.abs(r.y-geometry[0].y)<2 && Math.abs(r.height-geometry[0].height)<2 && r.bottom<=r.viewport));
  const sendBoundary=await page.evaluate(async()=>{
   const post=async headers=>{const r=await fetch('/api/agents/bailong/send',{method:'POST',headers:{'Content-Type':'application/json',...headers},body:JSON.stringify({text:''})});await r.text();return r.status;};
   return {withoutToken:await post({}),invalidBody:await post({'X-Reminder-Token':document.querySelector('meta[name=reminder-token]').content})};
  });
  assert.deepEqual(sendBoundary,{withoutToken:403,invalidBody:400});
  await page.locator('.nav[data-section=records]').click();
  await page.locator('#history-source').selectOption('claude');
  await page.waitForFunction(()=>document.body.dataset.view==='claude');
  assert.equal(await page.locator('.sidebar-primary .nav[aria-current=page]').getAttribute('data-section'),'records');
  await page.locator('#nav-tools summary').click();
  const managerLink=await page.locator('a[href="https://wbm.'+domain+'/"]').count()>0;
  assert(managerLink);
  assert(await page.locator('#nav-tools a[href="https://wbm.'+domain+'/"]').isVisible());
  const manager=await browser.newPage();
  const managerResponse=await manager.goto('https://wbm.'+domain+'/',{waitUntil:'domcontentloaded',timeout:30000});
  assert.equal(managerResponse.status(),200);
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({domainLogin:true,unauthenticatedAgentsBlocked:true,agentAndHistoryApis:status,
   remoteAgentMessagesLoaded:true,avatars,sixPrimaryEntries:true,groupedHistoryNavigation:true,threeComposersAligned:true,sendBoundary,managerLink:true,managerStatus:200,pageErrors:errors,messagesSent:0}));
 }finally{await browser.close();}
})().catch(error=>{console.error(error.message);process.exitCode=1;});
