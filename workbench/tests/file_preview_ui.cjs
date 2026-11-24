/* Real PDF worker, bounded continuous scrolling, slide layout and downloads. */
const assert=require('assert'),fs=require('fs'),path=require('path'),os=require('os'),{spawn}=require('child_process');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
(async()=>{
 const server=spawn('python3',['-u',path.join(__dirname,'file_preview_ui_server.py')],{stdio:['ignore','pipe','pipe']});
 let diagnostics='',browser;server.stderr.on('data',b=>diagnostics+=b);
 try{
  const fixture=await new Promise((resolve,reject)=>{let text='';const timer=setTimeout(()=>reject(Error('Fixture timeout')),20000);server.stdout.on('data',b=>{text+=b;const i=text.indexOf('\n');if(i>=0){clearTimeout(timer);try{resolve(JSON.parse(text.slice(0,i)));}catch(e){reject(e);}}});server.on('exit',code=>{clearTimeout(timer);reject(Error('Fixture exited '+code+' '+diagnostics.slice(-1000)));});});
  const origin='http://127.0.0.1:'+fixture.port,output=fs.mkdtempSync(path.join(os.tmpdir(),'dafeiyu-preview-screens-'));
  browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH,args:['--no-sandbox']});
  const page=await browser.newPage({viewport:{width:1440,height:1000},acceptDownloads:true}),errors=[],network=[];
  page.on('pageerror',e=>errors.push(e.message));page.on('request',r=>{if(!r.url().startsWith(origin)&&!r.url().startsWith('blob:'))network.push(r.url());});
  await page.route(origin+'/api/**',route=>{
   const p=new URL(route.request().url()).pathname;if(p.startsWith('/api/files/')||p==='/api/state')return route.continue();
   return route.fulfill({contentType:'application/json',body:JSON.stringify(p==='/api/agents'?{agents:[]}:p==='/api/fish/state'?{memory:{name:'小鱼'},pet:{ready:false},events:[],preferences:{}}:p==='/api/fish/history'?{messages:[]}:{} )});
  });
  const row=name=>page.locator('.files-row').filter({has:page.locator('.files-name').filter({hasText:name})});
  async function open(name){await row(name).locator('.files-name').click();await page.locator('#files-preview-dialog[open]').waitFor();}
  async function close(){await page.locator('#files-preview-close').click();await page.locator('#files-preview-dialog').waitFor({state:'hidden'});await page.waitForFunction(()=>document.querySelectorAll('#files-preview-body iframe,#files-preview-body video,#files-preview-body img').length===0);}
  for(const [width,height] of [[1440,1000],[390,844]]){
   await page.setViewportSize({width,height});await page.goto(origin+'/files');await row('报告.pdf').waitFor();
   for(const [name,kind] of [['报告.pdf','pdf'],['简历.docx','word'],['答辩.pptx','slides'],['结果.xlsx','sheet'],['示意图.png','image'],['数据.zip','archive']])assert.equal(await row(name).locator('.files-type').getAttribute('data-file-kind'),kind);
   assert.equal(await row('旧文档.doc').locator('[data-preview-path]').count(),0);
   await open('报告.pdf');
   const frame=page.locator('#files-preview-body iframe').contentFrame();
   await frame.locator('#pdf-status').filter({hasText:'第 1 / 2 页'}).waitFor({timeout:30000});
   await frame.locator('.pdf-page[data-page="1"][data-rendered]').waitFor();
   const pixels=await frame.locator('canvas').first().evaluate(canvas=>{const data=canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data;let dark=0;for(let i=0;i<data.length;i+=4)if(data[i]<180&&data[i+3]>0)dark++;return dark;});assert(pixels>100);
   await frame.locator('#pdf-viewport').evaluate(view=>view.scrollTop=view.querySelector('[data-page="2"]').offsetTop);
   await frame.locator('#pdf-status').filter({hasText:'第 2 / 2 页'}).waitFor();
   await frame.locator('#pdf-prev').click();await frame.locator('#pdf-status').filter({hasText:'第 1 / 2 页'}).waitFor();
   await frame.locator('#pdf-next').click();await frame.locator('#pdf-status').filter({hasText:'第 2 / 2 页'}).waitFor();
   await frame.locator('#pdf-plus').click();await frame.locator('#pdf-status').filter({hasText:'125%'}).waitFor();
   await page.screenshot({path:path.join(output,'pdf-'+width+'.png')});await close();
   await open('长文档.pdf');
   const long=page.locator('#files-preview-body iframe').contentFrame();
   await long.locator('.pdf-page[data-page="1"][data-rendered]').waitFor();
   assert.equal(await long.locator('.pdf-page').count(),80);
   for(const number of [40,5,80,1]){
    await long.locator('#pdf-page').fill(String(number));await long.locator('#pdf-page').press('Enter');
    await long.locator('.pdf-page[data-page="'+number+'"][data-rendered]').waitFor();
    assert((await long.locator('canvas').count())<=8);
    assert((await long.locator('canvas').evaluateAll(list=>list.reduce((sum,c)=>sum+c.width*c.height,0)))<=32000000);
   }
   await long.locator('#pdf-page').fill('40');await long.locator('#pdf-page').press('Enter');
   await long.locator('.pdf-page[data-page="40"][data-rendered]').waitFor();
   await long.locator('#pdf-plus').click();await long.locator('.pdf-page[data-page="40"][data-rendered]').waitFor();
   assert((await long.locator('#pdf-status').innerText()).includes('第 40 / 80 页'));
   await close();
   await open('简历.docx');await page.locator('.files-preview-text').filter({hasText:'简历正文'}).waitFor();
   assert((await page.locator('#files-preview-note').innerText()).includes('版式以原文件为准'));
   assert.equal(await page.evaluate(()=>window.previewInjected),undefined);await page.screenshot({path:path.join(output,'word-'+width+'.png')});await close();
   await open('答辩.pptx');await page.locator('.files-preview-text').filter({hasText:'实际第一页'}).waitFor();const text=await page.locator('.files-preview-text').innerText();assert(text.indexOf('实际第一页')<text.indexOf('实际第二页'));await close();
   await open('版式.pptx');
   const slides=page.locator('#files-preview-body iframe').contentFrame();
   await slides.locator('.pdf-page[data-page="1"][data-rendered]').waitFor();
   assert.equal(await slides.locator('.pdf-page').count(),4);
   await slides.locator('#pdf-viewport').evaluate(view=>view.scrollTop=view.querySelector('[data-page="3"]').offsetTop);
   await slides.locator('.pdf-page[data-page="3"][data-rendered]').waitFor();
   await page.screenshot({path:path.join(output,'slides-'+width+'.png')});
   await slides.locator('#pdf-page').fill('4');await slides.locator('#pdf-page').press('Enter');
   await slides.locator('#pdf-status').filter({hasText:'第 4 / 4 页'}).waitFor();
   assert(await slides.locator('#pdf-next').isDisabled());
   const pptDownload=page.waitForEvent('download');await page.locator('#files-preview-download').click();assert.equal((await pptDownload).suggestedFilename(),'版式.pptx');await close();
   await open('准备中.pptx');await close();
   await page.waitForTimeout(1200);assert.equal(await page.locator('#files-preview-body iframe').count(),0);assert.equal(await page.locator('#files-preview-dialog[open]').count(),0);
   await open('结果.xlsx');await page.locator('.files-preview-text').filter({hasText:'C1: 0.92'}).waitFor();await close();
   await open('网页.html');await page.locator('.files-preview-text').filter({hasText:'<script>'}).waitFor();assert.equal(await page.evaluate(()=>window.previewInjected),undefined);await close();
   await open('示意图.png');await page.locator('#files-preview-body img').waitFor();await page.waitForFunction(()=>document.querySelector('#files-preview-body img')?.naturalWidth>0);
   const pending=page.waitForEvent('download');await page.locator('#files-preview-download').click();const download=await pending;assert.equal(download.suggestedFilename(),'示意图.png');assert.equal(await download.failure(),null);await close();
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  }
  assert.deepEqual(errors,[]);assert.deepEqual(network,[]);console.log(JSON.stringify({passed:true,screenshots:output,widths:[1440,390],continuousScroll:true,longDocumentPages:80,maxCanvases:8,slideLayout:true,textFallback:true,originalDownload:true,noExternalRequests:true}));
 }finally{if(browser)await browser.close();server.kill();}
})().catch(error=>{console.error(error.stack.split('\n').slice(0,4).join('\n'));process.exitCode=1;});
