/* Two assistants share UI code; all requests are fixtures, never real messages. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const root=path.resolve(__dirname,'../static'),output=path.resolve(__dirname,'../worker-state/hakimi/ui'),origin='https://hakimi.example.test';
const state={settings:{enabled:false,model:'demo',fallback_enabled:false,fallback_models:[],budget_usd:3},items:[],reminders:[],runs:[],work_tasks:[],work_runs:[],notifications:[],task_schedules:[],progress_events:[],sync_jobs:[],auto:{tasks:[],turns:[]},task_view:{definitions:[],executions:[],execution_count:0},model_policy:{options:[],cooldowns:[]},tunnel:{status:'disabled'}};
(async()=>{fs.mkdirSync(output,{recursive:true});const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});try{
 for(const width of [1440,390,320]){
 const page=await browser.newPage({viewport:{width,height:900}});page.setDefaultTimeout(15000);const errors=[],writes=[];page.on('pageerror',e=>errors.push(e.message));
 const agents=[{id:'daxiaojie',name:'大小姐'},{id:'hakimi',name:'哈基米'}];const bases={daxiaojie:'/api/local-windows',hakimi:'/api/agents/hakimi/windows'},windows={},snapshots={};
 for(const [i,a]of agents.entries()){const w={id:String(i+1).repeat(32),agent_id:a.id,number:i+1,title:a.name+'已有窗口',status:'ready',push_mode:'off'};windows[a.id]=[w];snapshots[w.id]={window:w,connected:true,turns:[],messages:[],pushes:[]};}
 await page.route('**/*',async route=>{const req=route.request(),url=new URL(req.url()),p=url.pathname,json=(v,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(v)});
 if(p==='/api/agents')return json({agents,features:{local_windows:true,local_window_agents:['daxiaojie','hakimi']}});
 for(const a of agents){const base=bases[a.id];if(p===base&&req.method()==='GET')return json({enabled:true,connected:true,windows:url.searchParams.has('archived')?[]:windows[a.id]});
 if(p===base+'/events')return route.fulfill({contentType:'text/event-stream',body:'retry: 60000\nevent: connection\ndata: {"connected":true}\n\n'});
 if(p===base&&req.method()==='POST'){const w={id:'3'.repeat(32),agent_id:a.id,number:3,title:'新窗口',status:'ready',push_mode:'off'};windows[a.id].push(w);snapshots[w.id]={window:w,connected:true,turns:[],messages:[],pushes:[]};writes.push({agent:a.id,action:'create'});return json(snapshots[w.id],201);}
 if(p.startsWith(base+'/')){const [id,action]=p.slice(base.length+1).split('/'),s=snapshots[id];assert.equal(s.window.agent_id,a.id,'request crossed assistants');if(req.method()==='GET')return json(s);writes.push({agent:a.id,action,text:req.postDataJSON().text});if(action==='send'){s.turns.push({id:'turn',status:'completed'});s.messages.push({id:'result',sender:'bot',type:'text',text:'哈基米测试回复'});}return json(s);}}
 if(p==='/api/state')return json(state);if(p==='/api/links')return json({checks:[]});if(p==='/api/manager/credits')return json({status:'disabled',realms:{}});
 if(p==='/api/fish/state')return json({memory:{name:'小鱼'},pet:{ready:true},preferences:{},events:[]});if(p==='/api/fish/history')return json({messages:[]});
 if(p.startsWith('/api/agents/')){if(p.endsWith('/state'))return json({available:false,pending_setup:true,sessions:[],active:''});if(p.endsWith('/messages'))return json({messages:[]});if(p.endsWith('/events'))return route.fulfill({contentType:'text/event-stream',body:':keepalive\n\n'});return json({});}
 if(p.startsWith('/api/'))throw Error('Unexpected API '+p);
 const file=path.join(root,p==='/'?'index.html':p.slice(1));if(!fs.existsSync(file))return route.fulfill({status:404,body:''});let body=fs.readFileSync(file);if(file.endsWith('.html'))body=body.toString().replaceAll('{{TOKEN}}','fixture-token');return route.fulfill({contentType:{'.html':'text/html','.js':'application/javascript','.css':'text/css','.png':'image/png','.svg':'image/svg+xml'}[path.extname(file)]||'application/octet-stream',body});
 });
 await page.goto(origin+'/?view=hakimi');await page.locator('#hakimi.has-window-tabs').waitFor();await page.locator('#daxiaojie.has-window-tabs').waitFor({state:'attached'});
 const pick=async(id)=>{const section=page.locator('#'+id),bar=section.locator('.dax-window-tabbar');if(!await bar.isVisible())await page.locator('[data-window-agent='+id+'].dax-window-list-launcher').click();return section;};
 let section=await pick('hakimi');await section.getByRole('button',{name:'新建本地窗口',exact:true}).click();let input=page.locator('#hakimi-windows textarea');await input.fill('哈基米独立草稿');assert.equal(writes.length,0);
 await page.locator('[data-agent-nav][data-view=daxiaojie]').click();section=await pick('daxiaojie');await section.getByRole('button',{name:'新建本地窗口',exact:true}).click();await page.locator('#local-windows textarea').fill('大小姐独立草稿');
 await page.locator('[data-agent-nav][data-view=hakimi]').click();assert.equal(await input.inputValue(),'哈基米独立草稿');assert.equal(await page.locator('[data-window-agent=daxiaojie]:visible').count(),0);
 await page.reload();await page.locator('#hakimi.has-window-tabs').waitFor();input=page.locator('#hakimi-windows textarea');assert.equal(await input.inputValue(),'哈基米独立草稿');
 await page.locator('#hakimi-windows [data-send]').click();await page.waitForFunction(()=>document.querySelector('#hakimi-windows .lw-messages')?.textContent.includes('哈基米测试回复'));assert.deepEqual(writes.map(w=>w.agent),['hakimi','hakimi']);
 await page.locator('#chat-focus-toggle').click();assert(await page.locator('#hakimi-windows textarea').isVisible());assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.screenshot({path:path.join(output,'hakimi-'+width+'.png')});assert.deepEqual(errors,[]);await page.close();console.log(JSON.stringify({width,draftIsolation:true,refreshRestore:true,targetedSend:true,sharedFullscreen:true,pageErrors:errors}));
 }
 }finally{await browser.close();}})().catch(e=>{console.error(e);process.exitCode=1;});
