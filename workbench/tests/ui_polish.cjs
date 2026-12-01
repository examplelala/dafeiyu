/* Optional browser regression: PLAYWRIGHT_MODULE and CHROME_PATH may point to an existing runtime.
   All HTTP requests are intercepted; no real task, chat or notification is submitted. */
const {chromium}=require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const fs=require('fs'),path=require('path'),assert=require('assert');
const staticRoot=path.resolve(__dirname,'../static');
const output=path.resolve(__dirname,'../worker-state/ui-polish');
const origin='http://127.0.0.1:9876';
fs.mkdirSync(output,{recursive:true});
const state={settings:{enabled:false,model:'demo',fallback_enabled:false,fallback_models:[],budget_usd:3},
  items:[],reminders:[],runs:[],work_tasks:[],work_runs:[],notifications:[],task_schedules:[],
  progress_events:[],sync_jobs:[],auto:{tasks:[],turns:[]},task_view:{definitions:[],executions:[],execution_count:0},
  model_policy:{options:[{id:'demo',label:'演示模型'}],cooldowns:[]},tunnel:{status:'disabled'},database:'演示数据'};
const record={id:'auto:demo',kind:'auto',task_id:'task-demo',title:'梳理本周进展',backend:'Claude Code',status:'completed',
  outcome_label:'本轮已结束',started_at:'2026-10-31T10:00:00+08:00',finished_at:'2026-10-31T10:00:12+08:00',
  duration_seconds:12,round:1,goal:'整理进展并保留实际结果',trigger:'用户创建',cost_usd:null,model:'演示模型',
  steps:[{id:'one',title:'核对已有记录',status:'completed',data:{output:'演示检查结果'},started_at:null,duration_seconds:null}],
  result:'进展已整理，等待核对。',artifacts:[],messages:[],notifications:[],model_attempts:[],warnings:[],
  coverage:'recorded',outcome_note:'本轮结束不等于目标已验收。',runtime:null};
