/* Read-only production checks: owner login, deep link, history and manager entry. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
(async()=>{
 const base=path.resolve(__dirname,'..');
 const domain=JSON.parse(fs.readFileSync(path.join(base,'public-access/config.json'),'utf8').replace(/^\uFEFF/,'')).hosts.slice().sort()[0];
 const origin='https://'+domain;
 const result=JSON.parse(fs.readFileSync(path.join(base,'worker-state/local-windows/production-result.json'),'utf8'));
 const identity=process.env.LOCAL_WINDOW_ID||result.window_id;
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];page.on('pageerror',e=>errors.push(e.message));page.setDefaultTimeout(45000);
  assert.equal((await page.goto(origin+'/?view=local-windows&window='+identity,{waitUntil:'domcontentloaded'})).status(),200);
  assert.equal(new URL(page.url()).pathname,'/login');assert.equal(await page.locator('[name=window]').inputValue(),identity);
  assert.equal(await page.evaluate(async()=> (await fetch('/api/local-windows')).status),401);
  await page.locator('[name=password]').fill(fs.readFileSync(path.join(base,'remote-access.key'),'utf8').trim());
  await Promise.all([page.waitForURL(origin+'/?view=local-windows&window='+identity),page.locator('form button').click()]);
  await page.locator('#local-windows .lw-pane[data-window-id="'+identity+'"]').waitFor();
  await page.locator('#local-windows .agent-card').first().waitFor();
  assert.equal(await page.locator('[data-local-windows-nav]').count(),0);assert.equal(await page.getByRole('button',{name:'历史窗口',exact:true}).count(),0);
  assert.equal(new URL(page.url()).searchParams.get('view'),'daxiaojie');
  assert(await page.locator('#local-windows').evaluate(n=>!!n.closest('#daxiaojie')));
  assert.equal(await page.locator('.lw-main-tab .lw-tab-close').count(),0);assert(await page.locator('[data-agent-nav][data-view=bailong]').isHidden());
  async function windowControls(){if(!await page.locator('.dax-window-tabbar').isVisible())await page.getByRole('button',{name:'会话列表',exact:true}).click();}
  const checks=await page.evaluate(async()=>Promise.all([
   '/api/agents/daxiaojie/state','/api/agents/daxiaojie/messages','/api/agents/inbox/state',
   '/api/history/codex/sessions?limit=1','/api/history/claude/sessions?limit=1'
  ].map(async path=>{const r=await fetch(path,{signal:AbortSignal.timeout(45000)});await r.arrayBuffer();return {path,status:r.status};})));
  assert(checks.every(x=>x.status===200),JSON.stringify(checks));
  const output=path.join(base,'worker-state/local-windows/public');fs.mkdirSync(output,{recursive:true});
  for(const width of [1920,1440,390]){
   await page.setViewportSize({width,height:1000});
   await page.waitForFunction(()=>{const n=document.querySelector('#local-windows .lw-composer');return n&&n.getBoundingClientRect().bottom<=innerHeight;});
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));assert.equal(await page.locator('.lw-split,.lw-second').count(),0);assert.equal(await page.locator('#local-windows .lw-pane').count(),1);assert.equal(await page.locator('.dax-window-inspector').count(),0);
   await page.screenshot({path:path.join(output,'local-windows-'+width+'.png'),fullPage:true});
   await page.locator('#chat-focus-toggle').click();
   await page.waitForFunction(()=>document.documentElement.classList.contains('chat-focus'));
   await windowControls();assert(await page.locator('.lw-main-tab').isVisible());
   await page.locator('.lw-main-tab [role=tab]').click();
   assert(await page.locator('#daxiaojie .agent-layout .chat-conversation').isVisible());
   assert(await page.evaluate(()=>document.documentElement.classList.contains('chat-focus')));
   await windowControls();await page.locator('.lw-tab[data-tab-id="'+identity+'"] [role=tab]').click();
   assert(await page.locator('#local-windows .lw-pane').isVisible());
   await page.screenshot({path:path.join(output,'local-windows-fullscreen-'+width+'.png'),fullPage:true});assert(await page.getByRole('switch',{name:'结果推送',exact:true}).isVisible());assert(await page.getByRole('button',{name:'归档窗口',exact:true}).isVisible());assert.equal(await page.locator('.dax-window-inspector,.lw-pane-head').count(),0);
   await page.locator('#chat-focus-toggle').click();
   await page.waitForFunction(()=>!document.documentElement.classList.contains('chat-focus'));
  }
  await page.setViewportSize({width:1920,height:1000});const windowIds=()=>page.evaluate(async()=> (await (await fetch('/api/local-windows')).json()).windows.map(w=>w.id).sort());const before=await windowIds();let mutations=0;await page.route('**/api/local-windows**',route=>{if(route.request().method()!=='GET'){mutations++;return route.abort('blockedbyclient');}return route.continue();});
  for(let i=0;i<2;i++){await page.getByRole('button',{name:'新建本地窗口',exact:true}).click();const id=await page.locator('.lw-pane').getAttribute('data-window-id');assert(id.startsWith('draft-'));assert.equal(await page.locator('.lw-tab[data-tab-id="'+id+'"] .lw-tab-title').textContent(),'新窗口');await page.locator('.lw-pane textarea').fill('只在浏览器验收，不发送');await page.locator('.lw-tab[data-tab-id="'+id+'"] .lw-tab-close').click();}
  assert.equal(mutations,0,'opening and closing blank pages issued a server mutation');assert.deepEqual(await windowIds(),before,'blank pages created server sessions');
  const manager=await browser.newPage();assert.equal((await manager.goto('https://wbm.'+domain+'/',{waitUntil:'domcontentloaded',timeout:45000})).status(),200);
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({domainLogin:true,loginRetainsWindow:true,unauthenticatedApiBlocked:true,localWindowVisible:true,phoneAndHistory:checks,desktopMobileLayout:true,siblingTabs:true,pinnedMain:true,sharedFullscreen:true,singlePage:true,settingsOnDemand:true,lazyCreation:true,closeWithoutMutation:true,managerEntry:true,pageErrors:errors}));
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
