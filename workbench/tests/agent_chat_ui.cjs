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
 id:id+'permission',time:'11-08 22:21',sender:'bot',type:'card',card:{title:'权限请求',color:'orange',markdown:'请核对这项演示操作。',
 buttons:[{label:'允许',replyable:true},{label:'拒绝',replyable:true}]}})]));
const sends=[],deletes=[],errors=[];let failSend=false;
const sessionRows=Object.fromEntries(agents.map(a=>[a.id,[{id:'s2',active:true,name:'当前会话'},{id:'s1',active:false,name:'上一段讨论',agent_session_id:'demo-session'}]]));
async function intercept(page){
 page.on('pageerror',error=>errors.push(error.message));
 await page.route('**/*',async route=>{
  const request=route.request(),url=new URL(request.url()),p=decodeURIComponent(url.pathname);
  assert.equal(url.origin,origin,'unexpected external request');
  const json=(data,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(data)});
  if(p==='/api/state')return json(state);
  if(p==='/api/agents')return json({agents});
  if(/^\/api\/agents\/(bailong|daxiaojie)\/avatar$/.test(p))return route.fulfill({status:200,contentType:'image/png',body:fs.readFileSync(path.join(staticRoot,'brand.png'))});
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
   const text=request.postDataJSON().text;sends.push({id,text});
   rows[id].push({id:id+'sent'+sends.length,sender:'user',type:'text',text});
   return json({sent:true,message:rows[id].at(-1)});
  }
  if(p.startsWith('/api/'))throw Error('Unexpected API: '+p);
  const file=path.join(staticRoot,p==='/'||p==='/fish'?'index.html':p.slice(1));
  if(!fs.existsSync(file))return route.fulfill({status:404,body:''});
  const types={'.html':'text/html','.js':'application/javascript','.css':'text/css','.png':'image/png','.svg':'image/svg+xml'};
  let body=fs.readFileSync(file);if(file.endsWith('.html'))body=body.toString().replaceAll('{{TOKEN}}','fixture-token');
  return route.fulfill({status:200,contentType:types[path.extname(file)]||'application/octet-stream',body,
   headers:{'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'"}});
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
(async()=>{
 fs.mkdirSync(output,{recursive:true});
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
 try{
  const reports=[];
  for(const [width,height] of [[1440,1000],[1024,768],[390,844],[390,500],[844,390]]){
   const page=await browser.newPage({viewport:{width,height},...(width<600?{isMobile:true,hasTouch:true}:{})});
   await intercept(page);await page.goto(origin+'/fish');
   await page.locator('[data-agent-nav]').first().waitFor();
   await page.locator('#fish .message').first().waitFor();
   const baseline=await geometry(page,'fish');
   for(const {id} of agents){
    await show(page,id);const actual=await geometry(page,id);
    await page.waitForFunction(id=>document.querySelector('#'+id+' .agent-avatar img')?.naturalWidth>0,id);
    assert(await page.locator('[data-view='+id+'] .agent-nav-avatar img').count());
    assert(await page.locator('#'+id+' .agent-message-avatar img').count());
    for(const key of ['x','y','width','height','inputY','inputHeight'])assert(Math.abs(actual[key]-baseline[key])<2,`${width}x${height} ${id} ${key}: ${actual[key]} vs ${baseline[key]}`);
    assert(actual.bottom<=height,`${id} composer below viewport`);assert(actual.scrollable);assert(!actual.overflow);
    if(width<=900){
     assert(!(await page.locator('#'+id+' .agent-aside').isVisible()));
     await page.locator('#'+id+' [data-sessions-toggle]').click();
     assert(await page.locator('#'+id+' .agent-aside').isVisible());
     const expanded=await geometry(page,id);
     assert.equal(expanded.y+expanded.scrollY,actual.y+actual.scrollY);
     await page.locator('#'+id+' [data-sessions-toggle]').click();
    }
   }
   await page.screenshot({path:path.join(output,`chat-${width}x${height}.png`),animations:'disabled'});
   reports.push({width,height,aligned:true,composerVisible:true});await page.close();
  }
  const page=await browser.newPage({viewport:{width:1440,height:1000}});await intercept(page);
  await page.goto(origin+'/?view=bailong');await page.locator('#bailong .agent-msg').first().waitFor();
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
  console.log(JSON.stringify({layouts:reports,feishuAvatars:true,permissionButton:true,immediateRefresh:true,draftPersistence:true,failedSendPreservesDraft:true,singleSessionDelete:true,deleteCancel:true,deletePersistsReload:true,pageErrors:errors,realRequests:0}));
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
