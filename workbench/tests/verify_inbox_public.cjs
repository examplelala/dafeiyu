/* Normal domain login. Optional explicit self-chat send checks use INBOX_SEND_TEST=1. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
(async()=>{
 const base=path.resolve(__dirname,'..');
 const domain=JSON.parse(fs.readFileSync(path.join(base,'public-access/config.json'),'utf8').replace(/^\uFEFF/,'')).hosts.slice().sort()[0];
 const origin='https://'+domain;
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
  page.on('requestfailed',r=>console.log(JSON.stringify({failedPath:new URL(r.url()).pathname,error:r.failure()?.errorText})));
  page.on('response',r=>{if(new URL(r.url()).pathname.endsWith('.js')&&r.status()>=400)console.log(JSON.stringify({script:new URL(r.url()).pathname,status:r.status()}));});
  page.setDefaultTimeout(45000);page.on('pageerror',e=>errors.push(e.stack||e.message));
  await page.addInitScript(()=>Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>{window.inboxCopied=text;}}}));
  assert.equal((await page.goto(origin+'/login',{waitUntil:'domcontentloaded'})).status(),200);
  assert.equal(await page.evaluate(async()=>{const r=await fetch('/api/agents/inbox/messages');return r.status;}),401);
  await page.locator('input[name=password]').fill(fs.readFileSync(path.join(base,'remote-access.key'),'utf8').trim());
  await Promise.all([page.waitForURL(origin+'/'),page.locator('form button').click()]);
  try{await page.waitForFunction(()=>window.WorkbenchNavigation&&window.Workbench);}
  catch(e){console.log(JSON.stringify(await page.evaluate(()=>({navigation:typeof window.WorkbenchNavigation,workbench:typeof window.Workbench,errors:[],scripts:[...document.scripts].map(s=>new URL(s.src).pathname)}))));console.log(JSON.stringify(errors));throw e;}
  const statuses=await page.evaluate(async()=>Promise.all([
   '/api/agents','/api/agents/inbox/state','/api/agents/bailong/state','/api/agents/daxiaojie/state',
   '/api/history/codex/sessions?limit=1','/api/history/claude/sessions?limit=1'
  ].map(async path=>{const r=await fetch(path,{signal:AbortSignal.timeout(45000)});await r.arrayBuffer();return {path,status:r.status};})));
  assert(statuses.every(row=>row.status===200));
  await page.locator('.nav[data-section=chat]').click();
  await page.locator('.section-link[data-view=inbox]').click();
  for(const width of [1440,390]){
   await page.setViewportSize({width,height:1000});
   await page.locator('#inbox .agent-msg').first().waitFor();
   assert(await page.locator('.section-link[data-view=inbox]').isVisible());
   assert(await page.locator('#inbox .agent-composer').isVisible());
   await page.waitForFunction(()=>document.querySelector('.section-link[data-view=inbox] .agent-nav-avatar img')?.naturalWidth>=240);
   const row=page.locator('#inbox .agent-msg').last(),id=await row.getAttribute('data-message-id');
   const text=await page.evaluate(async id=>{
    const r=await fetch('/api/agents/inbox/messages');if(!r.ok)throw Error('Inbox history failed');
    return (await r.json()).messages.find(row=>row.id===id).text;
   },id);
   await row.getByRole('button',{name:'复制文字',exact:true}).click();
   await page.waitForFunction(()=>window.inboxCopied!==undefined);
   assert.equal(await page.evaluate(()=>window.inboxCopied),text);
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  }
  let sendRoundTrip=false;
  const testText='文本箱网页输入验证\n    输入框已可用，文字原样发送到飞书。\n/new 也作为普通文字保留。\n';
  if(process.env.INBOX_SEND_TEST==='1'){
   const text=testText;
   await page.locator('#agent-input-inbox').fill(text);
   const [response]=await Promise.all([
    page.waitForResponse(r=>new URL(r.url()).pathname==='/api/agents/inbox/send'&&r.request().method()==='POST'),
    page.locator('#inbox [data-send]').click()
   ]);
   const result=await response.json();assert.equal(response.status(),200,JSON.stringify(result));
   assert.equal(result.message.text,text);
   await page.waitForFunction(async ({id,text})=>{
    const response=await fetch('/api/agents/inbox/messages');if(!response.ok)return false;
    return (await response.json()).messages.some(row=>row.id===id&&row.text===text);
   },{id:result.message.id,text},{timeout:30000});
   sendRoundTrip=true;
  }
  if(process.env.INBOX_VERIFY_SENT==='1'){
   assert(await page.evaluate(async text=>{
    const response=await fetch('/api/agents/inbox/messages');
    return response.ok&&(await response.json()).messages.some(row=>row.sender==='user'&&row.text===text);
   },testText));sendRoundTrip=true;
  }
  assert(await page.locator('a[href="https://wbm.'+domain+'/"]').count());
  const manager=await browser.newPage();
  assert.equal((await manager.goto('https://wbm.'+domain+'/',{waitUntil:'domcontentloaded',timeout:45000})).status(),200);
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({domainLogin:true,unauthenticatedInboxBlocked:true,statuses,
   desktopAndMobileInbox:true,originalCopy:true,textComposer:true,avatar:true,sendRoundTrip,managerEntry:true,pageErrors:errors}));
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
