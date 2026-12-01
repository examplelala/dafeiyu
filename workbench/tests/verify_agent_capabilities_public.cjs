/* Read-only production acceptance. No chat messages or agent operations are sent. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
(async()=>{
 const base=path.resolve(__dirname,'..'),output=path.join(base,'worker-state/capabilities');fs.mkdirSync(output,{recursive:true});
 const domain=JSON.parse(fs.readFileSync(path.join(base,'public-access/config.json'),'utf8').replace(/^\uFEFF/,'')).hosts[0];
 const origin='https://'+domain,browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
 try{
  const context=await browser.newContext({viewport:{width:1440,height:1000}});
  const frameErrors=[];
  await context.exposeBinding('captureCapabilityTestError',(source,error)=>{
   let pathname='';try{pathname=new URL(source.frame.url()).pathname;}catch{}
   frameErrors.push({pathname,message:error.message});
  });
  await context.addInitScript(()=>window.addEventListener('error',event=>{
   window.captureCapabilityTestError({message:event.error?.message||event.message}).catch(()=>{});
  }));
  const page=await context.newPage(),errors=[],mutations=[];page.setDefaultTimeout(30000);page.on('pageerror',e=>errors.push(e.message));
  await page.goto(origin+'/?view=daxiaojie',{waitUntil:'domcontentloaded'});assert.equal(new URL(page.url()).pathname,'/login');
  assert.equal(await page.evaluate(async()=> (await fetch('/api/agents/daxiaojie/capabilities')).status),401);
  await page.locator('[name=password]').fill(fs.readFileSync(path.join(base,'remote-access.key'),'utf8').trim());
  await Promise.all([page.waitForURL(origin+'/'),page.locator('form button').click()]);
  await page.route('**/api/**',route=>{if(route.request().method()!=='GET'){mutations.push(new URL(route.request().url()).pathname);return route.abort();}return route.continue();});
  await page.goto(origin+'/?view=daxiaojie',{waitUntil:'domcontentloaded'});
  const button=page.getByRole('button',{name:'大小姐的能力',exact:true}),dialog=page.locator('#dax-capabilities-dialog');await button.waitFor();
  const checks=await page.evaluate(async()=>Promise.all(['/api/agents/daxiaojie/capabilities','/api/agents/daxiaojie/state','/api/agents/daxiaojie/messages','/api/history/claude/sessions?limit=1'].map(async p=>({path:p,status:(await fetch(p)).status}))));
  assert(checks.every(x=>x.status===200),JSON.stringify(checks));
  const windows=await page.evaluate(async()=> (await (await fetch('/api/local-windows')).json()).windows);
  const windowId=windows[0]?.id;
  if(process.env.CAPABILITY_ICONS_ONLY==='1'){
   const results=[];
   for(const view of ['main',...(windowId?['window']:[])]){
    if(view==='window'){await page.goto(origin+'/?view=local-windows&window='+windowId,{waitUntil:'domcontentloaded'});await page.locator('.lw-pane[data-window-id="'+windowId+'"]').waitFor();}
    for(const width of [1440,390]){
     await page.setViewportSize({width,height:900});await button.click();
     await page.waitForFunction(()=>{const images=[...document.querySelectorAll('#dax-capabilities-dialog .dax-capability-brand')];return images.length===5&&images.every(image=>image.complete&&image.naturalWidth>0);});
     const assets=await dialog.locator('.dax-capability-brand').evaluateAll(images=>images.map(image=>({id:image.parentElement.dataset.icon,local:image.src.startsWith('blob:'+location.origin+'/'),width:image.naturalWidth,height:image.naturalHeight})));
     assert(assets.every(asset=>asset.local));assert.equal(await dialog.locator('.dax-capability-tile svg').count(),5);
     await dialog.screenshot({path:path.join(output,'official-icons-'+view+'-'+width+'.png')});
     results.push({view,width,assets});await page.keyboard.press('Escape');
    }
   }
   const manager=await browser.newPage();assert.equal((await manager.goto('https://wbm.'+domain+'/',{waitUntil:'domcontentloaded',timeout:45000})).status(),200);
   assert.deepEqual(mutations,[]);
   const report={ownerLogin:true,checks,mainAndWindows:!!windowId,results,managerEntry:true,readOnly:true,observedPageErrorCount:errors.length};
   fs.writeFileSync(path.join(output,'official-icons-check.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report));return;
  }
  for(const view of ['main',...(windowId?['window']:[])]){
   if(view==='window'){await page.goto(origin+'/?view=local-windows&window='+windowId,{waitUntil:'domcontentloaded'});await page.locator('.lw-pane[data-window-id="'+windowId+'"]').waitFor();}
   for(const width of [1440,390,320]){
    await page.setViewportSize({width,height:1000});
    for(const fullscreen of [false,true]){
     await page.evaluate(on=>WorkbenchChatFocus.set(on),fullscreen);await button.click();
     const group=dialog.locator('[data-group=feishu]');await group.waitFor();
     assert.equal(await dialog.locator('.dax-capability-tile .dax-capability-icon').count(),10);
     await page.waitForFunction(()=>{const images=[...document.querySelectorAll('#dax-capabilities-dialog .dax-capability-brand')];return images.length===5&&images.every(image=>image.complete&&image.naturalWidth>0);});
     const grid=await dialog.locator('.dax-capabilities-grid').evaluate(n=>{const host=n.parentElement.getBoundingClientRect(),tiles=[...n.children].map(x=>x.getBoundingClientRect());return {columns:new Set(tiles.map(r=>Math.round(r.x))).size,allVisible:tiles.every(r=>r.top>=host.top&&r.bottom<=host.bottom)};});
     assert.equal(grid.columns,width<=600?2:3);assert(grid.allVisible);
     await dialog.screenshot({path:path.join(output,'production-'+view+'-'+width+(fullscreen?'-fullscreen':'')+'.png')});
     await group.click();
     await dialog.getByText('搜索与读取文档',{exact:true}).waitFor();assert.equal(await dialog.locator('input,select,textarea').count(),0);
     const box=await dialog.boundingBox();assert(box.x>=0&&box.x+box.width<=width&&box.y>=0&&box.y+box.height<=1000);
     await dialog.screenshot({path:path.join(output,'production-'+view+'-'+width+(fullscreen?'-fullscreen':'')+'-detail.png')});
     await dialog.getByRole('button',{name:'← 全部能力',exact:true}).click();assert(await group.evaluate(n=>n===document.activeElement));
     await page.keyboard.press('Escape');assert.equal(await dialog.getAttribute('open'),null);assert.equal(await page.evaluate(()=>document.documentElement.classList.contains('chat-focus')),fullscreen);
    }
   }
  }
  await page.evaluate(()=>WorkbenchChatFocus.set(false));await page.locator('.section-link[data-view=fish]').click();assert(await button.isHidden());
  const manager=await browser.newPage();assert.equal((await manager.goto('https://wbm.'+domain+'/',{waitUntil:'domcontentloaded',timeout:45000})).status(),200);
  // This exact map-sandbox exception predates the capability grid. Attribute it
  // to an actual history iframe; never suppress errors from the main app or other sources.
  const knownEmbedErrors=frameErrors.filter(error=>/^\/artifacts\/[a-f0-9]{32}\/content$/.test(error.pathname)&&error.message.includes("named property 'onresize'")&&error.message.includes('Sandbox access violation'));
  const unexpected=errors.filter(message=>!knownEmbedErrors.some(error=>error.message===message));
  const report={ownerLogin:true,unauthenticatedApiBlocked:true,checks,mainAndWindows:!!windowId,desktopAndMobile:true,fullscreen:true,fishEntryHidden:true,managerEntry:true,readOnly:true,newPageErrors:unexpected,existingHistoryEmbedErrors:knownEmbedErrors.length};
  fs.writeFileSync(path.join(output,'production-check.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report));
  assert.deepEqual(mutations,[]);assert.deepEqual(unexpected,[]);
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
