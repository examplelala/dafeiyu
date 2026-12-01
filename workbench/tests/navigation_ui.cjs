/* Purpose-based navigation, with intercepted APIs and no real messages/tasks. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const origin='https://navigation.example.test',staticRoot=path.resolve(__dirname,'../static');
const output=path.resolve(__dirname,'../worker-state/navigation-ui');
const state={settings:{enabled:false,model:'demo',fallback_enabled:false,fallback_models:[],budget_usd:3},
 items:[],reminders:[],runs:[],work_tasks:[],work_runs:[],notifications:[],task_schedules:[],progress_events:[],sync_jobs:[],
 auto:{tasks:[],turns:[]},task_view:{definitions:[],executions:[],execution_count:0},model_policy:{options:[],cooldowns:[]},tunnel:{status:'disabled'}};
const agents=[{id:'bailong',name:'白龙'},{id:'daxiaojie',name:'大小姐'}];
const errors=[];
async function intercept(page){
 page.on('pageerror',error=>errors.push(error.message));
 await page.route('**/*',async route=>{
  const request=route.request(),url=new URL(request.url()),p=url.pathname;
  assert.equal(url.origin,origin);assert.equal(request.method(),'GET');
  const json=data=>route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
  if(p==='/api/inspection/sources')return json({sources:[],connections:[],connectors:[],parser_names:{}});
      if(p==='/api/manager/credits')return json({status:'ready',balance:1234,accounts:2,realms:{cn:{status:'ready',balance:1000,accounts:1,updated_at:Date.now()/1000},global:{status:'ready',balance:234,accounts:1,updated_at:Date.now()/1000}},refreshing:false});
      if(p==='/api/state')return json(state);
  if(p==='/api/location')return json({enabled:false,fix:{},computer:{enabled:false,fix:{}}});
  if(p==='/api/agents')return json({agents});
  if(p==='/api/links')return json({checks:[]});
  if(p==='/api/fish/state')return json({memory:{name:'小鱼'},events:[],preferences:{},pet:{ready:true}});
  if(p==='/api/fish/history')return json({messages:[]});
  if(p==='/api/timeline')return json({events:[],total:0});
  if(p==='/api/activity')return json({records:[],total:0});
  if(p.startsWith('/api/history/'))return json({module:p.split('/')[3],sessions:[],total:0,sources:[],actors:[],projects:[],indexing:false});
  if(/^\/api\/agents\/[^/]+\/state$/.test(p))return json({available:true,sessions:[],active:''});
  if(/^\/api\/agents\/[^/]+\/messages$/.test(p))return json({messages:[{id:'fixture',sender:'bot',type:'text',text:'聊天已接通。'}]});
  if(/^\/api\/agents\/[^/]+\/events$/.test(p))return route.fulfill({contentType:'text/event-stream',body:'retry: 60000\nevent: reset\nid: 0\ndata: {"messages":[]}\n\n'});
  if(p.startsWith('/api/'))throw Error('Unexpected API '+p);
  const file=path.join(staticRoot,p==='/'||p==='/fish'?'index.html':p.slice(1));
  if(!fs.existsSync(file))return route.fulfill({status:404,body:''});
  const types={'.html':'text/html','.js':'application/javascript','.css':'text/css','.png':'image/png','.svg':'image/svg+xml'};
  let body=fs.readFileSync(file);if(file.endsWith('.html'))body=body.toString().replaceAll('{{TOKEN}}','fixture');
  return route.fulfill({contentType:types[path.extname(file)]||'application/octet-stream',body});
 });
}
async function current(page,view,section){
 await page.waitForFunction(view=>document.body.dataset.view===view,view);
 assert(await page.locator('#'+view).isVisible());
 if(section)assert.equal(await page.locator('.sidebar-primary .nav[aria-current=page]').getAttribute('data-section'),section);
}
async function primary(page,section){
 if(await page.locator('#navigation').evaluate(n=>n.inert))await page.locator('#menu-toggle').click();
 await page.locator('.sidebar-primary [data-section='+section+']').click();
}
(async()=>{
 fs.mkdirSync(output,{recursive:true});
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1000}});await intercept(page);await page.goto(origin+'/fish');
  await page.locator('[data-agent-nav]').first().waitFor();
  assert.deepEqual(await page.locator('.sidebar-primary>.nav').allTextContents(),['总览','聊天','鱼缸','事项','任务','记录','文件']);
  assert.equal(await page.locator('#navigation [data-agent-nav]').count(),0);
  await current(page,'fish','chat');await page.locator('#fish-message').fill('小鱼草稿');
  await page.locator('.section-link[data-view=bailong]').click();await current(page,'bailong','chat');
  await page.locator('#agent-input-bailong').fill('白龙草稿');
  await page.locator('.section-link[data-view=daxiaojie]').click();await current(page,'daxiaojie','chat');
  await primary(page,'items');await current(page,'items','items');
  await page.locator('.section-link[data-view=timeline]').click();await current(page,'timeline','items');
  await primary(page,'tasks');await current(page,'work','tasks');
  await page.locator('.section-link[data-view=auto]').click();await current(page,'auto','tasks');
  await primary(page,'chat');await current(page,'daxiaojie','chat');
  await page.locator('.section-link[data-view=bailong]').click();assert.equal(await page.locator('#agent-input-bailong').inputValue(),'白龙草稿');
  await page.locator('.section-link[data-view=fish]').click();assert.equal(await page.locator('#fish-message').inputValue(),'小鱼草稿');
  await primary(page,'tasks');await current(page,'auto','tasks');
  await primary(page,'items');await current(page,'timeline','items');
  await primary(page,'records');await current(page,'codex','records');
  await page.locator('#history-source').selectOption('claude');await current(page,'claude','records');
  await page.locator('.section-link[data-view=activity]').click();await current(page,'activity','records');
  await page.locator('.section-link[data-view=runs]').click();await current(page,'runs','records');
  await page.reload();await current(page,'runs','records');
  await page.locator('[data-history-nav]').click();await current(page,'claude','records');
  await primary(page,'items');await current(page,'timeline','items');
  await page.locator('.section-link[data-view=inspection]').click();await current(page,'inspection','items');
  await page.goBack();await current(page,'timeline','items');
  await page.goForward();await current(page,'inspection','items');
  await page.reload();await current(page,'inspection','items');
  await primary(page,'overview');await current(page,'overview','overview');assert(await page.locator('#section-navigation').isHidden());
  await page.locator('#nav-tools summary').click();
  const manager=page.locator('.nav-external');assert(await manager.isVisible());assert.equal(await manager.getAttribute('target'),'_blank');
  await page.locator('.nav[data-view=settings]').click();await current(page,'settings');assert(await page.locator('#nav-tools').evaluate(n=>n.open));
  await page.goto(origin+'/?view=claude');await current(page,'claude','records');assert.equal(await page.locator('#history-source').inputValue(),'claude');
  await page.goto(origin+'/?view=bailong');await current(page,'bailong','chat');
  await page.locator('#bailong .agent-msg').first().waitFor();
  await page.screenshot({path:path.join(output,'desktop.png'),fullPage:true});
  const mobile=await browser.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true});await intercept(mobile);await mobile.goto(origin+'/fish');
  await mobile.locator('[data-agent-nav]').first().waitFor();
  await mobile.locator('.section-link[data-view=daxiaojie]').click();await current(mobile,'daxiaojie','chat');
  await primary(mobile,'tasks');await current(mobile,'work','tasks');assert(!(await mobile.locator('main').evaluate(n=>n.inert)));
  await mobile.locator('.section-link[data-view=auto]').click();await current(mobile,'auto','tasks');
  await primary(mobile,'records');await mobile.locator('#history-source').selectOption('claude');await current(mobile,'claude','records');
  assert(await mobile.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await mobile.locator('#menu-toggle').click();await mobile.locator('#nav-tools summary').click();
  for(let i=0;i<18;i++){await mobile.keyboard.press('Tab');assert(await mobile.evaluate(()=>document.querySelector('#navigation').contains(document.activeElement)));}
  await mobile.keyboard.press('Escape');assert(!(await mobile.locator('main').evaluate(n=>n.inert)));
  await primary(mobile,'chat');await current(mobile,'daxiaojie','chat');
  const composer=await mobile.locator('#daxiaojie .chat-composer').boundingBox();assert(composer.y+composer.height<=844);
  await mobile.screenshot({path:path.join(output,'mobile.png'),fullPage:true});
  await mobile.setViewportSize({width:320,height:640});assert(await mobile.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(errors,[]);console.log(JSON.stringify({sevenPrimaryEntries:true,localPageSwitches:true,rememberedSections:true,draftsPreserved:true,historySource:true,deepLinks:true,backForward:true,mobileNavigation:true,toolsAndSettings:true,pageErrors:errors,realRequests:0}));
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
