/* All network traffic is intercepted; no messages reach Feishu or a real agent. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const staticRoot=path.resolve(__dirname,'../static');
const output=path.resolve(__dirname,'../worker-state/agent-chat-ui');
const origin='https://work.example.test';
const state={settings:{enabled:false,model:'demo',fallback_enabled:false,fallback_models:[],budget_usd:3},
 items:[],reminders:[],runs:[],work_tasks:[],work_runs:[],notifications:[],task_schedules:[],progress_events:[],sync_jobs:[],
 auto:{tasks:[],turns:[]},task_view:{definitions:[],executions:[],execution_count:0},model_policy:{options:[],cooldowns:[]},tunnel:{status:'disabled'}};
const agents=[{id:'bailong',name:'白龙',avatar_url:'/api/agents/bailong/avatar'},{id:'daxiaojie',name:'大小姐',avatar_url:'/api/agents/daxiaojie/avatar'}];
const rows=Object.fromEntries(agents.map(({id})=>[id,Array.from({length:49},(_,i)=>({
 id:id+i,time:'11-08 22:20',sender:i%2?'bot':'user',type:'text',text:'一起核对最近的工作进展。'.repeat(12)})).concat({
 id:id+'long-reply',time:'11-19 21:10',parent:'user-question',sender:'bot',type:'text',
 text:'下面按三个步骤解释这件事。\n\n**一、先确认数据来源。**\n\n把已有的信息放在一起，明确单位和时间，再比较各个方案。\n\n- 查看同一时期的数据，保留有依据的结论。\n- 信息不完整时，说明缺少什么，再继续分析。\n\n**二、对照关键差异。**\n\n'+('这段长回复用于检查手机正文的宽度，读到中间时左边也不应空出整列头像的位置。\n\n').repeat(8)}, {
 id:id+'permission',time:'11-08 22:21',sender:'bot',type:'card',card:{title:'权限请求',color:'orange',markdown:'请核对这项演示操作。',
 buttons:[{label:'允许',replyable:true},{label:'拒绝',replyable:true}]}})]));
const sends=[],deletes=[],errors=[];let failSend=false;
const sessionRows=Object.fromEntries(agents.map(a=>[a.id,[{id:'s2',active:true,name:a.name+'的当前会话：核对近期工作进展与接下来的安排，让长标题也能清晰展示'},{id:'s1',active:false,name:'上一段讨论',agent_session_id:'demo-session'}]]));
async function intercept(page){
 page.on('pageerror',error=>errors.push(error.message));
 await page.route('**/*',async route=>{
  const request=route.request(),url=new URL(request.url()),p=decodeURIComponent(url.pathname);
  assert.equal(url.origin,origin,'unexpected external request');
  const json=(data,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(data)});
  if(p==='/api/inspection/sources')return json({sources:[],connections:[],connectors:[],parser_names:{}});
      if(p==='/api/manager/credits')return json({status:'ready',balance:1234,accounts:2,realms:{cn:{status:'ready',balance:1000,accounts:1,updated_at:Date.now()/1000},global:{status:'ready',balance:234,accounts:1,updated_at:Date.now()/1000}},refreshing:false});
      if(p==='/api/state')return json(state);
  if(p==='/api/agents')return json({agents});
  if(p==='/api/links')return json({checks:[]});
  if(/^\/api\/agents\/(bailong|daxiaojie)\/avatar$/.test(p))return route.fulfill({status:200,contentType:'image/png',body:fs.readFileSync(path.join(staticRoot,'brand.png'))});
  if(/^\/api\/agents\/(bailong|daxiaojie)\/images\//.test(p))return route.fulfill({status:200,contentType:'image/png',body:fs.readFileSync(path.join(staticRoot,'brand.png'))});
  if(p==='/api/fish/state')return json({memory:{name:'小鱼',notes:''},pet:{ready:true},preferences:{},events:[]});
  if(p==='/api/fish/history')return json({messages:Array.from({length:30},(_,i)=>({role:i%2?'assistant':'user',content:'演示聊天记录。'.repeat(15)}))});
  const deletion=p.match(/^\/api\/agents\/(bailong|daxiaojie)\/sessions\/delete$/);
  if(deletion){
    const id=deletion[1],body=request.postDataJSON();deletes.push({id,...body});
    sessionRows[id]=sessionRows[id].filter(row=>row.id!==body.session_id);
    return json({deleted:true,session_id:body.session_id});
  }
  const match=p.match(/^\/api\/agents\/(bailong|daxiaojie)\/(state|messages|send|events)$/);
  if(match){
   const [,id,action]=match;
   if(action==='state')return json({name:agents.find(a=>a.id===id).name,available:true,active:'s2',open_url:'https://applink.feishu.cn/',
    sessions:sessionRows[id]});
   if(action==='events')return route.fulfill({status:200,contentType:'text/event-stream',body:'retry: 60000\nevent: reset\nid: 0\ndata: {"messages":[]}\n\n'});
   if(action==='messages')return json({messages:rows[id],cursor:0});
   assert.equal(request.headers()['x-reminder-token'],'fixture-token');
   if(failSend){failSend=false;return json({error:'演示发送失败'},503);}
   const body=request.postDataJSON(),text=body.text;sends.push({id,text,...(body.images?{imageCount:body.images.length}:{})});
   rows[id].push({id:id+'sent'+sends.length,sender:'user',type:'text',text,
     ...(body.images?{images:body.images.map((_,i)=>'img_fixture_'+i)}:{})});
   return json({sent:true,message:rows[id].at(-1)});
  }
  if(p.startsWith('/api/'))throw Error('Unexpected API: '+p);
  const file=path.join(staticRoot,p==='/'||p==='/fish'?'index.html':p.slice(1));
  if(!fs.existsSync(file))return route.fulfill({status:404,body:''});
  const types={'.html':'text/html','.js':'application/javascript','.css':'text/css','.png':'image/png','.svg':'image/svg+xml'};
  let body=fs.readFileSync(file);if(file.endsWith('.html'))body=body.toString().replaceAll('{{TOKEN}}','fixture-token');
  return route.fulfill({status:200,contentType:types[path.extname(file)]||'application/octet-stream',body,
   headers:{'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'"}});
 });
}
async function show(page,id){
 await page.locator('.section-link[data-view='+id+']').click();
 if(id!=='fish')await page.locator('#'+id+' .agent-msg').first().waitFor();
}
async function geometry(page,id){
 return page.locator('#'+id+' .chat-composer').evaluate(form=>{
  const r=form.getBoundingClientRect(),input=form.querySelector('textarea').getBoundingClientRect();
  const messages=form.closest('.chat-conversation').querySelector('.chat-messages');
  return {x:r.x,y:r.y,width:r.width,height:r.height,inputY:input.y,inputHeight:input.height,
   scrollable:messages.scrollHeight>messages.clientHeight,bottom:r.bottom,viewport:innerHeight,scrollY,
   overflow:document.documentElement.scrollWidth>innerWidth};
 });
}
async function iconControls(page){
 const controls=await page.evaluate(()=>{
  const tabs=[...document.querySelectorAll('[data-section-nav=chat] .section-link')].filter(n=>n.getClientRects().length);
  const tools=[...document.querySelectorAll('#chat-focus-slot .agent-tool')].filter(n=>n.getClientRects().length);
  const boxes=tabs.map(n=>n.getBoundingClientRect());
  return {horizontal:boxes.every(r=>Math.abs(r.top-boxes[0].top)<1),
   avatarsOnly:tabs.every(n=>!n.querySelector('.section-label').getClientRects().length),
   hints:[...tabs,...tools].every(n=>n.dataset.tooltip&&n.getAttribute('aria-label')===n.dataset.tooltip&&!n.hasAttribute('title')),
   iconsOnly:tools.every(n=>!n.querySelector('.tool-label').getClientRects().length&&n.querySelector('svg,i').getClientRects().length)};
 });
 assert(controls.horizontal,'assistant avatars must stay in one horizontal row');
 assert(controls.avatarsOnly);assert(controls.hints);assert(controls.iconsOnly);
}
(async()=>{
 fs.mkdirSync(output,{recursive:true});
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
 try{
  const reports=[];
  for(const [width,height] of [[1440,1000],[1024,768],[320,740],[375,812],[390,844],[390,500],[430,932],[844,390]]){
   const page=await browser.newPage({viewport:{width,height},...(width<600?{isMobile:true,hasTouch:true}:{})});
   await intercept(page);await page.goto(origin+'/fish');
   await page.locator('[data-agent-nav]').first().waitFor();
   await page.locator('#fish .message').first().waitFor();
   const baseline=await geometry(page,'fish');
   for(const {id} of agents){
    await show(page,id);const actual=await geometry(page,id);
    await iconControls(page);
    await page.waitForFunction(id=>document.querySelector('#'+id+' .agent-avatar img')?.naturalWidth>0,id);
    assert(await page.locator('[data-view='+id+'] .agent-nav-avatar img').count());
    assert(await page.locator('#'+id+' .agent-message-avatar img').count());
    // At 320 px, different assistant placeholders can wrap to different textarea heights.
    for(const key of width<350?['x','width','bottom']:['x','y','width','height','inputY','inputHeight'])assert(Math.abs(actual[key]-baseline[key])<2,`${width}x${height} ${id} ${key}: ${JSON.stringify({actual,baseline})}`);
    assert(actual.bottom<=height,`${id} composer below viewport`);assert(actual.scrollable);assert(!actual.overflow);
    if(width<=600){
     const reply=page.locator('#'+id+' [data-message-id="'+id+'long-reply"]');await reply.scrollIntoViewIfNeeded();
     const layout=await reply.evaluate(row=>{
      const list=row.closest('.agent-messages'),body=row.querySelector('.agent-text'),r=body.getBoundingClientRect(),l=list.getBoundingClientRect(),avatar=row.querySelector('.agent-message-avatar').getBoundingClientRect();
      return {left:r.left-l.left,width:r.width,available:list.clientWidth,bodyTop:r.top,avatarBottom:avatar.bottom};
     });
     assert(layout.left<=18,`${width}px ${id}: reply retains empty left gutter ${JSON.stringify(layout)}`);
     assert(layout.width>=layout.available-36,`${width}px ${id}: long reply wastes reading width ${JSON.stringify(layout)}`);
     assert(layout.bodyTop>=layout.avatarBottom,`${id}: avatar must sit above the mobile reply`);
     const card=page.locator('#'+id+' .agent-card').first();await card.scrollIntoViewIfNeeded();
     assert(await card.evaluate(n=>n.getBoundingClientRect().width>=n.closest('.agent-messages').clientWidth-36),`${id}: mobile card should use the full reading column`);
     await reply.locator('p').nth(3).scrollIntoViewIfNeeded();
     await page.screenshot({path:path.join(output,`${id}-reading-${width}x${height}.png`),animations:'disabled'});
    }
    if(width<=900){
     assert(!(await page.locator('#'+id+' .agent-aside').isVisible()));
     await page.locator('#chat-focus-slot [data-sessions-open]').click();
     assert(await page.locator('#'+id+' .agent-aside').isVisible());
     const expanded=await geometry(page,id);
     assert.equal(expanded.y+expanded.scrollY,actual.y+actual.scrollY);
     await page.keyboard.press('Escape');
    }
   }
   await page.screenshot({path:path.join(output,`chat-${width}x${height}.png`),animations:'disabled'});
   reports.push({width,height,aligned:true,composerVisible:true});await page.close();
  }
  const page=await browser.newPage({viewport:{width:1440,height:1000}});await intercept(page);
  await page.goto(origin+'/?view=bailong');await page.locator('#bailong .agent-msg').first().waitFor();
  assert.equal(await page.locator('#chat-focus-toggle').getAttribute('aria-label'),'进入全屏');
  assert.equal(await page.locator('#chat-focus-toggle').getAttribute('data-tooltip'),'进入全屏');
  const hint=page.locator('#chat-control-tooltip');
  await page.locator('#chat-focus-toggle').hover();await hint.waitFor({timeout:350});assert.equal(await hint.textContent(),'进入全屏');
  await page.mouse.move(800,800);await hint.waitFor({state:'hidden'});
  await page.locator('.section-link[data-view=fish]').hover();await page.locator('.section-link[data-view=bailong]').hover();
  await hint.waitFor({timeout:350});assert.equal(await hint.textContent(),'白龙');
  await page.mouse.move(800,800);await hint.waitFor({state:'hidden'});
  await page.locator('#chat-focus-toggle').focus();await page.keyboard.press('Shift+Tab');
  await hint.waitFor({timeout:350});assert.equal(await hint.textContent(),'在飞书中打开');
  await page.keyboard.press('Escape');await hint.waitFor({state:'hidden'});
  // Wide full-screen has no reserved top strip and tools stay outside the reading column.
  await page.locator('#chat-focus-toggle').click();
  for(const width of [1920,1440,1280]){
   await page.setViewportSize({width,height:1000});
   for(const id of ['fish','bailong','daxiaojie']){
    await show(page,id);
    await iconControls(page);
    const toggle=await page.locator('#chat-focus-toggle').boundingBox();assert.equal(toggle.y,16);assert.equal(toggle.x+toggle.width,width-16);
    assert.equal(await page.locator('#chat-focus-toggle').getAttribute('aria-label'),'退出全屏');
    assert.equal(await page.locator('#chat-focus-toggle').getAttribute('data-tooltip'),'退出全屏（Esc）');
    const layout=await page.locator('#'+id+' .chat-conversation').evaluate(conversation=>{
     const list=conversation.querySelector('.chat-messages'),style=getComputedStyle(list),left=parseFloat(style.paddingLeft),right=innerWidth-parseFloat(style.paddingRight);
     const controls=[...document.querySelectorAll('#section-navigation [data-section-nav=chat] .section-link,#chat-focus-slot button,#chat-focus-toggle')].filter(n=>n.getClientRects().length);
     const chip=document.querySelector('#chat-focus-slot .agent-session-chip'),tabs=document.querySelector('[data-section-nav=chat]').getBoundingClientRect(),r=chip?.getBoundingClientRect();
     return {top:conversation.getBoundingClientRect().top,logTop:list.getBoundingClientRect().top,bar:getComputedStyle(document.querySelector('#section-navigation')).display,controlsOutside:controls.every(n=>{const r=n.getBoundingClientRect();return r.right<=left||r.left>=right;}),overflow:document.documentElement.scrollWidth>innerWidth,
      title:chip?{left:r.left,right:r.right,top:r.top,height:r.height,lineHeight:parseFloat(getComputedStyle(chip).lineHeight),fontSize:parseFloat(getComputedStyle(chip).fontSize),fontWeight:getComputedStyle(chip).fontWeight,avatarGap:r.top-tabs.bottom,alignedWithAvatars:r.left===tabs.left,insideLeftMargin:r.right<=left,text:chip.textContent,hint:chip.title}:null};
    });
    assert.equal(layout.top,0);assert.equal(layout.logTop,0);assert.equal(layout.bar,'contents');assert(layout.controlsOutside,`${width} ${id}: tools overlap transcript`);assert(!layout.overflow);
    if(id==='fish')assert.equal(layout.title,null);
    else{
     const title=layout.title;assert(title&&title.height>0);assert.equal(title.left,16);assert(title.alignedWithAvatars);assert.equal(title.avatarGap,16);assert(title.insideLeftMargin,`${width} ${id}: session title overlaps the transcript`);
     assert.equal(title.fontSize,width<1440?13:14);assert.equal(title.fontWeight,'600');assert(Math.abs(title.height-title.lineHeight)<1,'long session title must stay on a single line');assert(title.text.includes(agents.find(a=>a.id===id).name));assert.equal(title.hint,'当前会话：'+title.text);
    }
   }
   const reply=page.locator('#daxiaojie [data-message-id=daxiaojielong-reply]');await reply.locator('p').nth(3).scrollIntoViewIfNeeded();
   await page.screenshot({path:path.join(output,`full-screen-reading-${width}.png`),animations:'disabled'});
  }
  for(const selector of ['#chat-focus-toggle','#chat-focus-slot [data-sessions-open]','#chat-focus-slot [data-new-session-quick]','#chat-focus-slot [data-open]']){
   const button=page.locator(selector);await button.hover();await hint.waitFor({timeout:350});assert.equal(await hint.textContent(),await button.getAttribute('data-tooltip'));
   const box=await hint.boundingBox();assert(box.x>=0&&box.x+box.width<=1280&&box.y>=0&&box.y+box.height<=1000,'fast tooltip must stay inside the viewport');
  }
  await page.locator('#daxiaojie [data-attach]').hover();await hint.waitFor({timeout:350});
  assert((await hint.textContent()).startsWith('添加图片'));assert((await hint.boundingBox()).width>=250,'long hint should use the available width after hovering right-edge controls');
  await page.locator('#chat-focus-slot [data-sessions-open]').click();assert(await page.locator('#daxiaojie .agent-aside').isVisible());
  await hint.waitFor({state:'hidden'});
  await page.keyboard.press('Escape');assert(await page.locator('html').evaluate(n=>n.classList.contains('chat-focus')));assert(!(await page.locator('#daxiaojie .agent-aside').isVisible()));
  for(const width of [1024,390]){
   await page.setViewportSize({width,height:844});
   const layout=await page.locator('#daxiaojie .chat-conversation').evaluate(n=>({top:n.getBoundingClientRect().top,overflow:document.documentElement.scrollWidth>innerWidth}));
   assert.equal(layout.top,width<=600?52:56);assert(!layout.overflow);
   assert(await page.locator('#chat-focus-slot [data-sessions-open]').isVisible());
   assert(await page.locator('#chat-focus-toggle').isVisible());
   await iconControls(page);
  }
  await page.keyboard.press('Escape');assert(!(await page.locator('html').evaluate(n=>n.classList.contains('chat-focus'))));
  await page.setViewportSize({width:1440,height:1000});await show(page,'bailong');
  const normalTitle=await page.locator('#chat-focus-slot .agent-session-chip').boundingBox(),normalTools=await page.locator('#chat-focus-slot .agent-toolbar').boundingBox();
  assert(normalTitle.x+normalTitle.width<=normalTools.x,'normal-mode title must stay to the left of the action buttons');
  assert.equal(await page.locator('#chat-focus-slot .agent-session-chip').evaluate(n=>getComputedStyle(n).fontSize),'14px');
  await page.locator('#agent-input-bailong').fill('即时刷新验证');
  await page.locator('#bailong [data-send]').click();
  await page.locator('#bailong .agent-text').filter({hasText:'即时刷新验证'}).waitFor({timeout:2500});
  await page.locator('#agent-input-bailong').fill('保留我的草稿');
  await page.locator('#bailong .agent-card-buttons button').filter({hasText:'允许'}).click();
  await page.waitForFunction(()=>document.querySelector('#bailong [data-send]').getAttribute('aria-busy')==='false');
  assert.equal(sends.at(-1).text,'允许');assert.equal(await page.locator('#agent-input-bailong').inputValue(),'保留我的草稿');
  await page.reload();await page.locator('#bailong .agent-msg').first().waitFor();
  assert.equal(await page.locator('#agent-input-bailong').inputValue(),'保留我的草稿');
  failSend=true;await page.locator('#bailong [data-send]').click();
  await page.locator('#bailong .agent-error').filter({hasText:'演示发送失败'}).waitFor();
  assert.equal(await page.locator('#agent-input-bailong').inputValue(),'保留我的草稿');
  await page.locator('#bailong [data-file]').setInputFiles(path.join(staticRoot,'brand.png'));
  await page.locator('#bailong .agent-attachment img').waitFor();
  await page.waitForFunction(()=>!document.querySelector('#bailong [data-send]').disabled);
  failSend=true;await page.locator('#bailong [data-send]').click();
  await page.locator('#bailong .agent-error').filter({hasText:'演示发送失败'}).waitFor();
  assert.equal(await page.locator('#bailong .agent-attachment').count(),1);
  assert.equal(await page.locator('#agent-input-bailong').inputValue(),'保留我的草稿');
  await page.locator('#bailong [data-send]').click();
  await page.waitForFunction(()=>document.querySelector('#bailong [data-send]').getAttribute('aria-busy')==='false');
  assert.equal(sends.at(-1).imageCount,1);
  assert.equal(await page.locator('#bailong .agent-attachment').count(),0);
  await page.locator('#bailong .agent-images img').first().waitFor();
  await page.locator('#agent-input-bailong').fill('保留我的草稿');
  await show(page,'daxiaojie');assert.equal(await page.locator('#agent-input-daxiaojie').inputValue(),'');
  const target=page.locator('#daxiaojie .agent-session').filter({hasText:'上一段讨论'});
  assert.equal(await target.locator('.agent-session-name').getAttribute('title'),'上一段讨论');
  page.once('dialog',dialog=>dialog.dismiss());await target.locator('.agent-session-delete').click();
  assert.equal(deletes.length,0);assert(await target.count());
  page.once('dialog',dialog=>dialog.accept());await target.locator('.agent-session-delete').click();
  await target.waitFor({state:'detached'});
  assert.deepEqual(deletes,[{id:'daxiaojie',session_id:'s1',agent_session_id:'demo-session'}]);
  assert.equal(await page.locator('#daxiaojie .agent-session').count(),1);
  await page.reload();await page.locator('#daxiaojie .agent-session').waitFor();
  assert.equal(await page.locator('#daxiaojie .agent-session').filter({hasText:'上一段讨论'}).count(),0);

  await page.close();assert.deepEqual(errors,[]);
  console.log(JSON.stringify({layouts:reports,iconControlsWithHoverLabels:true,horizontalAssistantAvatars:true,fullScreenToggleTopRight:true,fullScreenNoTopStrip:true,fullScreenSideControls:true,fullScreenEscapeAndSessions:true,mobileReplyFullWidth:true,mobileAvatarAboveBody:true,mobileCardFullWidth:true,feishuAvatars:true,permissionButton:true,immediateRefresh:true,draftPersistence:true,failedSendPreservesDraft:true,imageUploadAndRetry:true,singleSessionDelete:true,deleteCancel:true,deletePersistsReload:true,pageErrors:errors,realRequests:0}));
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
