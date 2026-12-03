/* Text-only inbox UI. All traffic is intercepted; no Feishu message is sent. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const root=path.resolve(__dirname,'../static'),origin='https://work.example.test';
const original='  /new\n\n# 文本箱标题\n\n**重点内容**\n\n- 第一项\n- 第二项\n\n```js\nconst text = "保留源码";\n```\n\n| 项目 | 内容 |\n| --- | --- |\n| 展示 | Markdown |\n\n<script>window.inboxInjected=true</script>\n'+('中文 😀\n    保留缩进和空行\n\n').repeat(300)+'  ';
const state={settings:{enabled:false,model:'fixture'},items:[],reminders:[],runs:[],work_tasks:[],work_runs:[],notifications:[],task_schedules:[],progress_events:[],sync_jobs:[],auto:{tasks:[],turns:[]},task_view:{definitions:[],executions:[],execution_count:0},model_policy:{options:[],cooldowns:[]},tunnel:{status:'disabled'}};
(async()=>{
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
 try{
  const reports=[];
  for(const width of [1440,390,320]){
   const page=await browser.newPage({viewport:{width,height:844}}),requests=[],errors=[];
   let extra=false,reads=0,failSend=false;const sent=[];
   page.on('pageerror',e=>errors.push(e.message));
   await page.addInitScript(()=>Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>{window.inboxCopied=text;}}}));
   await page.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url()),p=url.pathname;
    assert.equal(url.origin,origin);requests.push(p);
    const json=data=>route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
    if(p==='/api/agents/inbox/send'){
     assert.equal(request.method(),'POST');assert.equal(request.headers()['x-reminder-token'],'fixture-token');
     if(failSend){failSend=false;return route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({error:'测试发送失败'})});}
     const body=request.postDataJSON();assert.deepEqual(Object.keys(body),['text']);
     const message={id:'om_sent'+(sent.length+1),sender:'user',type:'text',text:body.text};sent.push(message);
     return json({sent:true,message});
    }
    assert.equal(request.method(),'GET');
    if(p==='/api/notifications')return json({notifications:[{id:'n',title:'任务完成',text:'<script>window.noticeInjected=true</script>',created_at:'2026-12-02T09:00:00+08:00',deliveries:[{channel:'feishu',status:'unknown'}],destination:{}}]});
    if(p==='/api/agents')return json({agents:[{id:'inbox',name:'文本箱',text_only:true,avatar_url:'/inbox-avatar.png'}]});
    if(p==='/api/agents/inbox/state')return json({name:'文本箱',text_only:true,available:true,sessions:[],active:'',open_url:'https://applink.feishu.cn/client/chat/open?openChatId=oc_fixture'});
    if(p==='/api/agents/inbox/messages'){
     reads++;return json({cursor:0,messages:[{id:'om_long',sender:'user',type:'text',text:original},...sent,...(extra?[{id:'om_new',sender:'user',type:'text',text:'手机新发的文字'}]:[])]});
    }
    if(p==='/api/state')return json(state);
    if(p==='/api/links')return json({checks:[]});
    if(p==='/api/manager/credits')return json({status:'disabled',realms:{}});
    if(p==='/api/fish/state')return json({memory:{name:'小鱼'},pet:{ready:true},preferences:{},events:[]});
    if(p==='/api/fish/history')return json({messages:[]});
    if(p.startsWith('/api/'))throw Error('Unexpected API: '+p);
    const file=path.join(root,p==='/'?'index.html':p.slice(1));
    if(!fs.existsSync(file))return route.fulfill({status:404,body:''});
    const types={'.html':'text/html','.js':'application/javascript','.css':'text/css','.png':'image/png','.svg':'image/svg+xml'};
    let body=fs.readFileSync(file);if(file.endsWith('.html'))body=body.toString().replaceAll('{{TOKEN}}','fixture-token');
    return route.fulfill({contentType:types[path.extname(file)]||'application/octet-stream',body});
   });
   await page.goto(origin+'/?view=inbox');
   await page.locator('#inbox .agent-msg').first().waitFor();
   assert(await page.locator('.nav[data-view=inbox]').isVisible());
   assert(await page.locator('#inbox .agent-composer').isVisible());
   assert.equal(await page.locator('.section-link[data-view=fish],.section-link[data-view=bailong],.section-link[data-view=hakimi],.section-link[data-view=inbox]').count(),0);
   assert.equal(await page.locator('#fish').count(),0);
   await page.locator('#notifications-toggle').click();
   await page.locator('.notification-item').waitFor();
   assert((await page.locator('.notification-item').textContent()).includes('飞书：待核对'));
   assert.equal(await page.evaluate(()=>window.noticeInjected),undefined);
   assert(await page.locator('#notifications-panel').evaluate(n=>n.getBoundingClientRect().right<=innerWidth));
   await page.keyboard.press('Escape');assert(await page.locator('#notifications-panel').isHidden());

   assert(await page.locator('#inbox [data-attach]').isHidden());
   assert.equal(await page.locator('.nav[data-view=inbox] img,#inbox .agent-avatar,#inbox .agent-message-avatar').count(),0);
   assert.equal(await page.locator('.nav[data-view=inbox] [data-icon=clipboard-check]').count(),1);
   assert(await page.locator('#inbox .agent-aside').isHidden());
   assert.equal(await page.locator('[data-new-session-quick]:visible,[data-sessions-open]:visible,[data-stop]:visible').count(),0);
   const rendered=page.locator('#inbox [data-message-id=om_long] .agent-text');
   assert.equal(await rendered.locator('h1').textContent(),'文本箱标题');
   assert.equal(await rendered.locator('strong').textContent(),'重点内容');
   assert.equal(await rendered.locator('li').count(),2);
   assert((await rendered.locator('pre code').textContent()).includes('const text = "保留源码";'));
   assert.equal(await rendered.locator('table').count(),1);
   assert.equal(await rendered.locator('script').count(),0);
   assert.equal(await rendered.evaluate(n=>getComputedStyle(n).whiteSpace),'normal');
   await page.locator('#inbox .chat-copy').first().click();
   await page.waitForFunction(()=>window.inboxCopied!==undefined);
   assert.equal(await page.evaluate(()=>window.inboxCopied),original);
   assert.equal(await page.evaluate(()=>window.inboxInjected),undefined);
   const input=page.locator('#agent-input-inbox');
   await input.fill(original);await page.locator('#inbox [data-send]').click();
   await page.locator('#inbox [data-message-id=om_sent1]').waitFor();
   assert.equal(sent[0].text,original);assert.equal(await input.inputValue(),'');
   failSend=true;await input.fill('  重试草稿\n  ');await page.locator('#inbox [data-send]').click();
   await page.locator('#inbox .agent-error').filter({hasText:'测试发送失败'}).waitFor();
   assert.equal(await input.inputValue(),'  重试草稿\n  ');
   await input.fill('中'.repeat(40001));await page.locator('#inbox [data-send]').click();
   await page.locator('#inbox .agent-error').filter({hasText:'超过 120 KB'}).waitFor();assert.equal(sent.length,1);
   await input.fill('在这里输入文字，发送到飞书文本箱。');
   extra=true;await page.locator('#inbox [data-message-id=om_new]').waitFor({timeout:10000});
   assert(reads>=2);assert(!requests.some(p=>p.endsWith('/events')));
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
   assert.deepEqual(errors,[]);
   const output=path.resolve(__dirname,'../worker-state/inbox-ui');fs.mkdirSync(output,{recursive:true});
   await page.screenshot({path:path.join(output,'inbox-'+width+'.png')});
   const box=await page.locator('#inbox .agent-composer').boundingBox();assert(box.y+box.height<=844);
   reports.push({width,markdownRendered:true,originalCopied:true,webSend:true,failedDraftPreserved:true,avatarFree:true,automaticSync:true,aiRequests:0});await page.close();
  }
  console.log(JSON.stringify(reports));
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
