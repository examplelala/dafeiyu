/* Real HTTP, real Mermaid/ECharts and real browser; all records are temporary. */
const fs=require('fs'),path=require('path'),assert=require('assert'),os=require('os'),{spawn}=require('child_process');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const root=path.resolve(__dirname,'..'),base=fs.mkdtempSync(path.join(os.tmpdir(),'dafeiyu-visual-ui-'));
const server=spawn('python3',[path.join(__dirname,'artifact_ui_server.py'),'--base',base],{stdio:['ignore','pipe','pipe']});
let stderr='';server.stderr.on('data',s=>stderr+=s);
const ready=new Promise((resolve,reject)=>{let s='';server.stdout.on('data',b=>{s+=b;try{resolve(JSON.parse(s.split('\n')[0]));}catch{}});server.on('exit',c=>reject(Error('fixture exit '+c+' '+stderr.slice(-600))));});
const chart={type:'bar',title:'每月完成事项',unit:'项',data_status:'example',labels:['九月','十月','十一月'],series:[{name:'数量',values:[12,0,null]}],sources:[{label:'独立测试数据'}]};
const fence=(lang,s)=>'```'+lang+'\n'+s+'\n```';
(async()=>{
 const fixture=await ready,origin='http://127.0.0.1:'+fixture.port,errors=[];
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{}),args:['--no-sandbox']});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1050}});page.on('pageerror',e=>errors.push(e.message));
  await page.context().grantPermissions(['clipboard-read','clipboard-write'],{origin});
  await page.addInitScript(()=>{
   window.testStreams=[];window.EventSource=class{constructor(url){this.url=url;this.handlers={};window.testStreams.push(this);}addEventListener(n,f){this.handlers[n]=f;}close(){}emit(type,payload,id){this.handlers[type]?.({data:JSON.stringify(payload),lastEventId:String(id)});}};
  });
  const content='先看地点。\n\n'+fixture.map.markdown+'\n\n然后看统计。\n\n'+fence('dafeiyu-chart',JSON.stringify(chart))+'\n\n处理流程如下。\n\n'+fence('mermaid','flowchart LR\n A[查询] --> B[展示] --> C[分析]')+'\n\n以上是示例。';
  const footerCard={id:'footer-card',sender:'bot',type:'card',card:{title:'',buttons:[],markdown:'卡片回复正文。\n\n---\n\n*模型 · 高 · 示例用时  \n上下文余量 · 示例项目  \nF:\\example*'}};
  const rows=[{id:'mixed',sender:'bot',type:'text',text:content},fixture.linked_card,footerCard];
  const historyIds={codex:'a'.repeat(32),claude:'b'.repeat(32),fish:'c'.repeat(32)};
  await page.route(origin+'/api/**',route=>{
   const p=new URL(route.request().url()).pathname,json=v=>route.fulfill({contentType:'application/json',body:JSON.stringify(v)});
   if(p.startsWith('/api/chat-artifacts/'))return route.continue();
   if(p==='/api/agents')return json({agents:[{id:'bailong',name:'白龙'},{id:'daxiaojie',name:'大小姐'}]});
   if(p==='/api/manager/credits')return json({status:'ready',balance:1234,accounts:2,realms:{cn:{status:'ready',balance:1000,accounts:1,updated_at:Date.now()/1000},global:{status:'ready',balance:234,accounts:1,updated_at:Date.now()/1000}},refreshing:false});
      if(p==='/api/state')return json({settings:{},items:[],reminders:[],runs:[],work_tasks:[],work_runs:[],notifications:[],task_schedules:[],progress_events:[],sync_jobs:[],auto:{tasks:[],turns:[]},task_view:{definitions:[],executions:[],execution_count:0},model_policy:{options:[],cooldowns:[]},tunnel:{status:'disabled'}});
   if(p==='/api/links')return json({checks:[]});
   if(p==='/api/fish/state')return json({memory:{name:'小鱼'},preferences:{},events:[],pet:{ready:true}});
   if(p==='/api/fish/history')return json({messages:[{role:'assistant',content:fence('mermaid','flowchart LR\nA-->B')+'\n'+fence('dafeiyu-chart',JSON.stringify(chart))}]});
   if(p.startsWith('/api/history/')){
    const module=p.includes('/claude/')?'claude':'codex',fish=p.endsWith(historyIds.fish),actor=fish?'小鱼':module==='claude'?'大小姐':'白龙';
    const item={id:fish?historyIds.fish:historyIds[module],module,title:'展示历史',project:'test',cwd:'/tmp/test',actors:[actor],environments:['wsl'],message_count:2,updated_at:'2026-11-19T12:00:00Z'};
    const common={sources:[],coverage_note:'测试数据',indexing:false};
    if(p.endsWith('/sessions'))return json({...common,sessions:[item],total:1,actors:[actor],projects:['test']});
    return json({...common,...item,locations:[],has_older:false,older_offset:2,messages:[{event_id:'u1',role:'user',kind:'text',text:'解释一下',at:'2026-11-19T12:00:00Z'},{event_id:'a1',role:'assistant',kind:'text',text:content,at:'2026-11-19T12:00:01Z'}]});
   }
   if(p.endsWith('/avatar'))return route.fulfill({contentType:'image/png',body:fs.readFileSync(path.join(root,'static/brand.png'))});
   if(p.endsWith('/state'))return json({available:true,sessions:[{id:'s1',active:true,name:'展示测试'}],active:'s1'});
   if(p.endsWith('/messages'))return json({messages:rows,cursor:0});
   throw Error('Unexpected fixture API '+p);
  });
  assert.equal((await page.request.get(origin+'/visual-preview/chart',{maxRedirects:0})).status(),303);
  await page.goto(origin+'/login');await page.locator('input[name=password]').fill('fixture-password');
  await Promise.all([page.waitForURL(origin+'/'),page.locator('form button').click()]);
  await page.goto(origin+'/?view=fish');assert.equal(await page.locator('#fish .chat-visual').count(),0);
  await page.locator('#fish .chat-copy').click();assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),fence('mermaid','flowchart LR\nA-->B')+'\n'+fence('dafeiyu-chart',JSON.stringify(chart)));
  assert.equal(await page.locator('#fish .chat-copy').evaluate(n=>!!n.closest('.message-body')),true,'fish copy belongs inside its reply bubble');
  const report=[];
  for(const actor of ['bailong','daxiaojie']){
   await page.goto(origin+'/?view='+actor);
   const linked=page.locator('#'+actor+' [data-message-id=linked-chart-card] .artifact-frame');await linked.scrollIntoViewIfNeeded();
   const linkedFrame=linked.contentFrame();await linkedFrame.locator('canvas').waitFor();
   assert.equal(await linkedFrame.locator('.visual-head strong:visible').count(),0,'registered chart keeps its outer title only');
   assert.deepEqual(await linkedFrame.locator('.visual-stage').evaluate(e=>echarts.getInstanceByDom(e).getOption().series[0].data),[12,0,null]);
   const message=page.locator('#'+actor+' [data-message-id=mixed]');await message.waitFor();
   await message.locator('.chat-copy').click();assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),content);
   assert.equal(await message.locator('.chat-message-actions').evaluate(n=>n.parentElement.lastElementChild===n),true);
   assert.equal(await message.locator('.chat-copy').evaluate(n=>!!n.closest('.agent-text')),true,'copy belongs inside the text bubble');
   const linkedMessage=page.locator('#'+actor+' [data-message-id=linked-chart-card]');assert.equal(await linkedMessage.locator('.chat-copy').evaluate(n=>!!n.closest('.agent-card')),true,'card copy belongs inside its card');
   const cardReply=page.locator('#'+actor+' [data-message-id=footer-card]');
   assert.equal(await cardReply.locator('.chat-copy').evaluate(n=>!!n.closest('.agent-card-body .chat-copy-tail')),true,'Feishu card replies use the compact paragraph footer');
   await cardReply.locator('.chat-copy').click();assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),footerCard.card.markdown);
   const map=message.locator('.artifact-frame');await map.waitFor();const mf=map.contentFrame();await mf.locator('.place').first().waitFor();
   await mf.locator('.place').nth(1).click();const selected=await mf.locator('#selected-name').textContent();
   await map.evaluate(e=>e.dataset.identity='kept');const mapWindow=await mf.locator('body').evaluate(()=>{window.identity='kept';return true;});assert(mapWindow);
   const chartBox=message.locator('.chat-visual[data-visual-kind=chart]');await chartBox.scrollIntoViewIfNeeded();const cf=chartBox.locator('iframe').contentFrame();await cf.locator('canvas').waitFor();
   assert.deepEqual(await cf.locator('.visual-stage').evaluate(e=>echarts.getInstanceByDom(e).getOption().series[0].data),[12,0,null]);
   await cf.locator('summary').click();assert((await cf.locator('table').textContent()).includes('暂无数据'));
   const png=page.waitForEvent('download');await cf.getByRole('button',{name:'下载 PNG',exact:true}).click();assert((await png).suggestedFilename().endsWith('.png'));
   const diagramBox=message.locator('.chat-visual[data-visual-kind=diagram]');await diagramBox.scrollIntoViewIfNeeded();const df=diagramBox.locator('iframe').contentFrame();await df.locator('.visual-stage>svg').waitFor({timeout:30000});
   assert.equal(await df.locator('.visual-head strong:visible').count(),1,'inline code diagrams keep their own title');
   assert((await df.locator('.visual-stage>svg').textContent()).includes('查询'));
   assert.equal(await df.locator('foreignObject').count(),0);
   const svg=page.waitForEvent('download');await df.getByRole('button',{name:'下载 SVG'}).click();assert((await svg).suggestedFilename().endsWith('.svg'));
   await page.evaluate(({actor,content})=>{const s=window.testStreams.findLast(s=>s.url.includes('/'+actor+'/'));s.emit('message',{message:{id:'mixed',sender:'bot',type:'text',text:content+'\n\n补充结论。'}},1);},{actor,content});
   await message.getByText('补充结论。',{exact:false}).first().waitFor();
   await message.locator('.chat-copy').click();assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),content+'\n\n补充结论。');
   assert.equal(await map.getAttribute('data-identity'),'kept');assert.equal(await mf.locator('body').evaluate(()=>window.identity),'kept');assert.equal(await mf.locator('#selected-name').textContent(),selected);
   await chartBox.locator('.visual-frame-actions button').click();await page.locator('.visual-dialog[open]').waitFor();const large=page.locator('.visual-dialog iframe').contentFrame();await large.locator('canvas').waitFor();await page.locator('.visual-close').click();
   for(const width of [1440,390]){
    await page.setViewportSize({width,height:width===390?844:1050});await chartBox.scrollIntoViewIfNeeded();
    await cf.locator('canvas').waitFor();assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert(await cf.locator('body').evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    const out=path.join(root,'worker-state','chat-visuals-ui');fs.mkdirSync(out,{recursive:true});await page.screenshot({path:path.join(out,actor+'-'+width+'.png')});
   }
   report.push(actor);
  }
  // Token-based parsing: examples and incomplete fences stay inert; invalid charts fail locally.
  const checks=await page.evaluate(chart=>{
   const wrap=document.createElement('div');document.body.append(wrap);
   const code='````text\n```mermaid\nflowchart LR\nA-->B\n```\n````';wrap.append(ChatMarkdown.render(code));const inert=wrap.querySelectorAll('.chat-visual').length===0;
   wrap.append(ChatMarkdown.render('```mermaid\nflowchart LR\nA-->B',{complete:false}));const pending=wrap.textContent.includes('图表生成中');
   const bad=ChatVisuals.validateChart;let rejected=0;for(const d of [{...chart,formatter:'alert(1)'},{...chart,series:[{values:[true,1,2]}]}])try{bad(d);}catch{rejected++;}
   wrap.remove();return {inert,pending,rejected};
  },chart);assert.deepEqual(checks,{inert:true,pending:true,rejected:2});
  // Real rendering for every promised first-release chart and diagram family.
  await page.goto(origin+'/?view=bailong');
  for(const [type,flags] of [['bar',{horizontal:true}],['bar',{stacked:true}],['line',{}],['line',{area:true,stacked:true}],['pie',{}],['donut',{}]]){
   const data={...chart,type,...flags};await page.evaluate(data=>{document.getElementById('visual-case')?.remove();const box=ChatVisuals.create('chart',data);box.id='visual-case';document.body.append(box);},data);
   const f=page.locator('#visual-case iframe').contentFrame();await f.locator('canvas').waitFor();assert.equal(await f.locator('.visual-status:not([hidden])').count(),0);
  }
  for(const source of ['sequenceDiagram\n A->>B: 请求\n B-->>A: 回复','classDiagram\n Animal <|-- Duck','stateDiagram-v2\n [*] --> 开始\n 开始 --> 完成','mindmap\n root((主题))\n  分支']){
   await page.evaluate(source=>{document.getElementById('visual-case')?.remove();const box=ChatVisuals.create('diagram',source);box.id='visual-case';document.body.append(box);},source);
   const f=page.locator('#visual-case iframe').contentFrame();await f.locator('.visual-stage>svg').waitFor({timeout:30000});
  }
  for(const module of ['codex','claude']){
   await page.goto(origin+'/?view='+module+'&conversation='+historyIds[module]);const body=page.locator('[data-history-module='+module+'] .history-message.assistant');await body.waitFor();
   const frame=body.locator('.chat-visual[data-visual-kind=chart] iframe');await frame.scrollIntoViewIfNeeded();await frame.contentFrame().locator('canvas').waitFor();
   assert.equal(await body.locator('.artifact-card').count(),1);
   await body.locator('.chat-copy').click();assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),content);
  }
  await page.goto(origin+'/?view=codex&conversation='+historyIds.fish);await page.locator('[data-history-module=codex] .history-message.assistant').waitFor();assert.equal(await page.locator('[data-history-module=codex] .chat-visual').count(),0);
  for(const kind of ['chart','diagram']){
   const unauth=await browser.newContext();const r=await unauth.request.get(origin+fixture[kind].path,{maxRedirects:0});assert.equal(r.status(),303);await unauth.close();
   await page.goto(origin+fixture[kind].path);const frame=page.locator('iframe').contentFrame();await frame.locator(kind==='chart'?'canvas':'.visual-stage>svg').waitFor({timeout:30000});
   assert.equal(await page.locator('h1:visible').count(),1);assert.equal(await frame.locator('.visual-head strong:visible').count(),0,'standalone wrapper supplies the only visible title');
   assert(await frame.locator('body').evaluate(()=>{try{parent.document.body;return false;}catch{return true;}}));
  }
  // Long persisted diagrams: real zoom, drag, focus-gated wheel and usable modal height.
  await page.setViewportSize({width:1440,height:1050});
  rows.push({id:'long-diagram',sender:'bot',type:'text',text:fixture.long_diagram.markdown});
  await page.goto(origin+'/?view=bailong');
  const longMessage=page.locator('#bailong [data-message-id=long-diagram]'),card=longMessage.locator('.artifact-card');await card.locator('button',{hasText:'展开查看'}).click();
  const expanded=page.locator('.artifact-dialog iframe').contentFrame(),stage=expanded.locator('.diagram-viewport');await stage.locator('svg').waitFor();
  assert.equal(await expanded.locator('.visual-head').count(),0,'diagram actions merge with zoom controls under the outer title');
  assert.equal(await expanded.locator('.diagram-tools').getByRole('button',{name:'下载 SVG'}).count(),1);
  const zoom=()=>stage.evaluate(n=>Number(n.dataset.zoom));
  assert(await zoom()<1);assert((await stage.boundingBox()).height>600);
  await expanded.getByRole('button',{name:'恢复原始比例'}).click();assert.equal(await zoom(),1);
  assert((await stage.locator('svg').boundingBox()).height>600,'native SVG must escape the old 600px cap');
  const transform=()=>stage.locator('svg').evaluate(n=>n.style.transform);
  const beforeDrag=await transform(),rect=await stage.boundingBox(),cx=rect.x+rect.width/2,cy=rect.y+rect.height/2;
  await page.mouse.move(cx,cy);await page.mouse.down();await page.mouse.move(cx,cy-100,{steps:6});await page.mouse.up();assert.notEqual(await transform(),beforeDrag);
  await expanded.getByRole('button',{name:'放大图示'}).click();assert(await zoom()>1);
  await expanded.getByRole('button',{name:'缩小图示'}).click();assert.equal(await zoom(),1);
  await expanded.getByRole('button',{name:'适应窗口',exact:true}).click();const fitted=await zoom();
  await expanded.getByRole('button',{name:'适应窗口',exact:true}).focus();await page.mouse.move(cx,cy);await page.mouse.wheel(0,-100);await page.waitForTimeout(100);assert.equal(await zoom(),fitted,'ordinary scrolling must not zoom an unfocused diagram');
  await stage.focus();await page.mouse.wheel(0,-100);await page.waitForTimeout(100);assert(await zoom()>fitted);
  await stage.press('0');assert(Math.abs(await zoom()-fitted)<.001);await stage.press('1');assert.equal(await zoom(),1);
  const svgDownload=page.waitForEvent('download');await expanded.getByRole('button',{name:'下载 SVG'}).click();
  const stream=await (await svgDownload).createReadStream(),chunks=[];for await(const chunk of stream)chunks.push(chunk);
  const rootStyle=await expanded.locator('body').evaluate(text=>new DOMParser().parseFromString(text,'image/svg+xml').documentElement.getAttribute('style'),Buffer.concat(chunks).toString());assert(!/translate|scale\(/.test(rootStyle),'download must retain the untransformed diagram');
  await page.locator('.artifact-dialog-head button').click();
  await card.locator('iframe').contentFrame().locator('.diagram-viewport').waitFor();
  const capture=path.join(root,'worker-state','chat-visuals-ui');fs.mkdirSync(capture,{recursive:true});await card.screenshot({path:path.join(capture,'diagram-single-title.png')});
  await longMessage.locator('.chat-copy').scrollIntoViewIfNeeded();await page.screenshot({path:path.join(capture,'copy-inside-bubble.png')});
  // Clipboard API rejection falls back to selection; total failure is visible and retryable.
  await page.evaluate(()=>{
   Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async()=>{throw Error('fixture denied');}}});
   window.savedExec=document.execCommand.bind(document);window.copyFallbacks=0;
   document.execCommand=command=>{if(command==='copy')window.copyFallbacks++;return window.savedExec(command);};
  });
  const fallback=longMessage.locator('.chat-copy');await fallback.click();await fallback.filter({hasText:'已复制'}).waitFor();assert.equal(await page.evaluate(()=>window.copyFallbacks),1);
  assert.equal(await page.evaluate(()=>document.querySelectorAll('textarea[aria-label="待复制的回复"]').length),0);
  await page.evaluate(()=>{document.execCommand=()=>false;});await fallback.click();await longMessage.locator('[role=status]').filter({hasText:'复制未成功'}).waitFor();assert(await fallback.isEnabled());
  await page.evaluate(()=>{delete navigator.clipboard;document.execCommand=window.savedExec;});await fallback.click();await fallback.filter({hasText:'已复制'}).waitFor();
  // Real Chromium touch events inside the sandboxed viewer, with a mobile viewport.
  const mobile=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,storageState:await page.context().storageState()});
  try{
   const phone=await mobile.newPage();phone.on('pageerror',e=>errors.push(e.message));await phone.goto(origin+fixture.long_diagram.path);
   const mf=phone.locator('iframe').contentFrame(),ms=mf.locator('.diagram-viewport');await ms.locator('svg').waitFor();
   const mz=()=>ms.evaluate(n=>Number(n.dataset.zoom)),initial=await mz(),r=await ms.boundingBox(),mx=r.x+r.width/2,my=r.y+r.height/2;
   assert(r.height>450);assert.equal(await mf.getByRole('button',{name:'放大图示'}).evaluate(n=>n.getBoundingClientRect().height>=44),true);
   const session=await mobile.newCDPSession(phone),points=d=>[{x:mx-d,y:my,id:1},{x:mx+d,y:my,id:2}];
   await session.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:points(25)});
   for(const distance of [35,45,60])await session.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:points(distance)});
   await session.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});assert(await mz()>initial*1.5,'two fingers must zoom the actual SVG');
   await mf.getByRole('button',{name:'恢复原始比例'}).click();const before=await ms.locator('svg').evaluate(n=>n.style.transform);
   await session.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:mx,y:my,id:1}]});
   for(const offset of [15,35,75])await session.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:mx,y:my-offset,id:1}]});
   await session.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});assert.notEqual(await ms.locator('svg').evaluate(n=>n.style.transform),before,'one finger must pan a zoomed diagram');
   assert(await phone.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  }finally{await mobile.close();}
  assert.deepEqual(errors,[]);console.log(JSON.stringify({actors:report,realCharts:true,realDiagrams:true,mapPreserved:true,downloads:true,mobile:true,persistence:true,sandbox:true,copyOriginal:true,copyFallback:true,copyFailureAndRetry:true,longDiagramZoomAndPan:true,mobilePinchAndPan:true,checks,pageErrors:errors}));
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>{server.kill();fs.rmSync(base,{recursive:true,force:true});});
