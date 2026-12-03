/* Real HTTP + browser sandbox; production APIs/messages are never called. */
const fs=require('fs'),path=require('path'),assert=require('assert'),os=require('os'),{spawn}=require('child_process');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const root=path.resolve(__dirname,'..'),live=process.env.DAFEIYU_MAP_LIVE==='1';
const output=path.join(root,'worker-state','chat-artifacts-ui');fs.mkdirSync(output,{recursive:true});
const base=fs.mkdtempSync(path.join(os.tmpdir(),'dafeiyu-artifact-ui-'));
const server=spawn(process.env.PYTHON||'python3',[path.join(__dirname,'artifact_ui_server.py'),'--base',base,...(live?['--live']:[])],{stdio:['ignore','pipe','pipe']});
let stderr='';server.stderr.on('data',s=>stderr+=s);
const ready=new Promise((resolve,reject)=>{let buffer='';server.stdout.on('data',s=>{buffer+=s;const line=buffer.split('\n')[0];try{resolve(JSON.parse(line));}catch{}});server.on('exit',code=>reject(Error('Fixture exited '+code+' '+stderr.slice(-500))));});
const mockLoader=`window.AMapLoader={load:async()=>{class Map{constructor(id){window.AMap.DomUtil.watchSize();window.testMap=this;window.testMapCreateCount=(window.testMapCreateCount||0)+1;this.zoom=13;this.center=[];this.overlays=[];document.getElementById(id).textContent='地图交互测试';}add(items){this.overlays.push(...items);}remove(items){this.overlays=this.overlays.filter(item=>!items.includes(item));}destroy(){throw Object.assign(Error('sandbox resize monitor'),{name:'SecurityError'});}addControl(){}on(){}setFitView(overlays){this.fitted=true;this.fitOverlays=overlays;}setCenter(c){this.center=c;}setZoomAndCenter(z,c){this.zoom=z;this.center=c;}getZoom(){return this.zoom;}}class Marker{constructor(o){this.o=o;this.handlers={};}getContent(){return this.o.content;}setzIndex(){}on(n,f){this.handlers[n]=f;}show(){this.visible=true;}hide(){this.visible=false;}}class Polyline{constructor(o){this.o=o;}}class Circle{}window.AMap={DomUtil:{watchSize(){throw Error('Unsafe iframe size monitor used');},watchSize2(){}},Map,Marker,Polyline,Circle,Scale:class{},Pixel:class{}};return window.AMap;}};`;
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
  const agents=[{id:'daxiaojie',name:'大小姐'}];
  const state={settings:{enabled:false,model:'demo'},items:[],reminders:[],runs:[],work_tasks:[],work_runs:[],notifications:[],task_schedules:[],progress_events:[],sync_jobs:[],auto:{tasks:[],turns:[]},task_view:{definitions:[],executions:[],execution_count:0},model_policy:{options:[],cooldowns:[]},tunnel:{status:'disabled'}};
  await page.route(origin+'/api/**',async route=>{
   const p=new URL(route.request().url()).pathname,json=data=>route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
   if(p.startsWith('/api/chat-artifacts/'))return route.continue();
   if(p==='/api/agents')return json({agents});
   if(p==='/api/notifications')return json({notifications:[]});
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
   for(const id of ['daxiaojie']){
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
   await comparison.locator('.route-option').filter({hasText:'公交'}).click();
   assert.equal(await comparison.locator('#route-primary [data-metric=duration] strong').textContent(),'约 34 分钟');
   await comparison.locator('.route-option').filter({hasText:'步行'}).click();assert.equal(await comparison.locator('#route-primary [data-metric=duration] strong').textContent(),'约 43 分钟');
   await comparison.locator('.route-option').filter({hasText:'公交'}).click();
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
   await comparison.locator('.route-option').filter({hasText:'公交'}).click();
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
  for(const [width,height] of [[1440,980],[390,844]]){
   await page.setViewportSize({width,height});
   for(const [name,receipt] of Object.entries(fixture.positions)){
    await page.goto(origin+receipt.path);const frame=page.locator('iframe').contentFrame();
    await frame.locator('#map-placeholder').waitFor({state:'hidden',timeout:30000});
    assert.equal(await frame.locator('body').getAttribute('data-intent'),'position');
    assert.equal(await frame.locator('.route-option').count(),0);
    assert(await frame.locator('#routes-tab').isHidden());
    if(name==='unavailable'){
     assert(await frame.locator('#reference-card').isHidden());
     assert((await frame.locator('#location-note').textContent()).includes('定位'));
     const update=frame.locator('#location-note .location-update-link');assert(await update.isVisible());
     assert((await update.getAttribute('href')).endsWith('/location-update?device=phone'));
     assert.equal(await update.getAttribute('target'),'_blank');
     assert.equal(await frame.locator('.distance-card').count(),0);
    }else{
     assert(await frame.locator('#reference-card').isVisible());
     const label=await frame.locator('#reference-name').textContent();
     assert(label.includes(name==='pair'?'参照点 A':'模拟定位'));
     if(name==='multiple'){
      assert.equal(await frame.locator('.place').count(),3);
      await frame.locator('.place').nth(1).click();
     }
     assert((await frame.locator('.distance-card').textContent()).includes('直线距离'));
     assert((await frame.locator('.distance-value').textContent()).includes('约'));
     if(name!=='pair')assert((await frame.locator('#reference-meta').textContent()).includes('定位精度约 30 米'));
     if(!live){
      const fits=await frame.locator('body').evaluate(()=>({
       reference:window.testMap.fitOverlays.filter(o=>o instanceof AMap.Marker&&o.getContent().classList.contains('reference-marker')).length,
       roads:window.testMap.overlays.filter(o=>o instanceof AMap.Polyline).length,
       targets:window.testMap.fitOverlays.filter(o=>o instanceof AMap.Marker&&o.getContent().classList.contains('target-marker')).length}));
      assert.equal(fits.reference,1);assert.equal(fits.roads,0);assert.equal(fits.targets,name==='multiple'?3:1);
     }
    }
    assert(await frame.locator('body').evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.screenshot({path:path.join(output,'position-'+name+'-'+width+'.png'),fullPage:true});
   }
  }
  for(const [width,height] of [[1440,980],[390,844]]){
   await page.setViewportSize({width,height});
   for(const [kind,receipt] of Object.entries(fixture.driving_reference)){
    await page.goto(origin+receipt.path);const frame=page.locator('iframe').contentFrame();
    await frame.locator('#map-placeholder').waitFor({state:'hidden',timeout:30000});
    assert((await frame.locator('#route-endpoints').textContent()).startsWith('模拟起点 → '));
    assert.equal(await frame.locator('#route-primary [data-metric=duration] strong').textContent(),'模拟用时');
    if(kind==='unavailable')assert((await frame.locator('#route-note').textContent()).includes('未取得路线轨迹'));
    if(!live){
     const result=await frame.locator('body').evaluate(()=>({
      markers:window.testMap.fitOverlays.filter(o=>o instanceof AMap.Marker).map(o=>o.getContent().textContent).sort(),
      roads:window.testMap.overlays.filter(o=>o instanceof AMap.Polyline).length}));
     assert.deepEqual(result.markers,['终点','起点'].sort());
     assert.equal(result.roads,kind==='complete'?2:0);
    }
    assert(await frame.locator('body').evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
   }
  }
  for(const [width,height] of [[1440,980],[390,844]]){
   await page.setViewportSize({width,height});
   for(const [kind,receipt] of Object.entries(fixture.route_comparisons)){
    await page.goto(origin+receipt.path);const frame=page.locator('iframe').contentFrame();
    await frame.locator('#map-placeholder').waitFor({state:'hidden',timeout:30000});
    const modes=await frame.locator('.route-option').evaluateAll(nodes=>nodes.map(n=>n.dataset.mode));
    const svgSize=await frame.locator('#map').evaluate(map=>{
     const probe=document.createElementNS('http://www.w3.org/2000/svg','svg');probe.setAttribute('width','200');probe.setAttribute('height','120');map.append(probe);
     const box=probe.getBoundingClientRect();probe.remove();return {width:box.width,height:box.height};
    });
    assert.deepEqual(svgSize,{width:200,height:120},'icon styles must not shrink Amap vector surfaces');
    assert.deepEqual(modes,kind==='bus_missing'?['driving','walking']:kind==='fastest'?['driving','transit','walking']:['transit','driving','walking']);
    assert.equal(await frame.locator('.route-option[aria-pressed=true]').getAttribute('data-mode'),modes[0]);
    if(live){
     await page.waitForTimeout(700);
     assert(await frame.locator('#map').evaluate(map=>[...map.querySelectorAll('svg')].some(svg=>svg.querySelector('path')&&svg.getBoundingClientRect().width>100&&svg.getBoundingClientRect().height>100)),'real Amap route SVG must occupy the map surface');
    }
    if(kind==='bus_missing')assert((await frame.locator('#route-notice').textContent()).includes('公交暂未查询成功'));
    if(kind==='partial'){
     assert((await frame.locator('#route-geometry').textContent()).includes('缺失路段不连线'));
     if(!live){const roads=await frame.locator('body').evaluate(()=>window.testMap.overlays.filter(o=>o instanceof AMap.Polyline).map(o=>o.o.path));assert.equal(roads.length,4);assert(roads.every(path=>Math.abs(path[0][0]-path[path.length-1][0])<.1),'partial legs must never bridge the missing railway');}
    }
    for(const expected of modes){
     await frame.locator('.route-option[data-mode='+expected+']').click();
     assert.equal(await frame.locator('.route-option[aria-pressed=true]').getAttribute('data-mode'),expected);
     const link=new URL(await frame.locator('#amap-open').getAttribute('href'));
     assert.equal(link.searchParams.get('mode'),{driving:'car',transit:'bus',walking:'walk'}[expected]);
    }
    assert(await frame.locator('body').evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await frame.locator('.route-option').first().click();
    await page.waitForTimeout(live?700:50);
    await page.screenshot({path:path.join(output,'ranked-'+kind+'-'+width+'.png'),fullPage:true});
    await page.reload();await page.locator('iframe').contentFrame().locator('.route-option').first().waitFor();
    assert.equal(await page.locator('iframe').contentFrame().locator('.route-option[aria-pressed=true]').getAttribute('data-mode'),modes[0]);
   }
  }
  await page.goto(origin+'/artifacts/'+fixture.html.id);const html=page.locator('iframe').contentFrame();
  await html.locator('#counter').click();assert.equal(await html.locator('#counter').textContent(),'点击 1');assert.equal(await html.locator('#isolation').textContent(),'isolated');
  // Reload restores the durable page reference and data in the current chat view.
  await page.goto(origin+'/?view=daxiaojie');await page.locator('#daxiaojie .artifact-frame').first().waitFor();await page.reload();
  await page.locator('#daxiaojie .artifact-frame').first().contentFrame().locator('.place').first().waitFor();
  const content=await page.request.get(origin+'/artifacts/'+fixture.html.id+'/content');assert.equal(content.status(),200);
  const csp=content.headers()['content-security-policy'];assert(csp.includes('sandbox allow-scripts'));assert(!csp.includes('allow-same-origin'));
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({layouts:report,live,fourScenes:true,destinationAssociations:true,daySwitching:true,richPlaceDetails:true,touchTargets:true,activeTravelTime:true,photoZoom:true,mapZoom:true,amapDeepLinks:true,transportComparison:true,transitSteps:true,summaryPlansClearRoad:true,compactMapLayout:true,loginRequired:true,customHtmlInteractive:true,reloadRestores:true,pageErrors:errors,output}));
 }finally{await browser.close();server.kill();}
})().catch(error=>{server.kill();console.error(error);process.exitCode=1;});
