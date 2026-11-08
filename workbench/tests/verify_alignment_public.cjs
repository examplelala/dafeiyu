/* Read-only production checks through normal Chrome login; no challenge bypass. */
const fs=require('fs'),path=require('path');
const runtime=path.join(path.dirname(process.execPath),'node_modules','playwright-core');
const {chromium}=require(runtime);
(async()=>{
 const base=path.resolve(__dirname,'..');
 const domain=JSON.parse(fs.readFileSync(path.join(base,'public-access','config.json'),'utf8').replace(/^\uFEFF/,'')).hosts.slice().sort()[0];
 const origin='https://'+domain;
 const browser=await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'});
 try{
  const page=await browser.newPage();
  const response=await page.goto(origin+'/login',{waitUntil:'domcontentloaded',timeout:25000});
  if(response.status()!==200){
   console.log(JSON.stringify({public_browser_status:response.status(),login_form_visible:await page.locator('input[name=password]').count()>0}));
   return;
  }
  if(await page.locator('input[name=password]').count()){
   await page.locator('input[name=password]').fill(fs.readFileSync(path.join(base,'remote-access.key'),'utf8').trim());
   await Promise.all([page.waitForURL(origin+'/',{timeout:25000}),page.locator('form button').click()]);
  }
  const result={public_browser_status:200,password_login:page.url()===origin+'/'};
  for(const module of ['claude','codex']){
   const status=await page.evaluate(async url=>{
    const response=await fetch(url,{signal:AbortSignal.timeout(20000)});
    await response.arrayBuffer();return response.status;
   },origin+'/api/history/'+module+'/sessions?limit=1');
   result[module+'_history_status']=status;
  }
  result.manager_link_present=await page.locator('a[href="https://wbm.'+domain+'/"]').count()>0;
  const managerPage=await browser.newPage();
  const manager=await managerPage.goto('https://wbm.'+domain+'/',{waitUntil:'domcontentloaded',timeout:25000});
  result.manager_status=manager.status();
  console.log(JSON.stringify(result));
 }finally{await browser.close();}
})().catch(error=>{console.error(JSON.stringify({public_check_error:String(error.message).slice(0,250)}));process.exit(1);});
