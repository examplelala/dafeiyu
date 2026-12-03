/* All HTTP requests are intercepted: no real agent or Feishu message is sent. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const root=path.resolve(__dirname,'../static'),output=path.resolve(__dirname,'../worker-state/local-windows/ui');
const origin='https://work.example.test';
const capabilityCatalog=JSON.parse(fs.readFileSync(path.resolve(__dirname,'../agent-capabilities.json'),'utf8'));
const ids=['1','2','3'].map(x=>x.repeat(32));
const replyText='已完成本轮检查。'+('执行记录与最终回复沿用同一阅读区域，宽屏和手机端都保留适当留白。').repeat(8)+'\n\n**检查结果**\n\n- 窗口使用独立会话。\n- 回复沿用大小姐的展示。\n\n> 保留原始信息。\n\n```js\nconst ready = true;\n```\n\n| 项目 | 结果 |\n| --- | --- |\n| 界面 | 一致 |\n\n可复制这段回复。';
const state={settings:{enabled:false,model:'demo',fallback_enabled:false,fallback_models:[],budget_usd:3},items:[],reminders:[],runs:[],work_tasks:[],work_runs:[],notifications:[],task_schedules:[],progress_events:[],sync_jobs:[],auto:{tasks:[],turns:[]},task_view:{definitions:[],executions:[],execution_count:0},model_policy:{options:[],cooldowns:[]},tunnel:{status:'disabled'}};
function fixtures(){
 const windows=ids.map((id,i)=>({id,number:i+1,title:['排查登录问题','整理面试材料','比较两份方案'][i],status:'ready',push_mode:i===1?'auto':'off',latest_turn:{id:'turn'+i,status:['completed','waiting','running'][i]}}));
 const snapshots=Object.fromEntries(windows.map((w,i)=>[w.id,{window:w,connected:true,cursor:i+1,pushes:[],turns:[{id:'turn'+i,status:w.latest_turn.status}],messages:[{id:'user'+i,sender:'user',type:'text',text:'这个任务只属于窗口 '+(i+1)},{id:'result'+i,sender:'bot',type:'card',text:'本窗口的回复。<img src=x onerror=window.injected=1>',card:{title:'本轮结果',color:'green'}}],permission:i===1?{request_id:'req-current',tool:'Bash',input:'pwd',is_question:false}:null}]));
 snapshots[ids[0]].messages.splice(1,0,{id:'progress:turn0',turn_id:'turn0',sender:'bot',type:'progress',progress:{state:'completed',duration:'12s',items:[{kind:'tool_use',tool:'Read',text:'workbench/README.md'},{kind:'tool_result',tool:'Read',text:Array.from({length:18},(_,i)=>`${i+1}: 已检查窗口会话与执行记录的展示规则。`).join('\n')}]}});
 snapshots[ids[0]].pushes=[{turn_id:'older-turn',status:'sent',receipt:'old-receipt'}];
 snapshots[ids[0]].messages.push({id:'plain-reply',sender:'bot',type:'text',text:replyText},{id:'image-reply',sender:'bot',type:'image',url:'/brand.png',text:'示例图片'});
 return {windows,snapshots};
}
(async()=>{
 fs.mkdirSync(output,{recursive:true});const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});
 try{const reports=[];for(const width of (process.env.LOCAL_WINDOWS_WIDTHS||'1920,1440,1150,390,320').split(',').map(Number)){
  const page=await browser.newPage({viewport:{width,height:900},...(width<600?{isMobile:true,hasTouch:true}:{})});page.setDefaultTimeout(15000);const errors=[];page.on('pageerror',e=>errors.push(e.message));const {windows,snapshots}=fixtures(),calls=[];let createAttempts=0,releaseCreate=null,holdCreate=false,failCreate=false,bridgeConnected=true;
  let capabilityReads=0,failCapability=true,holdStop=false,releaseStop=null;
  const intercept=async route=>{
   const req=route.request(),url=new URL(req.url()),p=url.pathname,method=req.method();const json=(value,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(value)});
   if(p==='/api/agents/daxiaojie/capabilities'){assert.equal(method,'GET');capabilityReads++;if(failCapability){failCapability=false;return json({error:'fixture failure'},503);}return json(capabilityCatalog);}
   if(p==='/api/agents')return json({features:{local_windows:!req.frame().url().includes('baseline=1')},agents:[{id:'daxiaojie',name:'大小姐',avatar_url:'/brand.png'},{id:'inbox',name:'文本箱',text_only:true}]});
   if(p==='/api/state')return json(state);if(p==='/api/links')return json({checks:[]});if(p==='/api/manager/credits')return json({status:'disabled',realms:{}});
   if(p==='/api/fish/state')return json({memory:{name:'小鱼'},pet:{ready:true},preferences:{},events:[]});if(p==='/api/fish/history')return json({messages:[]});
   if(p==='/api/local-windows/events')return route.fulfill({contentType:'text/event-stream',body:'retry: 60000\nevent: connection\ndata: {"connected":true}\n\n'});
   if(p==='/api/local-windows'&&method==='GET')return json({enabled:true,connected:bridgeConnected,windows:windows.filter(w=>url.searchParams.get('archived')==='1'?w.archived:!w.archived)});
   if(p==='/api/local-windows'&&method==='POST'){createAttempts++;if(failCreate)return json({error:'创建结果待核对'},503);if(holdCreate)await new Promise(resolve=>releaseCreate=resolve);
    assert.equal(req.headers()['x-reminder-token'],'fixture-token');const body=req.postDataJSON(),id=String(windows.length+1).repeat(32),w={id,number:windows.length+1,title:body.title||'本地窗口 04',status:'ready',push_mode:'off'};windows.push(w);snapshots[id]={window:w,turns:[],messages:[],pushes:[],permission:null,connected:true,cursor:0};calls.push({action:'create',id});return json(snapshots[id],201);
   }
   const match=p.match(/^\/api\/local-windows\/([a-f0-9]{32})(.*)$/);
   if(match){const [,id,suffix]=match,w=windows.find(w=>w.id===id),s=snapshots[id];if(method!=='GET')assert.equal(req.headers()['x-reminder-token'],'fixture-token');if(method==='DELETE')throw Error('The UI must never delete a session');
    if(method==='PATCH'){const update=req.postDataJSON();assert(['off','auto'].includes(update.push_mode));calls.push({action:'update',id,body:update});Object.assign(w,update);return json(s);}
    if(suffix==='/messages'||suffix==='')return json(s);
    if(suffix==='/send'){const body=req.postDataJSON();calls.push({action:'send',id,text:body.text,images:body.images});s.messages.push({id:body.client_id,sender:'user',type:'text',text:body.text});s.turns.push({id:body.client_id,status:'running'});w.latest_turn=s.turns.at(-1);return json(s,202);}
    if(suffix.startsWith('/permissions/')){calls.push({action:'permission',id,callback:req.postDataJSON()});s.permission=null;s.permission_submitted=null;s.turns.at(-1).status='running';w.latest_turn=s.turns.at(-1);return json({submitted:true},202);}
    if(suffix==='/stop'){calls.push({action:'stop',id});if(holdStop)await new Promise(resolve=>releaseStop=resolve);s.turns.at(-1).status='stopping';w.latest_turn=s.turns.at(-1);return json({stopping:true});}
    if(suffix==='/push'){calls.push({action:'push',id});return json({status:'pending'});}
    if(suffix==='/archive'){calls.push({action:'archive',id});w.archived=1;return json({archived:true});}
    if(suffix==='/restore'){calls.push({action:'restore',id});w.archived=0;return json(s);}
    throw Error('Unexpected local API '+p);
   }
   if(p.startsWith('/api/agents/')){if(p.endsWith('/send'))throw Error('Local UI must not send to Feishu');if(p.endsWith('/state'))return json({available:true,sessions:[{id:'phone-current',name:'当前手机会话',active:true,agent_session_id:'phone-current'},{id:'phone-older',name:'上一次手机会话',active:false,agent_session_id:'phone-older'}],active:'phone-current'});if(p.endsWith('/messages'))return json({messages:[{id:'user0',sender:'user',type:'text',text:'这个任务只属于窗口 1'},{id:'result0',sender:'bot',type:'card',card:{title:'本轮结果',color:'green',markdown:'本窗口的回复。<img src=x onerror=window.injected=1>'}},{id:'plain-reply',sender:'bot',type:'card',card:{markdown:replyText}},{id:'image-reply',sender:'bot',type:'text',text:'',previews:['/brand.png']}]});if(p.endsWith('/events'))return route.fulfill({contentType:'text/event-stream',body:'retry: 60000\n: keepalive\n\n'});return json({});}
   if(p.startsWith('/api/'))throw Error('Unexpected API '+p);
   const file=path.join(root,p==='/'?'index.html':p.slice(1));if(!fs.existsSync(file))return route.fulfill({status:404,body:''});const types={'.html':'text/html','.js':'application/javascript','.css':'text/css','.svg':'image/svg+xml','.png':'image/png'};let body=fs.readFileSync(file);if(file.endsWith('.html'))body=body.toString().replaceAll('{{TOKEN}}','fixture-token');return route.fulfill({contentType:types[path.extname(file)]||'application/octet-stream',body,headers:{'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; frame-ancestors 'none'"}});
  };await page.route('**/*',intercept);await page.addInitScript(()=>{const NativeEventSource=window.EventSource;window.__localWindowStreams=[];window.EventSource=class extends NativeEventSource{constructor(url,...args){super(url,...args);if(String(url).includes('/api/local-windows/events'))window.__localWindowStreams.push(this);}};if(!sessionStorage.getItem('dafeiyu.local-windows.views'))sessionStorage.setItem('dafeiyu.local-windows.views',JSON.stringify({tabs:[],active:'main',split:true,second:'33333333333333333333333333333333'}));});
  await page.goto(origin+'/?view=daxiaojie');await page.locator('#daxiaojie.has-window-tabs').waitFor();
  const bar=page.locator('.dax-window-tabbar'),main=bar.locator('.lw-main-tab [role=tab]'),phone=page.locator('#daxiaojie .agent-layout');
  const pane=id=>page.locator('.lw-pane[data-window-id="'+id+'"]');
  async function panel(){if(!await bar.isVisible()){await page.getByRole('button',{name:'会话列表',exact:true}).click();await bar.waitFor();}}
  async function pick(id){await panel();await bar.locator('[role=tab][data-tab-id="'+id+'"]').click();}
  const push=page.getByRole('switch',{name:'结果推送',exact:true}),archive=page.getByRole('button',{name:'归档窗口',exact:true}),localStop=page.locator('.dax-window-stop');
  async function openWindow(id){await pick(id);await pane(id).waitFor();}
  assert.equal(await page.locator('[data-local-windows-nav]').count(),0,'local entry must live inside Daxiaojie');
  assert.equal(await page.getByRole('button',{name:'历史窗口',exact:true}).count(),0);
  assert.equal(await bar.locator('.lw-local-tabs [role=tab]').count(),3,'all saved windows must be listed before any window is opened');
  assert.equal(await bar.locator('[data-tab-id="'+ids[0]+'"] .lw-tab-title').textContent(),'排查登录问题');
  // A title arriving through the existing SSE path updates unopened windows too.
  const mutationCount=calls.length;
  for(const title of ['登录状态与会话恢复','排查登录问题']){
   windows[0].title=title;
   await page.evaluate(id=>window.__localWindowStreams.at(-1).dispatchEvent(new MessageEvent('changed',{data:JSON.stringify({window_id:id})})),ids[0]);
   await page.waitForFunction(({id,title})=>document.querySelector('.lw-tab[data-tab-id="'+id+'"] .lw-tab-title')?.textContent===title,{id:ids[0],title});
  }
  assert.equal(calls.length,mutationCount,'receiving a title must not submit chat messages or other mutations');
  assert.equal(await main.getAttribute('aria-selected'),'true');assert(await phone.locator('.chat-conversation').isVisible());assert.equal(await bar.locator('.lw-main-tab .lw-tab-close').count(),0,'main tab must never have a close button');
  assert.equal(await page.locator('#menu-toggle [data-icon]').getAttribute('data-icon'),'home');
  assert.equal(await page.getByRole('button',{name:'会话',exact:true}).count(),0,'old session menu must not compete with the shared list');
  assert.equal(await page.locator('.lw-replaced-control:visible').count(),0);
  const capabilityButton=page.getByRole('button',{name:'大小姐的能力',exact:true}),capabilityDialog=page.locator('#dax-capabilities-dialog');
  const capabilityPosition=await capabilityButton.boundingBox();assert(capabilityPosition&&capabilityPosition.x>width/2,'capability button belongs to the right-side controls');
  async function controlColumn(controls){
   await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
   const boxes=await Promise.all(controls.map(control=>control.boundingBox()));assert(boxes.every(Boolean));
   for(let i=0;i<boxes.length;i++){assert(Math.abs(boxes[i].x-boxes[0].x)<1&&Math.abs(boxes[i].width-boxes[0].width)<1,'fullscreen controls must share one column');if(i)assert(Math.abs(boxes[i].y-boxes[i-1].y-boxes[i-1].height-8)<1,'fullscreen controls overlap or have inconsistent gaps');}
  }
  if(width>=1280){
   await page.evaluate(()=>WorkbenchChatFocus.set(true));
   const focus=page.locator('#chat-focus-toggle'),open=page.locator('#chat-focus-slot [data-open]'),stop=page.locator('#chat-focus-slot [data-stop]');
   await controlColumn([focus,open,capabilityButton]);
   await stop.evaluate(node=>{node.hidden=false;});await controlColumn([focus,stop,open,capabilityButton]);await stop.evaluate(node=>{node.hidden=true;});
   await page.evaluate(()=>WorkbenchChatFocus.set(false));
  }
  assert.equal(capabilityReads,0,'catalog must load only when opened');
  await capabilityButton.click();await capabilityDialog.getByRole('button',{name:'重试',exact:true}).click();
  await capabilityDialog.locator('[data-group=feishu]').waitFor();assert.equal(capabilityReads,2);
  assert.equal(await capabilityDialog.locator('.dax-capability-tile').count(),capabilityCatalog.groups.length);
  assert.equal(await capabilityDialog.locator('.dax-capability-tile .dax-capability-icon').count(),capabilityCatalog.groups.length);
  await page.waitForFunction(()=>{const images=[...document.querySelectorAll('#dax-capabilities-dialog .dax-capability-brand')];return images.length===5&&images.every(image=>image.complete&&image.naturalWidth>0);});
  assert.equal(await capabilityDialog.locator('.dax-capability-tile svg').count(),capabilityCatalog.groups.length-5);
  const grid=await capabilityDialog.locator('.dax-capabilities-grid').evaluate(n=>{const box=n.parentElement.getBoundingClientRect(),tiles=[...n.children].map(x=>x.getBoundingClientRect());return {columns:new Set(tiles.map(r=>Math.round(r.x))).size,allVisible:tiles.every(r=>r.top>=box.top&&r.bottom<=box.bottom),overflow:n.scrollWidth>n.clientWidth};});
  assert.equal(grid.columns,width<=600?2:3);assert(grid.allVisible,'all services should fit in the overview');assert(!grid.overflow);
  assert.equal(await capabilityDialog.locator('[data-group-detail]').count(),0);
  await page.screenshot({path:path.join(output,'capabilities-'+width+'.png'),animations:'disabled'});
  await capabilityDialog.locator('[data-group=feishu]').click();
  await capabilityDialog.getByText('搜索与读取文档',{exact:true}).waitFor();
  assert.equal(await capabilityDialog.locator('.dax-capabilities-grid').count(),0,'service details must not stretch the overview grid');
  assert.equal(await capabilityDialog.getByText('规则未注入',{exact:true}).count(),2);
  assert.equal(await capabilityDialog.locator('.dax-capability-notes').getAttribute('open'),null);
  assert.equal(await capabilityDialog.locator('input,select,textarea').count(),0,'directory must be read-only');
  const dialogBox=await capabilityDialog.boundingBox();assert(dialogBox.x>=0&&dialogBox.x+dialogBox.width<=width&&dialogBox.y>=0&&dialogBox.y+dialogBox.height<=900);
  await page.screenshot({path:path.join(output,'capabilities-detail-'+width+'.png'),animations:'disabled'});
  await capabilityDialog.getByRole('button',{name:'← 全部能力',exact:true}).click();
  assert(await capabilityDialog.locator('[data-group=feishu]').evaluate(n=>n===document.activeElement));
  await page.keyboard.press('Enter');await capabilityDialog.locator('[data-group-detail=feishu]').waitFor();
  await page.keyboard.press('Escape');assert.equal(await capabilityDialog.getAttribute('open'),null);assert(await capabilityButton.evaluate(n=>n===document.activeElement));
  await page.evaluate(()=>window.Workbench.show('inbox'));assert(await capabilityButton.isHidden());
  await page.evaluate(()=>window.Workbench.show('overview'));assert(await capabilityButton.isHidden());
  await page.evaluate(()=>window.Workbench.show('daxiaojie'));assert(await capabilityButton.isVisible());
  assert.equal(calls.length,0,'reading capabilities must not issue window mutations');
  await panel();const phoneHistory=page.locator('.lw-phone-history');await phoneHistory.locator('summary').click();
  await phoneHistory.getByText('上一次手机会话',{exact:true}).waitFor();assert(await phoneHistory.getByRole('button',{name:'新建手机同步会话',exact:true}).isVisible());await phoneHistory.locator('summary').click();
  const archiveEntry=page.getByRole('button',{name:'已归档窗口',exact:true});
  const footer=await archiveEntry.evaluate(n=>({width:n.offsetWidth,height:n.offsetHeight,font:parseFloat(getComputedStyle(n).fontSize)}));
  assert(footer.width>=160&&footer.height>=40&&footer.font>=12,'archive entry collapsed to legacy narrow-strip styling: '+JSON.stringify(footer));
  if(width<600){const rail=await page.locator('.lw-drawer').boundingBox();assert(rail.width>=width-32&&rail.y<30&&rail.y+rail.height<=900,'mobile list must use the available screen height');}
  await phone.locator('textarea').fill('主通道的独立草稿');
  await openWindow(ids[0]);await pane(ids[0]).locator('.agent-card').first().waitFor();assert.equal(await page.locator('.lw-split,.lw-second').count(),0);assert.equal(await page.locator('.lw-pane').count(),1,'legacy split preference must not restore a second page');assert.equal(await page.locator('.dax-window-inspector,.lw-pane-head').count(),0,'the settings card must be removed');
  if(width>=1280){await page.evaluate(()=>WorkbenchChatFocus.set(true));await controlColumn([page.locator('#chat-focus-toggle'),push,archive,capabilityButton]);await page.evaluate(()=>WorkbenchChatFocus.set(false));}
  async function headerIcons(){
   if(width>=600)return;
   const launcher=page.getByRole('button',{name:'会话列表',exact:true});assert.equal(await launcher.textContent(),'');assert.equal(await launcher.locator('svg').count(),1);
   const boxes=await Promise.all([launcher,push,archive,page.locator('#chat-focus-toggle')].map(n=>n.boundingBox()));
   for(let i=1;i<boxes.length;i++){assert(Math.abs(boxes[i].y-boxes[0].y)<1.5&&Math.abs(boxes[i].width-boxes[0].width)<1.5&&Math.abs(boxes[i].height-boxes[0].height)<1.5,'header icons must share size and alignment');const gap=boxes[i].x-boxes[i-1].x-boxes[i-1].width;assert(gap>=0&&gap<=8,'conversation icon must sit beside the right-side controls: '+gap);}
   assert(width-boxes.at(-1).x-boxes.at(-1).width<=24,'icon group must align to the right');
   await launcher.click();await page.getByRole('button',{name:'关闭会话列表',exact:true}).click();assert.equal(await launcher.getAttribute('aria-expanded'),'false');
  }
  await headerIcons();
  // Button visibility follows the reading position even when the snapshot is unchanged.
  const log=pane(ids[0]).locator('.lw-messages'),latest=pane(ids[0]).getByRole('button',{name:'回到最新 ↓',exact:true});
  async function waitForLatest(show){await page.waitForFunction(({id,show})=>{const pane=document.querySelector('.lw-pane[data-window-id="'+id+'"]'),log=pane?.querySelector('.lw-messages');return log&&log.clientHeight>0&&(log.scrollHeight-log.scrollTop-log.clientHeight>=90)===show&&pane.querySelector('.lw-latest').hidden===!show;},{id:ids[0],show});}
  for(const fullscreen of [false,true]){
   if(fullscreen){await page.locator('#chat-focus-toggle').click();await page.waitForFunction(()=>document.documentElement.classList.contains('chat-focus'));}
   await headerIcons();
   await capabilityButton.click();await capabilityDialog.locator('[data-group=feishu]').waitFor();
   assert.equal(await capabilityDialog.locator('[data-group-detail]').count(),0,'reopening must start at the overview');
   await capabilityDialog.locator('[data-group=feishu]').click();await capabilityDialog.locator('[data-group-detail=feishu]').waitFor();
   await capabilityDialog.getByRole('button',{name:'← 全部能力',exact:true}).click();
   assert.equal(capabilityReads,2,'main and local windows share one directory');
   const controls=await page.evaluate(()=>[...document.querySelectorAll('#section-navigation button')].filter(n=>n.getClientRects().length).map(n=>{const r=n.getBoundingClientRect();return {x:r.x,right:r.right,y:r.y,label:n.getAttribute('aria-label')};}));
   assert(controls.every(r=>r.x>=0&&r.right<=width),'header overflow: '+JSON.stringify(controls));
   await page.keyboard.press('Escape');assert.equal(await page.evaluate(()=>document.documentElement.classList.contains('chat-focus')),fullscreen,'closing directory must preserve fullscreen');
   assert.equal(await page.locator('.lw-replaced-control:visible').count(),0);assert(await phoneHistory.isHidden());
   if(width<=900||fullscreen&&width<1280)assert.equal(await page.getByRole('button',{name:'会话列表',exact:true}).count(),1);
   await log.evaluate(n=>n.scrollTop=n.scrollHeight);await waitForLatest(false);
   await log.evaluate(n=>n.scrollTop=0);await waitForLatest(true);
   await latest.click();await waitForLatest(false);
   await log.evaluate(n=>n.scrollTop=0);await waitForLatest(true);
   await pick('main');await openWindow(ids[0]);await waitForLatest(true);
   await latest.click();await waitForLatest(false);
   // Late media layout can add height without a message change or scroll event.
   await log.evaluate(n=>{const content=document.createElement('div');content.className='scroll-test-media';content.style.height='900px';n.lastElementChild.append(content);});
   await waitForLatest(true);await latest.click();await waitForLatest(false);
   await log.locator('.scroll-test-media').evaluate(n=>n.remove());await waitForLatest(false);
   if(fullscreen){await page.locator('#chat-focus-toggle').click();await page.waitForFunction(()=>!document.documentElement.classList.contains('chat-focus'));}
  }
  await page.setViewportSize({width,height:3000});await log.evaluate(n=>n.scrollTop=n.scrollHeight);await waitForLatest(false);
  await page.setViewportSize({width,height:600});await waitForLatest(true);await latest.click();await waitForLatest(false);
  await page.setViewportSize({width,height:900});
  if(process.env.LOCAL_WINDOWS_CAPABILITIES_ONLY==='1'){assert.deepEqual(errors,[]);reports.push({width,capabilities:true,readOnly:true,scope:true,fullscreen:true,retry:true});await page.close();continue;}
  await log.evaluate(n=>n.scrollTop=0);await waitForLatest(true);await page.reload();await pane(ids[0]).waitFor();
  await log.evaluate(n=>n.scrollTop=0);await waitForLatest(true);await latest.click();await waitForLatest(false);
  if(process.env.LOCAL_WINDOWS_SCROLL_ONLY==='1'){assert.deepEqual(errors,[]);reports.push({width,scrollButton:true,reopenedWindow:true,reloadedPage:true,fullscreen:true,lateMediaLayout:true,viewportResize:true});await page.close();continue;}
  assert.equal(await push.getAttribute('aria-checked'),'false');assert.equal(await page.locator('.dax-window-actions button:visible').count(),2);assert(await localStop.isHidden());assert.equal(await page.getByRole('button',{name:/^(推送本轮|改名|关闭标签)$/}).count(),0);
  const execution=()=>pane(ids[0]).locator('.lw-progress');assert.equal(await execution().count(),1);assert.equal(await execution().getAttribute('open'),null);assert.equal(await execution().locator('.lw-progress-entry').count(),0,'collapsed card must not show execution rows');
  async function progressGeometry(label){
   const geometry=await pane(ids[0]).evaluate(n=>{
    const progress=n.querySelector('.lw-progress'),reply=n.querySelector('[data-message-id="plain-reply"] .agent-card');
    const p=progress.getBoundingClientRect(),r=reply.getBoundingClientRect();
    return {left:p.left-r.left,right:p.right-r.right,radius:getComputedStyle(progress).borderRadius,replyRadius:getComputedStyle(reply).borderRadius,summaryMinHeight:getComputedStyle(progress.querySelector(':scope>summary')).minHeight};
   });
   assert(Math.abs(geometry.left)<1.5&&Math.abs(geometry.right)<1.5,`${width} ${label}: execution card differs from reply bounds ${JSON.stringify(geometry)}`);
   assert.equal(geometry.radius,geometry.replyRadius);assert.equal(geometry.summaryMinHeight,'94px');
  }
  await progressGeometry('collapsed');
  assert((await execution().locator('.lw-progress-count').textContent()).includes('1 次工具调用 · 2 条记录 · 用时 12s'));
  await page.screenshot({path:path.join(output,'progress-collapsed-'+width+'.png'),fullPage:true});
  await execution().locator(':scope > summary').click();await execution().locator('.lw-progress-entry').first().waitFor();assert.equal(await execution().locator('.lw-progress-entry').count(),2);
  await progressGeometry('expanded');
  const outputDetail=()=>execution().locator('.lw-progress-output');assert.equal(await outputDetail().getAttribute('open'),null,'long outputs start folded');await outputDetail().locator('summary').click();
  await execution().evaluate(n=>{window.originalProgress=n;window.originalEntry=n.querySelector('.lw-progress-entry');window.originalOutput=n.querySelector('.lw-progress-output');});
  snapshots[ids[0]].messages.find(m=>m.type==='progress').progress.items.push({kind:'info',text:'最新进展：已核对聊天记录与窗口状态。'});
  await page.waitForFunction(()=>document.querySelector('.lw-progress-entry:last-child')?.textContent.includes('最新进展'));
  assert.equal(await execution().getAttribute('open'),'');assert.equal(await execution().locator('.lw-progress-entry').count(),3,'refresh must preserve expanded execution history');
  const entryColors=await execution().locator('.lw-progress-entry-head').evaluateAll(nodes=>nodes.map(n=>getComputedStyle(n).backgroundColor));assert.equal(new Set(entryColors).size,3,'tool calls, results and progress must have distinct muted backgrounds');
  assert(await execution().evaluate(n=>n===window.originalProgress&&n.querySelector('.lw-progress-entry')===window.originalEntry&&n.querySelector('.lw-progress-output')===window.originalOutput),'refresh replaced a reading node');assert.equal(await outputDetail().getAttribute('open'),'','refresh folded a long output');
  await page.screenshot({path:path.join(output,'progress-expanded-'+width+'.png'),fullPage:true});
  if(width===1920){
   const progress=snapshots[ids[0]].messages.find(m=>m.type==='progress').progress;
   for(let i=0;i<10;i++)progress.items.push({kind:i%2?'tool_result':'tool_use',tool:i%2?'Bash':'Read',text:i%2?'检查已返回，请结合输出判断结果。':'workbench/static/local-windows.js'});
   await page.waitForFunction(()=>document.querySelectorAll('.lw-progress-entry').length===13);
   await execution().locator(':scope > .agent-card-body').evaluate(n=>n.scrollTop=20);
   progress.items.push({kind:'tool_use',tool:'Bash',text:'node --check workbench/static/local-windows.js'});progress.state='running';
   await page.waitForFunction(()=>document.querySelector('.lw-progress')?.dataset.state==='running');
   assert(Math.abs(await execution().locator(':scope > .agent-card-body').evaluate(n=>n.scrollTop)-20)<2,'updates moved the reading position');assert(await execution().getByRole('button',{name:'查看最新记录 ↓'}).isVisible());
   await execution().getByRole('button',{name:'查看最新记录 ↓'}).click();assert(await execution().getByRole('button',{name:'查看最新记录 ↓'}).isHidden());
   progress.items.push({kind:'error',tool:'Bash',text:'示例：命令返回异常，请检查具体输出。<img src=x onerror=window.injected=1>'});progress.state='failed';progress.hidden=2;progress.truncated=true;
   await page.waitForFunction(()=>document.querySelector('.lw-progress')?.dataset.state==='failed');assert.equal(await execution().getAttribute('data-color'),'red');assert((await execution().locator('.lw-progress-empty').textContent()).includes('仅展示最近'));assert.equal(await execution().locator('img').count(),0);
   await page.screenshot({path:path.join(output,'progress-error-'+width+'.png'),fullPage:true});
   progress.state='completed';progress.items=progress.items.slice(0,3);progress.hidden=0;progress.truncated=false;
   progress.items[1].text+='\n追加的检查结果';await page.waitForFunction(()=>document.querySelector('.lw-progress-output pre')?.textContent.includes('追加的检查结果'));assert.equal(await outputDetail().getAttribute('open'),'','changing output text lost its open state');
  }
  await execution().locator(':scope > summary').click();assert.equal(await execution().getAttribute('open'),null);

  assert(await page.locator('#local-windows').evaluate(n=>n.closest('#daxiaojie')!==null));assert(await phone.isHidden());
  await pane(ids[0]).locator('textarea').fill('窗口一的独立草稿');
  await openWindow(ids[1]);await pane(ids[1]).locator('textarea').fill('窗口二的独立草稿');
  if(width===1920){
   const s=snapshots[ids[1]],permission=s.permission;s.permission={request_id:'question-current',is_question:true,questions:[{question:'选择检查范围',options:[]}]};
   const answer=pane(ids[1]).getByRole('textbox',{name:'回答当前问题'});await answer.fill('保留正在输入的回答');
   s.messages.push({id:'progress-question',sender:'bot',type:'progress',progress:{state:'waiting',items:[{kind:'info',text:'等待用户确认检查范围'}]}});
   await pane(ids[1]).locator('.lw-progress').waitFor();assert.equal(await answer.inputValue(),'保留正在输入的回答');assert(await answer.evaluate(n=>n===document.activeElement),'a progress update stole approval focus');
   s.permission=permission;await pane(ids[1]).getByRole('button',{name:'允许本次',exact:true}).waitFor();
  }
  await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname.includes('/permissions/')),pane(ids[1]).getByRole('button',{name:'允许本次',exact:true}).click()]);assert(calls.some(c=>c.action==='permission'&&c.id===ids[1]));
  await pick('main');assert(await phone.locator('.chat-conversation').isVisible());assert.equal(await phone.locator('textarea').inputValue(),'主通道的独立草稿');
  await pick(ids[0]);assert.equal(await pane(ids[0]).locator('textarea').inputValue(),'窗口一的独立草稿');
  await panel();assert(await main.isVisible());for(const id of [ids[0],ids[1]])assert(await bar.locator('[role=tab][data-tab-id="'+id+'"]').isVisible(),'an open window was folded away');
  // Compare the actual reading rectangle with the same page before window enhancements.
  const baseline=await browser.newPage({viewport:{width,height:900},...(width<600?{isMobile:true,hasTouch:true}:{})});await baseline.route('**/*',intercept);await baseline.goto(origin+'/?view=daxiaojie&baseline=1');await baseline.locator('#daxiaojie .agent-msg').first().waitFor();
  async function reading(p,selector){return p.locator(selector).evaluate(n=>{const r=n.getBoundingClientRect(),s=getComputedStyle(n);return {x:r.x,y:r.y,width:r.width,height:r.height,textWidth:n.clientWidth-parseFloat(s.paddingLeft)-parseFloat(s.paddingRight),textLeft:r.left+parseFloat(s.paddingLeft),textRight:r.right-parseFloat(s.paddingRight)};});}
  async function appearance(host){return host.evaluate(n=>{
   const selectors=['[data-message-id="user0"] .agent-text','[data-message-id="plain-reply"] .agent-card','[data-message-id="plain-reply"] .agent-card-body','[data-message-id="plain-reply"] .markdown-body','[data-message-id="plain-reply"] .agent-message-avatar','[data-message-id="plain-reply"] .agent-msg-content>small','[data-message-id="plain-reply"] .chat-copy','[data-message-id="plain-reply"] pre','[data-message-id="plain-reply"] blockquote','[data-message-id="result0"] .agent-card','[data-message-id="result0"] .agent-card-head','[data-message-id="result0"] .agent-card-body','[data-message-id="image-reply"] .agent-images img'];
   const properties=['backgroundColor','color','fontFamily','fontSize','lineHeight','padding','border','borderRadius','display','gap','whiteSpace'];
   return Object.fromEntries(selectors.map(selector=>{const node=n.querySelector(selector);if(!node)throw Error('Missing shared message element: '+selector);const style=getComputedStyle(node);return [selector,Object.fromEntries(properties.map(p=>[p,style[p]]))];}));
  });}
  async function sharedMessages(label){assert.deepEqual(await appearance(pane(ids[0])),await appearance(baseline.locator('#daxiaojie .agent-layout .agent-messages')),`${width} ${label}: window messages differ from the main channel`);}
  function same(actual,expected,label){for(const k of ['x','y','width','height','textWidth'])assert(Math.abs(actual[k]-expected[k])<=1.5,`${width} ${label} ${k}: ${JSON.stringify({actual,expected})}`);}
  await baseline.locator('#agent-input-daxiaojie').fill('主通道的独立草稿');const normal=await reading(baseline,'#daxiaojie .agent-layout .agent-messages');await pick('main');const normalMain=await reading(page,'#daxiaojie .agent-layout .agent-messages');await pick(ids[0]);const retainedTitle=await page.locator('#local-windows .lw-top').boundingBox();same(await reading(page,'.lw-pane[data-window-id="'+ids[0]+'"] .lw-messages'),{...normalMain,y:normalMain.y+(retainedTitle?.height||0),height:normalMain.height-(retainedTitle?.height||0)},'normal local');if(await page.evaluate(()=>document.body.classList.contains('chat-side-rails'))){const rail=await page.locator('.dax-window-rail').boundingBox();assert(rail.x>=normalMain.x+normalMain.width,'normal-mode conversation list must stay on the right');}
  await sharedMessages('normal');
  assert.equal(await pane(ids[0]).locator('[data-message-id="plain-reply"] .agent-text,[data-message-id="plain-reply"] .agent-card-head').count(),0,'Bridge text replies must match Feishu headerless cards');
  assert.equal(await pane(ids[0]).locator('[data-message-id="plain-reply"] .agent-card').evaluate(n=>getComputedStyle(n).backgroundColor),'rgb(255, 255, 255)','ordinary replies must use the main channel white card');
  assert.equal(await pane(ids[0]).locator('[data-message-id="user0"] .chat-copy').count(),0,'user copy behavior must match the main channel');
  assert.equal(await pane(ids[0]).locator('[data-message-id="plain-reply"] .agent-message-avatar img').getAttribute('src'),'/brand.png');
  await page.evaluate(()=>{window.copiedReplies=[];navigator.clipboard.writeText=async text=>window.copiedReplies.push(text);});
  await pane(ids[0]).locator('[data-message-id="plain-reply"]').getByRole('button',{name:'复制回复',exact:true}).click();
  await page.waitForFunction(()=>window.copiedReplies.length===1);assert.equal(await page.evaluate(()=>window.copiedReplies[0]),replyText,'copy must preserve the original Markdown');
  await pane(ids[0]).locator('[data-message-id="result0"]').getByRole('button',{name:'复制回复',exact:true}).click();
  await page.waitForFunction(()=>window.copiedReplies.length===2);assert.equal(await page.evaluate(()=>window.copiedReplies[1]),'本轮结果\n\n本窗口的回复。<img src=x onerror=window.injected=1>');
  await page.waitForFunction(()=>[...document.querySelectorAll('#local-windows .chat-copy')].every(n=>n.dataset.state==='idle'));
  await page.screenshot({path:path.join(output,'shared-chat-'+width+'.png'),fullPage:true});
  await baseline.locator('#chat-focus-toggle').click();await baseline.waitForFunction(()=>document.documentElement.classList.contains('chat-focus'));const originalFull=await reading(baseline,'#daxiaojie .agent-layout .agent-messages');
  await page.locator('#chat-focus-toggle').click();await page.waitForFunction(()=>document.documentElement.classList.contains('chat-focus'));
  assert(await pane(ids[0]).isVisible());const fullLocal=await reading(page,'.lw-pane[data-window-id="'+ids[0]+'"] .lw-messages');same(fullLocal,{...originalFull,x:fullLocal.x,width:fullLocal.width},'full-screen local');
  await sharedMessages('full-screen');
  await progressGeometry('full-screen');
  assert.equal(await page.locator('#chat-focus-slot .agent-toolbar:visible').count(),0,'phone action leaked into a local page');
  await pick('main');assert(await phone.locator('.chat-conversation').isVisible());assert(await page.evaluate(()=>document.documentElement.classList.contains('chat-focus')));same(await reading(page,'#daxiaojie .agent-layout .agent-messages'),fullLocal,'full-screen main');
  await pick(ids[0]);if(width>=1280){const rail=await page.locator('.dax-window-rail').boundingBox(),content=await reading(page,'.lw-pane[data-window-id="'+ids[0]+'"] .lw-messages');assert(rail.x+rail.width<=content.textLeft,'window rail covers the reading column');}
  await page.screenshot({path:path.join(output,'tabs-fullscreen-'+width+'.png'),fullPage:true});assert(await push.isVisible());assert(await archive.isVisible());const actions=await page.locator('.dax-window-action').evaluateAll(nodes=>nodes.filter(n=>n.getClientRects().length).map(n=>({width:n.getBoundingClientRect().width,radius:getComputedStyle(n).borderRadius})));const exit=await page.locator('#chat-focus-toggle').evaluate(n=>({width:n.getBoundingClientRect().width,radius:getComputedStyle(n).borderRadius}));for(const a of actions)assert.deepEqual(a,exit);await page.screenshot({path:path.join(output,'window-actions-'+width+'.png'),fullPage:true});
  await push.click();await page.waitForFunction(()=>document.querySelector('[role=switch][aria-label=结果推送]')?.getAttribute('aria-checked')==='true');assert.equal(windows[0].push_mode,'auto');await push.click();await page.waitForFunction(()=>document.querySelector('[role=switch][aria-label=结果推送]')?.getAttribute('aria-checked')==='false');assert.equal(windows[0].push_mode,'off');
  await baseline.evaluate(()=>window.Workbench.show('daxiaojie'));const fishComposer=await baseline.locator('#daxiaojie .chat-composer').boundingBox(),assistantComposer=await pane(ids[0]).locator('.lw-composer').boundingBox();assert(Math.abs(fishComposer.x+fishComposer.width/2-assistantComposer.x-assistantComposer.width/2)<1.5,`${width}: assistant composer must stay centered like Fish`);
  await baseline.close();await page.locator('#chat-focus-toggle').click();await page.waitForFunction(()=>!document.documentElement.classList.contains('chat-focus'));
  await pane(ids[0]).locator('textarea').focus();await page.waitForTimeout(4500);assert(await pane(ids[0]).locator('textarea').evaluate(n=>n===document.activeElement),'refresh stole composer focus');
  await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/send')),pane(ids[0]).getByRole('button',{name:'发送 ↗',exact:true}).click()]);assert(calls.some(c=>c.action==='send'&&c.id===ids[0]&&c.text==='窗口一的独立草稿'));
  await openWindow(ids[2]);assert(await archive.isHidden(),'stop replaces archive while a window is busy');assert(await localStop.isVisible());await pick('main');await openWindow(ids[1]);assert.equal(await pane(ids[1]).locator('textarea').inputValue(),'窗口二的独立草稿');
  if(width===1920){for(let i=0;i<3;i++){await bar.getByRole('button',{name:'新建本地窗口',exact:true}).click();const blank=await page.locator('.lw-pane').getAttribute('data-window-id');await bar.locator('.lw-tab[data-tab-id="'+blank+'"] .lw-tab-close').click();const pending=await page.evaluate(()=>JSON.parse(sessionStorage.getItem('dafeiyu.local-windows.views')).pending);assert(!pending.some(w=>w.id===blank),'unused blank pages must not collect in browser history');}assert.equal(createAttempts,0);}
  await panel();await bar.getByRole('button',{name:'新建本地窗口',exact:true}).click();
  const provisional=await page.locator('.lw-pane').getAttribute('data-window-id');assert(provisional.startsWith('draft-'));assert.equal(await bar.locator('.lw-tab[data-tab-id="'+provisional+'"] .lw-tab-title').textContent(),'新窗口');assert.equal(await bar.locator('.lw-tab[data-tab-id="'+provisional+'"] .lw-tab-title').textContent(),'新窗口');assert.equal(createAttempts,0,'plus must not create a server session');assert.equal(await page.locator('dialog[open]').count(),0);
  await pane(provisional).locator('textarea').fill('刷新后仍保留');await page.reload();await pane(provisional).waitFor();assert.equal(await pane(provisional).locator('textarea').inputValue(),'刷新后仍保留');assert.equal(createAttempts,0,'draft refresh must stay browser-only');
  bridgeConnected=false;
  await page.waitForFunction(()=>document.querySelector('.lw-send-status')?.textContent.includes('执行连接已断开'));
  assert(await pane(provisional).locator('.lw-send-status').isVisible(),'disconnection reason must be visible beside the composer');
  assert(await pane(provisional).getByRole('button',{name:'发送 ↗',exact:true}).isDisabled());
  assert.equal(await pane(provisional).locator('textarea').inputValue(),'刷新后仍保留');assert.equal(createAttempts,0,'offline drafts must not create sessions');
  bridgeConnected=true;
  await page.waitForFunction(()=>!document.querySelector('.lw-pane [type=submit]').disabled);
  assert(await pane(provisional).locator('.lw-send-status').isHidden());assert.equal(createAttempts,0,'reconnection must not automatically send a draft');
  await panel();await bar.locator('.lw-tab[data-tab-id="'+provisional+'"] .lw-tab-close').click();await openWindow(provisional);assert.equal(await pane(provisional).locator('textarea').inputValue(),'刷新后仍保留');assert.equal(createAttempts,0,'closing and reopening a draft must not create a session');
  if(width===1920){await push.click();await page.waitForFunction(()=>document.querySelector('[role=switch][aria-label=结果推送]')?.getAttribute('aria-checked')==='true');await pane(provisional).locator('[type=file]').setInputFiles({name:'sample.png',mimeType:'image/png',buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aKZkAAAAASUVORK5CYII=','base64')});await pane(provisional).locator('.lw-attachment').waitFor();assert.equal(createAttempts,0);}
  await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/send')),pane(provisional).getByRole('button',{name:'发送 ↗',exact:true}).click()]);const created=windows.at(-1);await pane(created.id).waitFor();assert.equal(createAttempts,1);assert.equal(created.title,'新窗口');assert.equal(created.push_mode,width===1920?'auto':'off');if(width===1920)assert.equal(calls.find(c=>c.action==='send'&&c.id===created.id).images.length,1);assert(calls.some(c=>c.action==='send'&&c.id===created.id&&c.text==='刷新后仍保留'));assert.equal(await bar.locator('[data-tab-id="'+provisional+'"]').count(),0);assert.equal(await pane(created.id).locator('textarea').inputValue(),'');
  if(width===1920){
   holdCreate=true;await bar.getByRole('button',{name:'新建本地窗口',exact:true}).click();const closing=await page.locator('.lw-pane').getAttribute('data-window-id');await pane(closing).locator('textarea').fill('关闭页面不取消首次发送');await pane(closing).getByRole('button',{name:'发送 ↗',exact:true}).click();await page.waitForTimeout(100);assert(releaseCreate);await bar.locator('.lw-tab[data-tab-id="'+closing+'"] .lw-tab-close').click();const previous=new URL(page.url()).searchParams.get('window');const sent=page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/send'));releaseCreate();await sent;holdCreate=false;assert.equal(new URL(page.url()).searchParams.get('window'),previous,'background creation reopened the closed page');assert.equal(await bar.locator('.lw-tab[data-tab-id="'+windows.at(-1).id+'"] [role=tab]').getAttribute('aria-selected'),'false');assert(calls.some(c=>c.action==='send'&&c.text==='关闭页面不取消首次发送'));
   failCreate=true;await bar.getByRole('button',{name:'新建本地窗口',exact:true}).click();const uncertain=await page.locator('.lw-pane').getAttribute('data-window-id');await pane(uncertain).locator('textarea').fill('创建失败后保留');await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname==='/api/local-windows'&&r.request().method()==='POST'),pane(uncertain).getByRole('button',{name:'发送 ↗',exact:true}).click()]);await page.waitForFunction(()=>document.querySelector('.lw-pane .lw-empty-hint')?.textContent.includes('待核对'));assert(await pane(uncertain).getByRole('button',{name:'发送 ↗',exact:true}).isDisabled());const attempts=createAttempts;await page.reload();await pane(uncertain).waitFor();assert.equal(await pane(uncertain).locator('textarea').inputValue(),'创建失败后保留');assert.equal(createAttempts,attempts,'uncertain creation retried after reload');await panel();await bar.locator('.lw-tab[data-tab-id="'+uncertain+'"] .lw-tab-close').click();failCreate=false;
  }
  await openWindow(ids[2]);snapshots[ids[2]].turns.at(-1).status='completed';windows[2].latest_turn=snapshots[ids[2]].turns.at(-1);await page.waitForFunction(()=>!document.querySelector('.dax-window-archive').disabled);await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/archive')),archive.click()]);await page.waitForFunction(()=>!document.querySelector('.lw-local-tabs [data-tab-id="33333333333333333333333333333333"]'));assert(calls.some(c=>c.action==='archive'&&c.id===ids[2]));assert.equal(calls.filter(c=>c.action==='push'||c.action==='stop').length,0);
  const archivedMessages=JSON.stringify(snapshots[ids[2]].messages),attemptsBeforeRestore=createAttempts;
  await panel();await page.getByRole('button',{name:'已归档窗口',exact:true}).click();
  assert(await bar.isHidden(),'archives must replace the list, not float above it');
  assert(await page.locator('.lw-window-menu').evaluate(n=>n.parentElement.classList.contains('lw-drawer')));
  const archiveBounds=await page.locator('.lw-window-menu').evaluate(n=>{const a=n.getBoundingClientRect(),b=n.parentElement.getBoundingClientRect();return a.left>=b.left&&a.right<=b.right+1&&a.top>=b.top&&a.bottom<=b.bottom+1;});assert(archiveBounds,'archive content escaped the shared drawer');
  await page.locator('.lw-window-menu .lw-window[data-window-id="'+ids[2]+'"]').click();await pane(ids[2]).waitFor();
  assert(await pane(ids[2]).locator('textarea').evaluate(n=>n.readOnly));
  await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/restore')),page.getByRole('button',{name:'移出归档',exact:true}).click()]);
  await page.waitForFunction(id=>document.querySelector('.lw-pane[data-window-id="'+id+'"] textarea')?.readOnly===false,ids[2]);assert.equal(JSON.stringify(snapshots[ids[2]].messages),archivedMessages);assert.equal(createAttempts,attemptsBeforeRestore);
  await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/archive')),archive.click()]);
  await panel();await page.getByRole('button',{name:'已归档窗口',exact:true}).click();
  await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/restore')),page.getByRole('button',{name:'移出归档：比较两份方案',exact:true}).click()]);
  await pane(ids[2]).waitFor();await pane(ids[2]).locator('textarea').fill('恢复后继续聊天');assert(await pane(ids[2]).getByRole('button',{name:'发送 ↗',exact:true}).isEnabled());assert.equal(calls.filter(c=>c.action==='restore'&&c.id===ids[2]).length,2);assert.equal(createAttempts,attemptsBeforeRestore);
  // Stopping is bound to the clicked window even if selection changes while awaiting HTTP.
  snapshots[ids[2]].turns.at(-1).status='running';windows[2].latest_turn=snapshots[ids[2]].turns.at(-1);
  await openWindow(ids[2]);await localStop.waitFor();assert(await archive.isHidden());
  if(width>=1280){await page.evaluate(()=>WorkbenchChatFocus.set(true));await controlColumn([page.locator('#chat-focus-toggle'),push,localStop,capabilityButton]);await page.evaluate(()=>WorkbenchChatFocus.set(false));}
  const otherStatus=snapshots[ids[0]].turns.at(-1).status;holdStop=true;
  const stopRequest=page.waitForRequest(r=>new URL(r.url()).pathname.endsWith('/stop'));await localStop.click();await stopRequest;
  assert(await localStop.isDisabled());await localStop.evaluate(n=>n.click());assert.equal(calls.filter(c=>c.action==='stop').length,1);
  await openWindow(ids[0]);assert.equal(calls.find(c=>c.action==='stop').id,ids[2]);
  const stopResponse=page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/stop'));holdStop=false;releaseStop();await stopResponse;
  await openWindow(ids[2]);await page.waitForFunction(()=>document.querySelector('.lw-send-status')?.textContent.includes('正在停止'));
  assert(await localStop.isDisabled());assert.equal(snapshots[ids[0]].turns.at(-1).status,otherStatus);
  snapshots[ids[2]].turns.at(-1).status='stopped';windows[2].latest_turn=snapshots[ids[2]].turns.at(-1);
  await page.evaluate(id=>window.__localWindowStreams.at(-1).dispatchEvent(new MessageEvent('changed',{data:JSON.stringify({window_id:id})})),ids[2]);
  await archive.waitFor();assert(await localStop.isHidden());assert.equal(calls.filter(c=>c.action==='stop').length,1);
  await openWindow(ids[0]);
  assert.equal(new URL(page.url()).searchParams.get('view'),'daxiaojie');assert.equal(await page.locator('[data-local-windows-nav]').count(),0);
  assert.equal(await page.evaluate(()=>window.injected),undefined);assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'page overflows at '+width);assert.deepEqual(errors,[]);
  await page.waitForFunction(()=>document.querySelector('.lw-composer').getBoundingClientRect().bottom<=innerHeight);
  await page.screenshot({path:path.join(output,'windows-'+width+'.png'),fullPage:true});reports.push({width,pinnedMain:true,siblingTabs:true,sharedFullscreen:true,closeAndReopen:true,draftIsolation:true,refreshFocus:true,approval:true,targetedSend:true,draftRestore:true,originalReadingSpace:true,singlePage:true,simplePushAndArchive:true,lazyCreation:true,noFeishuWrites:true});await page.close();
 }console.log(JSON.stringify(reports));}finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
