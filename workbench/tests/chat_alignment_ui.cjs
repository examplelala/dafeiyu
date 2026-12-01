/* Geometry regressions use intercepted fixtures: no user chats, sends or model calls. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const root=path.resolve(__dirname,'../static'),origin='https://work.example.test',windowId='1'.repeat(32);
const state={settings:{enabled:false,model:'fixture'},items:[],reminders:[],runs:[],work_tasks:[],work_runs:[],notifications:[],task_schedules:[],progress_events:[],sync_jobs:[],auto:{tasks:[],turns:[]},task_view:{definitions:[],executions:[],execution_count:0},model_policy:{options:[],cooldowns:[]},tunnel:{status:'disabled'}};
const text='# 展示内容\n\n'+('这是一段用于核对聊天主栏位置与宽度的示例。').repeat(12);
const windowRow={id:windowId,number:1,title:'布局核对',status:'ready',push_mode:'off',latest_turn:{id:'t1',status:'completed'}};
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH});
 try{
  const reports=[];
  for(const width of (process.env.CHAT_ALIGNMENT_WIDTHS||'1920,1440,1150,390,320').split(',').map(Number)){
   const page=await browser.newPage({viewport:{width,height:1000}}),errors=[];page.setDefaultTimeout(12000);page.on('pageerror',e=>errors.push(e.message));
   await page.route('**/*',async route=>{
    const req=route.request(),p=new URL(req.url()).pathname;assert.equal(req.method(),'GET','layout checks must never mutate server state');
    const json=data=>route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
    if(p==='/api/state')return json(state);
    if(p==='/api/links')return json({checks:[]});
    if(p==='/api/manager/credits')return json({status:'disabled',realms:{}});
    if(p==='/api/agents')return json({features:{local_windows:true},agents:[{id:'daxiaojie',name:'大小姐',avatar_url:'/brand.png'},{id:'inbox',name:'文本箱',text_only:true,avatar_url:'/inbox-avatar.png'}]});
    if(p==='/api/fish/state')return json({memory:{name:'小鱼'},pet:{ready:true},preferences:{},events:[]});
    if(p==='/api/fish/history')return json({messages:[{role:'assistant',content:text}]});
    if(p.endsWith('/events'))return route.fulfill({contentType:'text/event-stream',body:'retry: 60000\nevent: connection\ndata: {"connected":true}\n\n'});
    if(p==='/api/local-windows')return json({enabled:true,connected:true,windows:[windowRow]});
    if(p==='/api/local-windows/'+windowId+'/messages')return json({window:windowRow,connected:true,cursor:1,messages:[{id:'reply',sender:'bot',type:'text',text}],turns:[{id:'t1',status:'completed'}],pushes:[],permission:null});
    if(/^\/api\/agents\/[^/]+\/state$/.test(p))return json({available:true,sessions:[],active:'',text_only:p.includes('inbox'),open_url:'https://example.invalid'});
    if(/^\/api\/agents\/[^/]+\/messages$/.test(p))return json({messages:p.includes('inbox')?[{id:'reply',sender:'user',type:'text',text}]:[{id:'plain-card',sender:'bot',type:'card',card:{markdown:text}},{id:'reply-card',sender:'bot',type:'card',parent:'user-message',card:{markdown:text}}]});
    if(p.startsWith('/api/'))throw Error('Unexpected API '+p);
    const file=path.join(root,p==='/'?'index.html':p.slice(1));if(!fs.existsSync(file))return route.fulfill({status:404,body:''});
    const types={'.html':'text/html','.js':'application/javascript','.css':'text/css','.svg':'image/svg+xml','.png':'image/png'};
    let body=fs.readFileSync(file);if(file.endsWith('.html'))body=body.toString().replaceAll('{{TOKEN}}','fixture-token');return route.fulfill({contentType:types[path.extname(file)]||'application/octet-stream',body});
   });
   await page.goto(origin+'/?view=fish');await page.locator('#daxiaojie.has-window-tabs').waitFor({state:'attached'});
   async function settle(){await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));}
   async function select(view){
    await page.evaluate(view=>window.Workbench.show(view==='local'?'daxiaojie':view),view);
    if(view==='local'){
     if(!await page.locator('.dax-window-tabbar').isVisible())await page.getByRole('button',{name:'会话列表',exact:true}).click();
     await page.locator('.lw-local-tabs [role=tab]').first().click();await page.locator('.lw-pane').waitFor();
    }else if(view==='daxiaojie'){
     if(!await page.locator('.dax-window-tabbar').isVisible())await page.getByRole('button',{name:'会话列表',exact:true}).click();
     await page.locator('.lw-main-tab [role=tab]').click();
    }
    await settle();
   }
   async function geometry(view){
    const selector=view==='fish'?'#fish .chat-conversation':view==='inbox'?'#inbox .chat-conversation':view==='local'?'.lw-pane':'#daxiaojie .agent-layout .chat-conversation';
    return page.locator(selector).evaluate(n=>Object.fromEntries([['frame',n],['messages',n.querySelector('.chat-messages')],['composer',n.querySelector('.chat-composer')]].map(([key,node])=>{const r=node.getBoundingClientRect();return [key,{x:r.x,y:r.y,width:r.width,height:r.height}];})));
   }
   async function replyGeometry(view){
    const selector=view==='fish'?'#fish .message.assistant':view==='local'?'.lw-pane .agent-msg:not(.user)':'#daxiaojie .agent-layout .agent-msg:not(.user)';
    await page.locator(selector).first().waitFor({state:'attached'});
    return page.locator(selector).evaluateAll(rows=>rows.map(row=>{const r=row.getBoundingClientRect(),body=row.querySelector('.agent-card-body .markdown-body,.message-body'),style=getComputedStyle(body);return {x:r.x,width:r.width,text:body.clientWidth-parseFloat(style.paddingLeft)-parseFloat(style.paddingRight)};}));
   }
   function same(actual,expected,label){for(const name of ['frame','messages','composer'])for(const prop of ['x','y','width','height'])assert(Math.abs(actual[name][prop]-expected[name][prop])<1.5,`${width} ${label} ${name}.${prop}: ${JSON.stringify({actual,expected})}`);}
   for(const collapsed of [false,true]){
    if(collapsed)await page.evaluate(()=>window.WorkbenchNavigation.collapse());await settle();
    for(const full of [false,true]){
     await page.evaluate(full=>window.WorkbenchChatFocus.set(full),full);await select('fish');const fish=await geometry('fish'),fishReply=(await replyGeometry('fish'))[0];
     if(!full&&!await page.evaluate(()=>document.body.classList.contains('chat-side-rails'))){
      await page.getByRole('button',{name:'小鱼设置',exact:true}).click();assert(await page.locator('#fish-aside').isVisible());same(await geometry('fish'),fish,'fish settings overlay');await page.getByRole('button',{name:'小鱼设置',exact:true}).click();
     }
     for(const view of ['daxiaojie','local','inbox']){
      await select(view);const current=await geometry(view);same(current,fish,`${full?'full':'normal'} ${collapsed?'collapsed-nav':'expanded-nav'} ${view}`);
      if(view==='daxiaojie'){
       const [plain,reply]=await replyGeometry(view);assert(plain&&reply,'main-channel fixture must include a real Feishu parent reply');
       assert(Math.abs(reply.x-plain.x)<1&&Math.abs(reply.width-plain.width)<1,'Feishu parent replies must not gain another indent or narrower width');
       if(width>600)assert(Math.abs(reply.text-fishReply.text)<=3,'main-channel reply text is narrower than the fish reading baseline');
      }
      if(view==='local'&&width>600)assert(Math.abs((await replyGeometry(view))[0].text-fishReply.text)<=3,'local reading width changed');
      if(!full){
       const link=await page.locator('.chat-avatar-connector').evaluate(n=>{const r=n.getBoundingClientRect(),tab=document.querySelector('#section-navigation .section-link[aria-current=page]').getBoundingClientRect();return {hidden:n.hidden,agent:n.dataset.agent,center:r.x+r.width/2,avatarCenter:tab.x+tab.width/2,bottom:r.bottom};});
       assert(!link.hidden);assert.equal(link.agent,view==='local'?'daxiaojie':view);assert(Math.abs(link.center-link.avatarCenter)<1.5);assert(Math.abs(link.bottom-current.frame.y)<1.5);
       if(view==='local'&&await page.evaluate(()=>document.body.classList.contains('chat-side-rails'))){const rail=await page.locator('.dax-window-rail').boundingBox();assert(rail.x>=current.frame.x+current.frame.width,'window choices must stay to the right of the original fish frame');}
      }
     }
     assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    }
    await page.evaluate(()=>window.WorkbenchChatFocus.set(false));
   }
   assert.deepEqual(errors,[]);reports.push({width,normalAlignment:true,fullscreenAlignment:true,navigationResize:true,pageErrors:[]});
   if(width===1440){await select('inbox');const output=path.resolve(__dirname,'../worker-state/chat-alignment');fs.mkdirSync(output,{recursive:true});await page.screenshot({path:path.join(output,'normal-inbox.png')});await select('local');await page.screenshot({path:path.join(output,'normal-local.png')});}
   await page.close();
  }
  console.log(JSON.stringify(reports));
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
