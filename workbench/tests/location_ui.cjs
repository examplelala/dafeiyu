/* All coordinates are synthetic fixtures; no location is uploaded to a real service. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'F:/qwengate/node_modules/playwright-core');
const root=path.resolve(__dirname,'../static'),origin='https://location.example.test';
const html='<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><meta name="reminder-token" content="fixture-token"><section id="work"></section><section id="settings"></section><script src="/user-location.js" defer></script>';
const provider='<!doctype html><meta charset="utf-8"><script type="application/json" id="location-config">{"key":"fixture"}</script><script src="/location-provider.js" defer></script>';
const loader=`window.AMapLoader={load:async()=>({
 Geolocation:class{getCurrentPosition(callback){
  const mode=parent.locationFixtureMode||'ok';if(mode==='deny')return callback('error',{info:'PERMISSION_DENIED'});
  callback('complete',{position:{getLat:()=>30.5,getLng:()=>104.1},accuracy:mode==='coarse'?null:30,isConverted:true,location_type:mode==='coarse'?'ipcity':'h5'});
 }}})};`;
function empty(){return {enabled:false,device_id:'',fix:{},usable:false,reason:'尚未启用位置同步'};}
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});
 let current={...empty(),computer:empty()},reports=0,enables=0,sdkLoads=0,conversions=0,placeFailure=false,reportFailure=false;
 async function route(page){
  await page.addInitScript(()=>{
   Object.defineProperty(navigator,'geolocation',{value:{getCurrentPosition:(ok,fail)=>{
    if(parent.locationFixtureMode==='native')ok({coords:{latitude:30.5,longitude:104.1,accuracy:25}});
    else if(parent.locationFixtureMode==='native-deny')fail({code:1});else fail({code:2});
   }}});
  });
  await page.route('**/*',async r=>{
   const request=r.request(),url=new URL(request.url()),p=url.pathname;
   const json=value=>r.fulfill({contentType:'application/json',body:JSON.stringify(value)});
   if(url.hostname==='webapi.amap.com'){sdkLoads++;return r.fulfill({contentType:'application/javascript; charset=utf-8',body:loader});}
   if(url.origin!==origin)throw Error('Unexpected network '+url.origin);
   if(p==='/')return r.fulfill({contentType:'text/html; charset=utf-8',body:html});
   if(p==='/location-update')return r.fulfill({contentType:'text/html; charset=utf-8',body:fs.readFileSync(path.join(root,'location-update.html'),'utf8').replace('{{TOKEN}}','fixture-token')});
   if(p.endsWith('.css'))return r.fulfill({contentType:'text/css',body:fs.readFileSync(path.join(root,p.slice(1)))});
   if(p==='/location-provider')return r.fulfill({contentType:'text/html; charset=utf-8',body:provider});
   if(p==='/user-location.js'||p==='/location-provider.js')return r.fulfill({contentType:'application/javascript; charset=utf-8',body:fs.readFileSync(path.join(root,p.slice(1)))});
   if(p==='/api/location')return json(current);
   assert.equal(request.headers()['x-reminder-token'],'fixture-token');const body=request.postDataJSON();
   if(p==='/api/location/convert'){conversions++;assert.deepEqual(Object.keys(body).sort(),['latitude','longitude']);return json({latitude:body.latitude+0.01,longitude:body.longitude+0.01,coordinate_system:'GCJ-02'});}
   if(p==='/api/location/place'){if(placeFailure)return r.fulfill({status:503,contentType:'application/json',body:'{"error":"模拟地名查询失败"}'});return json({label:'测试市测试区示例路（模拟）',source:'amap-regeocode'});}
   const kind=p==='/api/location/report'?(body.source==='amap-computer'?'computer':'phone'):(body.device_kind||'phone');
   const target=kind==='computer'?current.computer:current;
   if(p==='/api/location/enable'){enables++;Object.assign(target,{enabled:true,device_id:body.device_id});return json(current);}
   if(p==='/api/location/disable'){Object.assign(target,empty());return json(current);}
   if(p==='/api/location/report'){
    if(reportFailure)return r.fulfill({status:503,contentType:'application/json',body:'{"error":"模拟保存失败，请重试"}'});
    reports++;assert.equal(body.source,'amap-'+kind);assert.equal(body.coordinate_system,'GCJ-02');assert.equal(body.device_id,target.device_id);
    Object.assign(target,{usable:true,reason:'',fix:body});return json(current);
   }
   throw Error('Unexpected path '+p);
  });
 }
 try{
  const phone=await browser.newContext({isMobile:true,hasTouch:true,userAgent:'Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/130.0 Mobile Safari/537.36',viewport:{width:390,height:844}});
  const page=await phone.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));await route(page);await page.goto(origin+'/?view=settings');
  const card=page.locator('#settings .phone-location-panel'),enable=card.locator('[data-location-enable]');await enable.waitFor();
  assert.equal(reports,0);assert.equal(enables,0);assert.equal(await page.locator('iframe').count(),0,'must not request a fresh permission automatically');
  await enable.click();await page.waitForFunction(()=>document.querySelector('#settings [data-location-status]').textContent.includes('测试市测试区示例路（模拟）附近'));
  assert.equal(await card.locator('[data-area-status]').count(),0);assert((await card.innerText()).includes('每 2 小时刷新'));assert(!(await card.innerText()).includes('经度'));assert(!(await card.innerText()).includes('104.1'));
  assert.equal(reports,1);assert.equal(await enable.isDisabled(),false);const phoneFix={...current.fix};
  const beforeReload=reports;await page.reload();await page.waitForFunction(()=>document.querySelector('#settings [data-location-status]').textContent.includes('测试市测试区示例路（模拟）附近'));assert.equal(reports,beforeReload,'reload within two hours must reuse the saved fix');
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));await page.evaluate(()=>new Promise(resolve=>setTimeout(resolve,100)));assert.equal(reports,beforeReload,'foreground resume within two hours must not locate again');
  await page.evaluate(()=>localStorage.setItem('dafeiyu.location.lastAttempt',String(Date.now()-2*60*60*1000-1000)));await page.reload();await page.waitForFunction(()=>document.querySelector('#settings [data-location-status]').textContent.includes('测试市测试区示例路（模拟）附近'));await page.waitForFunction(()=>document.querySelector('#settings [data-location-enable]').textContent==='更新位置');assert(reports>beforeReload,'overdue foreground page must refresh');
  await page.evaluate(()=>window.locationFixtureMode='deny');await enable.click();await page.waitForFunction(()=>document.querySelector('#settings [data-location-status]').textContent.includes('权限被拒绝'));assert.equal(await enable.isDisabled(),false);
  await page.evaluate(()=>window.locationFixtureMode='coarse');const beforeCoarse=reports;await enable.click();await page.waitForFunction(()=>document.querySelector('#settings [data-location-status]').textContent.includes('精度不足'));assert.equal(reports,beforeCoarse);
  await card.locator('[data-location-disable]').click();await page.waitForFunction(()=>document.querySelector('#settings [data-location-status]').textContent.includes('尚未启用定位'));assert.equal(current.enabled,false);assert.deepEqual(current.fix,{});
  Object.assign(current,{enabled:true,device_id:'phone-fixture',fix:phoneFix,usable:true});
  const desktop=await browser.newPage();await route(desktop);await desktop.goto(origin+'/?view=settings');const desktopEnable=desktop.locator('#settings [data-location-enable]');await desktopEnable.waitFor();
  assert.equal(await desktopEnable.isDisabled(),false);assert.equal(await desktop.locator('iframe').count(),0);
  await desktopEnable.click();await desktop.waitForFunction(()=>document.querySelector('#settings [data-location-status]').textContent.includes('测试市测试区示例路（模拟）附近'));
  assert.equal(current.computer.fix.source,'amap-computer');assert.deepEqual(current.fix,phoneFix,'computer must not overwrite phone');
  const granted=await browser.newContext({permissions:['geolocation']});const automatic=await granted.newPage();await route(automatic);await automatic.addInitScript(()=>window.locationFixtureMode='native');
  const previous=reports,previousSdkLoads=sdkLoads;await automatic.goto(origin+'/?view=settings');await automatic.waitForFunction(()=>document.querySelector('#settings [data-location-status]').textContent.includes('测试市测试区示例路（模拟）附近'));
  assert(reports>previous,'already granted browser must attempt automatically');assert(conversions>0);assert.equal(sdkLoads,previousSdkLoads,'native fixes must convert without JS SDK credentials');assert.equal(current.computer.fix.latitude,30.51);assert.equal(current.computer.fix.longitude,104.11);assert.deepEqual(current.fix,phoneFix);
  await automatic.locator('#settings [data-location-disable]').click();const pausedCount=reports;await automatic.reload();await automatic.locator('#settings [data-location-enable]').waitFor();assert.equal(await automatic.locator('iframe').count(),0);assert.equal(reports,pausedCount,'explicit pause must survive granted permission and reload');
  placeFailure=true;const retryPage=await browser.newPage();await route(retryPage);await retryPage.goto(origin+'/?view=settings');
  const retryButton=retryPage.locator('#settings [data-location-enable]');await retryButton.click();
  await retryPage.waitForFunction(()=>document.querySelector('#settings [data-location-status]').textContent.includes('暂无法显示地名'));
  assert(await retryPage.locator('#settings [data-location-link] a').isVisible());
  placeFailure=false;await retryButton.click();
  await retryPage.waitForFunction(()=>document.querySelector('#settings [data-location-status]').textContent.includes('测试市测试区示例路（模拟）附近'));
  // The user intentionally opens a dedicated refresh link; one attempt must
  // happen even inside the normal two-hour throttle, without another click.
  const quick=await phone.newPage();await route(quick);await quick.addInitScript(()=>window.locationFixtureMode='native');
  const beforeQuick=reports;await quick.goto(origin+'/location-update?device=phone');
  await quick.locator('#location-update-result:not([hidden])').waitFor();assert.equal(reports,beforeQuick+1);
  assert((await quick.locator('#location-update-result').innerText()).includes('已更新并保存'));
  const savedPhone={...current.fix};
  const wrong=await browser.newPage();await route(wrong);const beforeWrong=reports,enableBeforeWrong=enables;
  await wrong.goto(origin+'/location-update?device=phone');await wrong.getByText('改为更新电脑位置',{exact:true}).waitFor();
  assert.equal(reports,beforeWrong);assert.equal(enables,enableBeforeWrong);assert.equal(await wrong.locator('iframe').count(),0);assert.deepEqual(current.fix,savedPhone);
  const denied=await phone.newPage();await route(denied);await denied.addInitScript(()=>window.locationFixtureMode='native-deny');
  const beforeDenied=reports;await denied.goto(origin+'/location-update?device=phone');
  await denied.getByText('请在浏览器和系统设置中允许精确定位',{exact:true}).waitFor();
  assert.equal(reports,beforeDenied);assert.equal(await denied.locator('#location-update-result').isVisible(),false);
  assert.equal(await denied.locator('[data-location-enable]').isDisabled(),false);
  await denied.evaluate(()=>window.locationFixtureMode='native');await denied.locator('[data-location-enable]').click();
  await denied.locator('#location-update-result:not([hidden])').waitFor();assert.equal(reports,beforeDenied+1);
  reportFailure=true;const failed=await phone.newPage();await route(failed);await failed.addInitScript(()=>window.locationFixtureMode='native');
  await failed.goto(origin+'/location-update?device=phone');await failed.getByText('模拟保存失败，请重试',{exact:true}).waitFor();
  assert.equal(await failed.locator('#location-update-result').isVisible(),false);
  reportFailure=false;
  await failed.locator('[data-location-enable]').click();await failed.locator('#location-update-result:not([hidden])').waitFor();
  const auto=await browser.newPage();await route(auto);await auto.addInitScript(()=>window.locationFixtureMode='native');
  const beforeAuto=reports;await auto.goto(origin+'/location-update');await auto.locator('#location-update-result:not([hidden])').waitFor();
  assert.equal(reports,beforeAuto+1);assert.equal(current.computer.fix.source,'amap-computer');
  assert(await auto.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert(await quick.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  if(process.env.LOCATION_SCREENSHOT)await quick.screenshot({path:process.env.LOCATION_SCREENSHOT,fullPage:true});
  assert.deepEqual(errors,[]);console.log(JSON.stringify({phoneConsent:true,phoneAndComputerSeparate:true,desktopManual:true,grantedBrowserAutomatic:true,nativeCoordinateConversion:true,coarseIpRejected:true,pauseRespected:true,twoHourThrottle:true,placeRetry:true,quickRefreshWithoutExtraClick:true,wrongDeviceBlocked:true,denialRetry:true,saveFailureRetry:true,autoDevice:true}));
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