let chatCalls=0,detailDelay=0,failDetail=false;
let historyRows=[{role:'user',content:'这周想把项目再打磨一下。'},{role:'assistant',content:'可以，我们先从最常用的流程开始。\n\n- 梳理进展\n- 安排下一步'}];
const events=[{id:'event-demo',title:'项目有了新进展',text:'本轮整理结果已保存，可以查看实际执行过程。',
  created_at:'2026-10-31T10:00:12+08:00',url:'http://127.0.0.1:8765/?view=activity&execution=auto:demo'}];
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function intercept(page){
  page.setDefaultTimeout(10000);
  await page.addInitScript(()=>{window.uiMarker='preserved';Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async value=>{window.copiedText=value;}}});});
  await page.route(origin+'/**',async route=>{
    const request=route.request(),url=new URL(request.url()),p=decodeURIComponent(url.pathname);
    const json=(data,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(data)});
    if(p==='/api/inspection/sources')return json({sources:[],connections:[],connectors:[],parser_names:{}});
      if(p==='/api/manager/credits')return json({status:'ready',balance:1234,accounts:2,realms:{cn:{status:'ready',balance:1000,accounts:1,updated_at:Date.now()/1000},global:{status:'ready',balance:234,accounts:1,updated_at:Date.now()/1000}},refreshing:false});
      if(p==='/api/state')return json(state);
    if(p==='/api/location')return json({enabled:false,fix:{},computer:{enabled:false,fix:{}}});
      if(p==='/api/agents')return json({agents:[]});
    if(p==='/api/links')return json({checks:[]});
    if(p==='/api/fish/state')return json({memory:{name:'小鱼',user_name:'你',notes:''},pet:{ready:true},preferences:{},events});
    if(p==='/api/fish/history')return json({messages:historyRows});
    if(p==='/api/fish/chat'){
      chatCalls++;const text=request.postDataJSON().text;await sleep(250);
      historyRows=[...historyRows,{role:'user',content:text},{role:'assistant',content:'收到，我们按这个方向继续。'}];
      return json({ok:true,text:'收到，我们按这个方向继续。'});
    }
    if(p==='/api/activity')return json({records:[record],total:1,limit:200});
    if(p.startsWith('/api/activity/')){
      await sleep(detailDelay);
      if(failDetail){failDetail=false;return json({error:'暂时无法读取，请重试。'},503);}
      const key=p.slice('/api/activity/'.length);return json({...record,id:key,kind:key.startsWith('work:')?'work':'auto'});
    }
    if(p.startsWith('/api/'))throw Error('Unexpected API: '+p);
    const file=path.join(staticRoot,p==='/'||p==='/fish'?'index.html':p.slice(1));
    if(!fs.existsSync(file))return route.fulfill({status:404,body:''});
    const types={'.html':'text/html','.js':'application/javascript','.css':'text/css','.svg':'image/svg+xml','.png':'image/png'};
    let body=fs.readFileSync(file);if(path.extname(file)==='.html')body=body.toString().replaceAll('{{TOKEN}}','fixture-token');
    return route.fulfill({status:200,contentType:types[path.extname(file)]||'application/octet-stream',body,
      headers:{'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'"}});
  });
}
async function ready(page){await page.waitForFunction(()=>document.querySelector('#connection').textContent==='已连接');}
async function detailReady(page){await page.locator('#detail-dialog[open] .execution-timeline').waitFor();}

(async()=>{
  const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
  const errors=[];
  try{
    const page=await browser.newPage({viewport:{width:1440,height:1000}});
    page.on('pageerror',e=>errors.push(e.message));await intercept(page);
    await page.goto(origin);await ready(page);
    await page.evaluate(()=>window.spaProof='not-reloaded');
    await page.locator('.nav[data-section=chat]').click();
    await page.waitForURL('**/fish');
    assert.equal(await page.evaluate(()=>window.spaProof),'not-reloaded');
    assert.equal(await page.title(),'小鱼 · 大肥鱼');
    assert.equal(await page.locator('.nav[aria-current=page]').innerText(),'聊天');
    await page.waitForFunction(()=>document.querySelector('#fish-presence').textContent.includes('在线'));
    const draft='先梳理一下本周安排\n这是一段还没有发送的草稿';
    await page.locator('#fish-message').fill(draft);
    await page.locator('.nav[data-view=work]').click();await page.locator('.nav[data-section=chat]').click();
    assert.equal(await page.locator('#fish-message').inputValue(),draft);
    await page.reload();await ready(page);
    assert.equal(await page.locator('#fish-message').inputValue(),draft);
    await page.locator('#fish-message').fill('测'.repeat(1700));
    assert(await page.locator('#fish-character-count').isVisible());
    assert(await page.locator('#fish-message').evaluate(n=>n.clientHeight<=180));
    await page.locator('#fish-message').fill('');await page.locator('#fish-message').press('Enter');
    assert.equal(chatCalls,0);assert(await page.locator('#fish-send').isDisabled());
    await page.locator('#fish-message').fill('正在输入中文');
    await page.locator('#fish-message').dispatchEvent('keydown',{key:'Enter',isComposing:true,keyCode:229});
    assert.equal(chatCalls,0);
    await page.locator('#fish-message').fill('开始梳理');await page.locator('#fish-message').press('Enter');
    await page.locator('#fish-send[aria-busy=true]').waitFor();
    await page.locator('#fish-message').fill('下一条还没发');
    await page.waitForFunction(()=>document.querySelector('#fish-send').getAttribute('aria-busy')==='false');
    assert.equal(chatCalls,1);assert.equal(await page.locator('#fish-message').inputValue(),'下一条还没发');
    await page.screenshot({path:path.join(output,'chat-desktop.png'),fullPage:true,animations:'disabled'});

    await page.evaluate(()=>window.Workbench.openLink(new URL('/?view=activity&execution=auto:demo',location.href)));await detailReady(page);
    assert(new URL(page.url()).searchParams.get('execution')==='auto:demo');
    await page.locator('[data-record-copy]').click();
    const copied=await page.evaluate(()=>window.copiedText);
    assert.equal(new URL(copied).searchParams.get('execution'),'auto:demo');
    await page.goBack();await page.waitForURL('**/fish');
    assert(!(await page.locator('#detail-dialog').evaluate(n=>n.open)));
    assert.equal(await page.locator('#fish-message').inputValue(),'下一条还没发');
    await page.goForward();await detailReady(page);
    await page.reload();await detailReady(page);
    await page.locator('#close-dialog').click();
    detailDelay=600;
    await page.locator('#activity-body [data-record]').first().click();
    await page.locator('.detail-loading').waitFor();await page.keyboard.press('Escape');
    await sleep(850);assert(!(await page.locator('#detail-dialog').evaluate(n=>n.open)));
    detailDelay=0;failDetail=true;
    await page.locator('#activity-body [data-record]').first().click();
    await page.locator('.detail-error').waitFor();await page.getByRole('button',{name:'重新加载',exact:true}).click();await detailReady(page);
    await page.goto(origin+'/?fish=execution&id=demo');await detailReady(page);
    assert((await page.locator('#activity').isVisible()));

    const originalRecord={...record};
    Object.assign(record,{id:'work:closed',kind:'work',title:'闭店查询样本',backend:'麦当劳优惠检查',
      outcome_label:'门店未营业',outcome_status:'paused',requested_for:'2026-10-31T06:49:00+08:00',start_delay_seconds:11460,
      result:{summary:'附近找到 1 家门店，当前均未营业，本次未查询菜单或核价。'}});
    await page.keyboard.press('Escape');await page.evaluate(()=>window.ExecutionRecords.open('work:closed'));await detailReady(page);
    assert((await page.locator('#detail-content').innerText()).includes('门店未营业'));
    assert((await page.locator('#detail-content').innerText()).includes('3 小时 11 分'));
    assert((await page.locator('#detail-content').innerText()).includes('计划时间'));
    await page.keyboard.press('Escape');Object.assign(record,originalRecord);

    const mobile=await browser.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true});
    mobile.on('pageerror',e=>errors.push(e.message));await intercept(mobile);
    await mobile.goto(origin+'/fish');await ready(mobile);
    await mobile.locator('#menu-toggle').click();
    assert(await mobile.locator('main').evaluate(n=>n.inert));
    for(let i=0;i<12;i++){await mobile.keyboard.press('Tab');assert(await mobile.evaluate(()=>document.querySelector('#navigation').contains(document.activeElement)));}
    await mobile.keyboard.press('Escape');
    assert.equal(await mobile.locator('#menu-toggle').getAttribute('aria-expanded'),'false');
    assert(!(await mobile.locator('main').evaluate(n=>n.inert)));
    await mobile.locator('#menu-toggle').click();await mobile.locator('.nav[data-section=chat]').click();
    assert.equal(await mobile.locator('#menu-toggle').getAttribute('aria-expanded'),'false');
    assert(await mobile.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert(!(await mobile.locator('#fish-aside').isVisible()));
    const before=chatCalls;await mobile.locator('#fish-message').fill('手机上回车');await mobile.locator('#fish-message').press('Enter');
    assert.equal(chatCalls,before);assert((await mobile.locator('#fish-message').inputValue()).includes('\n'));
    const composer=await mobile.locator('#fish-send').boundingBox();assert(composer.y+composer.height<=844);
    await mobile.waitForFunction(()=>document.querySelector('#navigation').getBoundingClientRect().right<=1);
    assert((await mobile.locator('#fish-send-hint').innerText()).includes('回车换行'));
    await mobile.screenshot({path:path.join(output,'chat-mobile.png'),fullPage:true,animations:'disabled'});
    await mobile.locator('#fish-aside-toggle').click();assert(await mobile.locator('#fish-aside').isVisible());

    historyRows=Array.from({length:30},(_,i)=>({role:i%2?'assistant':'user',content:'演示消息 '+i+'：一起把一件事情慢慢做好。'.repeat(6)}));
    await page.goto(origin+'/fish');await ready(page);
    await page.waitForFunction(()=>document.querySelectorAll('#fish-messages .message').length===30);
    await page.locator('#fish-messages').evaluate(n=>{n.scrollTop=0;n.dispatchEvent(new Event('scroll'));});
    await page.locator('#fish-latest').waitFor();await page.locator('#fish-latest').click();
    await page.waitForFunction(()=>document.querySelector('#fish-latest').hidden);
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({executionOutcomeAndDelay:true,navToChat:true,consistentNames:true,spaNavigation:true,draftPersistence:true,
      composerAndIME:true,replyDraftPreserved:true,eventDeepLink:true,historyAndReload:true,copyLink:true,
      dismissWhileLoading:true,retryAfterError:true,mobileNavigationAndFocus:true,mobileEnter:true,
      mobileLayout:true,latestMessage:true,pageErrors:errors,realRequests:0}));
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
