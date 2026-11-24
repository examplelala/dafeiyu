/* Real HTTP + browser sandbox; production APIs/messages are never called. */
const fs=require('fs'),path=require('path'),assert=require('assert'),os=require('os'),{spawn}=require('child_process');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const root=path.resolve(__dirname,'..'),live=process.env.DAFEIYU_MAP_LIVE==='1';
const output=path.join(root,'worker-state','chat-artifacts-ui');fs.mkdirSync(output,{recursive:true});
const base=fs.mkdtempSync(path.join(os.tmpdir(),'dafeiyu-artifact-ui-'));
const server=spawn('python3',[path.join(__dirname,'artifact_ui_server.py'),'--base',base,...(live?['--live']:[])],{stdio:['ignore','pipe','pipe']});
let stderr='';server.stderr.on('data',s=>stderr+=s);
const ready=new Promise((resolve,reject)=>{let buffer='';server.stdout.on('data',s=>{buffer+=s;const line=buffer.split('\n')[0];try{resolve(JSON.parse(line));}catch{}});server.on('exit',code=>reject(Error('Fixture exited '+code+' '+stderr.slice(-500))));});
const mockLoader=`window.AMapLoader={load:async()=>{class Map{constructor(id){window.testMap=this;window.testMapCreateCount=(window.testMapCreateCount||0)+1;this.zoom=13;this.center=[];this.overlays=[];document.getElementById(id).textContent='地图交互测试';}add(items){this.overlays.push(...items);}remove(items){this.overlays=this.overlays.filter(item=>!items.includes(item));}destroy(){throw Object.assign(Error('sandbox resize monitor'),{name:'SecurityError'});}addControl(){}on(){}setFitView(){this.fitted=true;}setCenter(c){this.center=c;}setZoomAndCenter(z,c){this.zoom=z;this.center=c;}getZoom(){return this.zoom;}}class Marker{constructor(o){this.o=o;this.handlers={};}getContent(){return this.o.content;}setzIndex(){}on(n,f){this.handlers[n]=f;}show(){this.visible=true;}hide(){this.visible=false;}}class Polyline{}class Circle{}window.AMap={Map,Marker,Polyline,Circle,Scale:class{},Pixel:class{}};return window.AMap;}};`;
(async()=>{
 const fixture=await ready,origin='http://127.0.0.1:'+fixture.port;
 // Mock a configured map in deterministic mode. No real API key is needed.
 if(!live)fs.writeFileSync(path.join(base,'map-config.json'),JSON.stringify({js_key:'test-key'}));
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{}),args:['--no-sandbox']});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1050}});const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.route('https://store.is.autonavi.com/showpic/fixture.jpg',route=>route.fulfill({contentType:'image/png',body:fs.readFileSync(path.join(root,'static/brand.png'))}));
  if(!live)await page.route('https://webapi.amap.com/loader.js',route=>route.fulfill({contentType:'application/javascript',body:mockLoader}));
  const unauth=await page.request.get(origin+'/api/chat-artifacts/'+fixture.map.id);assert.equal(unauth.status(),401);
  const agents=[{id:'bailong',name:'白龙'},{id:'daxiaojie',name:'大小姐'}];
  const state={settings:{enabled:false,model:'demo'},items:[],reminders:[],runs:[],work_tasks:[],work_runs:[],notifications:[],task_schedules:[],progress_events:[],sync_jobs:[],auto:{tasks:[],turns:[]},task_view:{definitions:[],executions:[],execution_count:0},model_policy:{options:[],cooldowns:[]},tunnel:{status:'disabled'}};
  await page.route(origin+'/api/**',async route=>{
   const p=new URL(route.request().url()).pathname,json=data=>route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
   if(p.startsWith('/api/chat-artifacts/'))return route.continue();
   if(p==='/api/agents')return json({agents});
   if(p==='/api/manager/credits')return json({status:'ready',balance:1234,accounts:2,realms:{cn:{status:'ready',balance:1000,accounts:1,updated_at:Date.now()/1000},global:{status:'ready',balance:234,accounts:1,updated_at:Date.now()/1000}},refreshing:false});
      if(p==='/api/state')return json(state);
   if(p==='/api/links')return json({checks:[]});
   if(p==='/api/fish/state')return json({memory:{name:'小鱼'},preferences:{},events:[],pet:{ready:true}});
   if(p==='/api/fish/history')return json({messages:[{role:'assistant',content:'为你整理了这些地点。\n\n'+fixture.map.markdown}]});
   if(p.endsWith('/avatar'))return route.fulfill({contentType:'image/png',body:fs.readFileSync(path.join(root,'static/brand.png'))});
   if(p.endsWith('/state'))return json({available:true,sessions:[{id:'s1',active:true,name:'地图展示测试'}],active:'s1'});
   if(p.endsWith('/messages'))return json({messages:[{id:'map-text',sender:'bot',type:'text',text:fixture.map.markdown},
    {id:'map-card',sender:'bot',type:'card',card:{title:'CC · 已完成',markdown:fixture.map.markdown}}],cursor:0});
   if(p.endsWith('/events'))return route.fulfill({contentType:'text/event-stream',body:'retry: 60000\n\n'});
   throw Error('Unexpected fixture API '+p);
  });
  await page.goto(origin+'/login');await page.locator('input[name=password]').fill('fixture-password');
  await Promise.all([page.waitForURL(origin+'/'),page.locator('form button').click()]);
  const report=[];
  for(const [width,height] of [[1440,1050],[390,844]]){
   await page.setViewportSize({width,height});
   for(const id of ['fish','bailong','daxiaojie']){
    await page.goto(origin+'/?view='+id);
    const card=page.locator('#'+id+' .artifact-card').first();await card.waitFor();await card.locator('iframe').waitFor();
    const frame=card.locator('iframe').contentFrame();await frame.locator('.place').first().waitFor();
    assert.equal(await frame.locator('.place').count(),3);
    if(width<620){await frame.locator('#map-expand').click();await page.locator('.artifact-dialog[open]').waitFor();const big=page.locator('.artifact-dialog iframe').contentFrame();await big.locator('body.map-only').waitFor();assert((await big.locator('.map-panel').boundingBox()).height>600);await page.locator('.artifact-dialog-head button').click();await page.locator('.artifact-dialog').waitFor({state:'detached'});}
    await frame.locator('.place').nth(1).click();assert.equal(await frame.locator('.place[aria-pressed=true]').count(),1);
    const second=await frame.locator('.place strong').nth(1).textContent();assert.equal(await frame.locator('#selected-name').textContent(),second);
    await frame.locator('#detail-back').click();
    await frame.locator('#search').fill(second);assert.equal(await frame.locator('.place:visible').count(),1);
    await frame.locator('#search').fill('');
    assert(await frame.locator('#selected-link').getAttribute('href').then(href=>href.startsWith('https://uri.amap.com/marker?')));
    const cookieBlocked=await frame.locator('body').evaluate(()=>{try{document.cookie;return false;}catch{return true;}});assert(cookieBlocked);
    const geometry=await page.evaluate(()=>({overflow:document.documentElement.scrollWidth>innerWidth}));assert(!geometry.overflow);
    await card.locator('button').filter({hasText:'展开查看'}).click();await page.locator('.artifact-dialog[open]').waitFor();
    const expanded=page.locator('.artifact-dialog iframe').contentFrame();await expanded.locator('.place').first().waitFor();
    if(live){await expanded.locator('#map .map-pin').first().waitFor({timeout:30000});await page.waitForTimeout(2500);}
    await page.waitForTimeout(200);await page.screenshot({path:path.join(output,(live?'live-':'')+id+'-'+width+'.png')});
    await page.keyboard.press('Escape');await page.locator('.artifact-dialog').waitFor({state:'detached'});
    report.push({chat:id,width,interactive:true,sandbox:true});
   }
  }
  for(const [width,height] of [[1440,980],[390,844]]){
   await page.setViewportSize({width,height});await page.goto(origin+fixture.comparison.path);
   const comparison=page.locator('iframe').contentFrame();await comparison.locator('.route-option').first().waitFor();
   assert.equal(await comparison.locator('.route-option').count(),5);
   if(width<620)for(const button of await comparison.locator('.route-option').all()){const box=await button.boundingBox();assert(box.height>=44&&box.width>=44);}
   await comparison.locator('#map-placeholder').waitFor({state:'hidden',timeout:30000});
   await comparison.locator('.route-option').nth(1).click();
   assert.equal(await comparison.locator('#route-primary [data-metric=duration] strong').textContent(),'约 34 分钟');
   await comparison.locator('.route-option').nth(3).click();assert.equal(await comparison.locator('#route-primary [data-metric=duration] strong').textContent(),'约 43 分钟');
   await comparison.locator('.route-option').nth(1).click();
   assert((await comparison.locator('#route-note').textContent()).includes('301路'));
   assert.equal(await comparison.locator('.route-step').count(),3);
   assert((await comparison.locator('.step-stations').textContent()).includes('西校门站 → 地铁红高路站'));
   assert.equal(await comparison.locator('#route-geometry').textContent(),'地图显示地点位置');
   if(!live)assert.equal(await comparison.locator('body').evaluate(()=>window.testMap.overlays.filter(o=>o instanceof AMap.Polyline).length),0,'switching to a summary-only plan must clear the old road');
   const geometry=await comparison.locator('.explorer').evaluate(el=>{
    const map=document.querySelector('.map-panel').getBoundingClientRect(),box=el.getBoundingClientRect();
    return {mapShare:map.width/box.width,mapHeight:map.height,heading:parseFloat(getComputedStyle(document.querySelector('h1')).fontSize),overflow:document.documentElement.scrollWidth>innerWidth};
   });
   assert(!geometry.overflow);assert(geometry.heading<=18);assert(geometry.mapHeight>=(width>620?300:200));
   if(width>600)assert(geometry.mapShare>=.7,JSON.stringify(geometry));
   await comparison.locator('.route-option').last().click();assert.equal(await comparison.locator('#route-note').textContent(),'参考值');
   await comparison.locator('.route-option').nth(1).click();
   await page.waitForTimeout(200);await page.screenshot({path:path.join(output,'comparison-'+width+'.png')});
   await comparison.locator('#places-tab').click();assert.equal(await comparison.locator('.place:visible').count(),3);
   await comparison.locator('#routes-tab').click();assert.equal(await comparison.locator('.route-option:visible').count(),5);
  }
  for(const [width,height] of [[1440,980],[390,844]]){
   await page.setViewportSize({width,height});
   for(const kind of ['place','explore','route','itinerary']){
    await page.goto(origin+fixture.scenes[kind].path);
    const scene=page.locator('iframe').contentFrame();await scene.locator('#map-placeholder').waitFor({state:'hidden',timeout:30000});
    assert.equal(await scene.locator('body').getAttribute('data-scene'),kind);
    if(kind==='place'){
     assert(await scene.locator('#point-detail').isVisible());assert(!(await scene.locator('#place-panel').isVisible()));
     assert((await scene.locator('#point-detail-body').textContent()).includes('09:00–18:00'));
     assert((await scene.locator('#point-detail-body').textContent()).includes('停车'));
     await scene.locator('#weather summary').click();assert((await scene.locator('#weather-body').textContent()).includes('风力'));
     await scene.locator('.point-photos img').waitFor();await scene.locator('.photo-thumb').click();await scene.locator('#photo-dialog[open]').waitFor();assert((await scene.locator('#photo-dialog').boundingBox()).height>600);assert(await scene.locator('#photo-large').isVisible());await scene.locator('#photo-close').click();
     await scene.locator('#map-expand').click();await scene.locator('#map-dialog[open]').waitFor();assert((await scene.locator('#large-map-stage').boundingBox()).height>500);await scene.locator('#map-close').click();await scene.locator('#map-placeholder').waitFor({state:'hidden'});
     if(!live){const before=await scene.locator('body').evaluate(()=>window.testMapCreateCount);await page.setViewportSize({width:width-20,height});await page.waitForTimeout(800);assert((await scene.locator('body').evaluate(()=>window.testMapCreateCount))>before);assert(!(await scene.locator('#map-placeholder').isVisible()));await page.setViewportSize({width,height});await page.waitForTimeout(800);}
    }
    if(kind==='explore'){
     assert((await scene.locator('#explore-context').textContent()).includes('1.5 km'));
     if(!live)assert.equal(await scene.locator('body').evaluate(()=>window.testMap.overlays.filter(o=>o instanceof AMap.Circle).length),1);
     await scene.locator('#sort').selectOption('rating');assert((await scene.locator('.place:visible').first().textContent()).includes('4.8'));
     await scene.locator('#sort').selectOption('distance');assert((await scene.locator('.place:visible').first().textContent()).includes('200 m'));
     await scene.locator('#compare-toggle').click();assert.equal(await scene.locator('.point-comparison-table tbody tr').count(),3);
     await scene.locator('.comparison-place').first().click();assert((await scene.locator('#point-detail-body').textContent()).includes('4.8'));
     await scene.locator('#detail-back').click();
    }
    if(kind==='route'){
     assert.equal(await scene.locator('.route-option:visible').count(),2);
     await scene.locator('#destination-select').selectOption('scene-3');assert.equal(await scene.locator('.route-option:visible').count(),1);
     const jump=new URL(await scene.locator('#amap-open').getAttribute('href'));assert.equal(jump.hostname,'uri.amap.com');assert.equal(jump.pathname,'/navigation');assert.equal(jump.searchParams.get('mode'),'walk');assert(jump.searchParams.get('to'));assert.equal(await scene.locator('#route-primary [data-metric=duration] strong').textContent(),'30 分钟');
     assert((await scene.locator('#route-endpoints').textContent()).includes('→'));
     if(!live)assert.deepEqual(await scene.locator('body').evaluate(()=>window.testMap.overlays.filter(o=>o instanceof AMap.Marker&&o.visible).map(o=>o.getContent().textContent).sort()),['终点','起点'].sort());
     assert.equal(await scene.locator('#route-endpoints img').count(),0);
    }
    if(kind==='itinerary'){
     assert.equal(await scene.locator('.day-stop').count(),2);await scene.locator('.leg-button').first().click();
     assert(await scene.locator('#route-panel').isVisible());await scene.locator('#itinerary-tab').click();
     await scene.locator('#day-tabs button').nth(1).click();assert.equal(await scene.locator('.day-stop').count(),1);
     if(!live){assert.equal(await scene.locator('body').evaluate(()=>window.testMap.overlays.filter(o=>o instanceof AMap.Polyline).length),0);assert.deepEqual(await scene.locator('body').evaluate(()=>window.testMap.overlays.filter(o=>o instanceof AMap.Marker&&o.visible).map(o=>o.getContent().textContent)),['1']);}
     await scene.locator('.stop-button').click();assert(await scene.locator('#point-detail').isVisible());
     await scene.locator('#detail-back').click();assert.equal(await scene.locator('.day-stop').count(),1);
    }
    assert(await scene.locator('body').evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.waitForTimeout(200);await page.screenshot({path:path.join(output,'scene-'+kind+'-'+width+'.png')});
   }
  }
  await page.goto(origin+'/artifacts/'+fixture.html.id);const html=page.locator('iframe').contentFrame();
  await html.locator('#counter').click();assert.equal(await html.locator('#counter').textContent(),'点击 1');assert.equal(await html.locator('#isolation').textContent(),'isolated');
  // Reload restores the durable page reference and data in all chat views.
  await page.goto(origin+'/?view=bailong');await page.locator('#bailong .artifact-frame').first().waitFor();await page.reload();
  await page.locator('#bailong .artifact-frame').first().contentFrame().locator('.place').first().waitFor();
  const content=await page.request.get(origin+'/artifacts/'+fixture.html.id+'/content');assert.equal(content.status(),200);
  const csp=content.headers()['content-security-policy'];assert(csp.includes('sandbox allow-scripts'));assert(!csp.includes('allow-same-origin'));
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({layouts:report,live,fourScenes:true,destinationAssociations:true,daySwitching:true,richPlaceDetails:true,touchTargets:true,activeTravelTime:true,photoZoom:true,mapZoom:true,amapDeepLinks:true,transportComparison:true,transitSteps:true,summaryPlansClearRoad:true,compactMapLayout:true,loginRequired:true,customHtmlInteractive:true,reloadRestores:true,pageErrors:errors,output}));
 }finally{await browser.close();server.kill();}
})().catch(error=>{server.kill();console.error(error);process.exitCode=1;});
