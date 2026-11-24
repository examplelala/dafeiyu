/* Normal domain login + generated PPT fixture; no messages or user documents changed. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
(async()=>{
 const base=path.resolve(__dirname,'..');
 const domain=JSON.parse(fs.readFileSync(path.join(base,'public-access/config.json'),'utf8').replace(/^\uFEFF/,'')).hosts.slice().sort()[0];
 const origin='https://'+domain,folder='F:\\dafeiyu\\output\\slide-preview-validation';
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{}),args:['--no-sandbox']});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1000},acceptDownloads:true});
  page.setDefaultTimeout(45000);const errors=[];page.on('pageerror',error=>errors.push(error.message));
  assert.equal((await page.goto(origin+'/login',{waitUntil:'domcontentloaded'})).status(),200);
  assert.equal(await page.evaluate(async()=>{const r=await fetch('/api/files/locations');return r.status;}),401);
  await page.locator('input[name=password]').fill(fs.readFileSync(path.join(base,'remote-access.key'),'utf8').trim());
  await Promise.all([page.waitForURL(origin+'/'),page.locator('form button').click()]);
  const history=await page.evaluate(async()=>Promise.all(['codex','claude'].map(async id=>{
   const r=await fetch('/api/history/'+id+'/sessions?limit=1',{signal:AbortSignal.timeout(30000)});
   await r.arrayBuffer();return {source:id,status:r.status};
  })));
  assert(history.every(row=>row.status===200));
  const checks=[];
  for(const [width,height] of [[1440,1000],[390,844]]){
   await page.setViewportSize({width,height});await page.goto(origin+'/files',{waitUntil:'domcontentloaded'});
   await page.locator('#files-volumes .files-location').first().waitFor();
   await page.waitForFunction(()=>document.querySelector('#files-results')?.getAttribute('aria-busy')==='false');
   await page.locator('#files-path').fill(folder);
   const [listing]=await Promise.all([
    page.waitForResponse(response=>new URL(response.url()).pathname==='/api/files/list'&&new URL(response.url()).searchParams.get('path')===folder),
    page.locator('#files-path').press('Enter')
   ]);
   assert.equal(listing.status(),200);
   assert((await listing.json()).entries.some(row=>row.name==='layout-fixture.pptx'));
   const row=name=>page.locator('.files-name').filter({hasText:name});
   for(const name of ['layout-fixture.pptx','layout-fixture.pdf']){
    await row(name).click();
    const frame=page.locator('#files-preview-body iframe').contentFrame();
    await frame.locator('.pdf-page[data-page="1"][data-rendered]').waitFor({timeout:110000});
    assert.equal(await frame.locator('.pdf-page').count(),4);
    const pixels=await frame.locator('canvas').first().evaluate(canvas=>{
     const rgba=canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data;
     let colored=0;for(let i=0;i<rgba.length;i+=4)if(rgba[i+3]>0&&Math.max(rgba[i],rgba[i+1],rgba[i+2])-Math.min(rgba[i],rgba[i+1],rgba[i+2])>35)colored++;
     return colored;
    });assert(pixels>1000,'slide shapes/picture did not render');
    await frame.locator('#pdf-viewport').evaluate(view=>view.scrollTop=view.querySelector('[data-page="3"]').offsetTop);
    await frame.locator('.pdf-page[data-page="3"][data-rendered]').waitFor();
    assert((await frame.locator('canvas').count())<=8);
    await frame.locator('#pdf-plus').click();await frame.locator('#pdf-status').filter({hasText:'125%'}).waitFor();
    await page.locator('#files-preview-close').click();
    await page.locator('#files-preview-dialog').waitFor({state:'hidden'});
    checks.push({width,type:name.endsWith('.pptx')?'PPT':'PDF',pages:4,continuousScroll:true,pictureAndShapes:true,zoom:true});
   }
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  }
  const range=await page.evaluate(async source=>{
   const r=await fetch('/api/files/slides/content?'+new URLSearchParams({path:source}),{headers:{Range:'bytes=0-7'}});
   return {status:r.status,type:r.headers.get('content-type'),prefix:await r.text()};
  },folder+'\\layout-fixture.pptx');
  assert.equal(range.status,206);assert.equal(range.type,'application/pdf');assert(range.prefix.startsWith('%PDF-'));
  assert((await page.locator('a[href="https://wbm.'+domain+'/"]').count())>0);
  const manager=await browser.newPage();assert.equal((await manager.goto('https://wbm.'+domain+'/',{waitUntil:'domcontentloaded',timeout:30000})).status(),200);
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({domainLogin:true,unauthorizedFilesBlocked:true,history,checks,rangeRead:true,managerEntry:true,managerStatus:200,pageErrors:errors,messagesSent:0}));
 }finally{await browser.close();}
})().catch(error=>{console.error(error.message);process.exitCode=1;});
