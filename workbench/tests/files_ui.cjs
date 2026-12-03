/* Real browser + HTTP, temporary documents/database. No model or Feishu calls. */
const assert=require('assert'),fs=require('fs'),path=require('path'),os=require('os'),{spawn}=require('child_process');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
(async()=>{
 const server=spawn(process.env.PYTHON||'python3',['-u',path.join(__dirname,'files_ui_server.py')],{stdio:['ignore','pipe','pipe']});
 let diagnostics='',browser;server.stderr.on('data',b=>diagnostics+=b);
 try{
  const fixture=await new Promise((resolve,reject)=>{let text='';const timer=setTimeout(()=>reject(Error('Fixture timeout '+diagnostics)),20000);server.stdout.on('data',b=>{text+=b;const i=text.indexOf('\n');if(i>=0){clearTimeout(timer);try{resolve(JSON.parse(text.slice(0,i)));}catch(e){reject(e);}}});server.on('exit',code=>{clearTimeout(timer);reject(Error('Fixture exited '+code+' '+diagnostics));});});
  const origin='http://127.0.0.1:'+fixture.port,output=fs.mkdtempSync(path.join(os.tmpdir(),'dafeiyu-files-screens-'));
  browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH,args:['--no-sandbox']});
  const page=await browser.newPage({viewport:{width:1440,height:1000},acceptDownloads:true}),errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route(origin+'/api/**',route=>{
   const p=new URL(route.request().url()).pathname;
   if(p.startsWith('/api/files/')||p==='/api/state')return route.continue();
   const data=p==='/api/agents'?{agents:[]}:p==='/api/fish/state'?{memory:{name:'小鱼'},pet:{ready:false},events:[],preferences:{}}:p==='/api/fish/history'?{messages:[]}:{};
   return route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
  });
  for(const [width,height] of [[1440,1000],[390,844]]){
   await page.setViewportSize({width,height});await page.goto(origin+'/files');
   await page.locator('#files .files-row').first().waitFor();
   // Session navigation is preserved; normalize to the fixture root each run.
   await page.locator('#files-shortcuts button').click();
   await page.waitForFunction(()=>document.querySelectorAll('#files .files-row').length===100);
   assert.equal(await page.locator('.sidebar-primary .nav.active').getAttribute('data-view'),'files');
   assert(!(await page.locator('#files-results').innerText()).includes('.env'));
   await page.locator('#files-next').click();await page.waitForFunction(()=>document.querySelector('#files-page').textContent==='2 / 2');
   assert.equal(await page.locator('#files .files-row').count(),6);
   await page.locator('#files-prev').click();await page.waitForFunction(()=>document.querySelector('#files-page').textContent==='1 / 2');
   await page.locator('.files-name').filter({hasText:'求职材料'}).click();
   await page.locator('.files-name').filter({hasText:fixture.name}).waitFor();
   const pending=page.waitForEvent('download');await page.locator('#files .files-action a').click();const download=await pending;
   assert.equal(download.suggestedFilename(),fixture.name);assert.equal(await download.failure(),null);
   const downloaded=fs.readFileSync(await download.path(),'utf8');assert(downloaded.includes('原文件下载测试'));
   assert.equal(await page.evaluate(()=>window.fileInjected),undefined);
   assert.equal(await page.locator('#files-breadcrumbs [data-open-path]').first().getAttribute('data-open-path'),fixture.root);await page.locator('#files-breadcrumbs [data-open-path]').first().click();await page.waitForFunction(()=>document.querySelectorAll('#files .files-row').length===100);
   await page.locator('#files-query').fill('终稿');await page.locator('#files-search').click();
   await page.waitForFunction(()=>document.querySelector('#files-status').textContent.startsWith('搜索完成'));
   assert.equal(await page.locator('#files .files-row').count(),1);
   assert((await page.locator('#files-results').innerText()).includes('求职材料'));
   await page.locator('#files-return').click();await page.waitForFunction(()=>document.querySelectorAll('#files .files-row').length===100);
   await page.locator('#files-path').fill(fixture.nested);await page.locator('#files-path-form button[type=submit]').click();
   await page.locator('.files-name').filter({hasText:fixture.name}).waitFor();
   assert.equal(await page.locator('#files-path').inputValue(),fixture.nested);
   const geometry=await page.evaluate(()=>({overflow:document.documentElement.scrollWidth>innerWidth}));assert(!geometry.overflow);
   if(width<760){const box=await page.locator('.files-action a').boundingBox();assert(box.height>=44);}
   await page.screenshot({path:path.join(output,'files-'+width+'.png'),fullPage:true});
   await page.locator('#files-path').fill(path.join(fixture.root,'missing'));await page.locator('#files-path-form button[type=submit]').click();
   await page.locator('#files-status.files-error').waitFor();assert.equal(await page.locator('#files .files-row').count(),0);
   await page.locator('#files-home').click();await page.locator('.files-drive').waitFor();
   assert(await page.locator('#files-query').isDisabled());
   await page.locator('.files-drive').click();await page.locator('#files .files-row').first().waitFor();
  }
  assert.deepEqual(errors,[]);console.log(JSON.stringify({passed:true,screenshots:output,widths:[1440,390]}));
 }finally{if(browser)await browser.close();server.kill();}
})().catch(error=>{console.error(error);process.exitCode=1;});
