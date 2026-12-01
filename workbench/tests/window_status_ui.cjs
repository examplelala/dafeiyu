/* Browser-only fixtures: execution colours and reading the actual final reply. */
const fs=require('fs'),path=require('path'),assert=require('assert');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const root=path.resolve(__dirname,'../static'),origin='https://status.example.test';
const readKey='dafeiyu.local-windows.read.v1',viewsKey='dafeiyu.local-windows.views';
const ids=['a','b','c','d','e','f','1'].map(c=>c.repeat(32));
const state={settings:{enabled:false,model:'demo',fallback_enabled:false,fallback_models:[],budget_usd:3},items:[],reminders:[],runs:[],work_tasks:[],work_runs:[],notifications:[],task_schedules:[],progress_events:[],sync_jobs:[],auto:{tasks:[],turns:[]},task_view:{definitions:[],executions:[],execution_count:0},model_policy:{options:[],cooldowns:[]},tunnel:{status:'disabled'}};
const statuses=['completed','running','waiting','failed','ready','stopped','interrupted'];
function fixtures(){
 const windows=ids.map((id,i)=>({id,number:i+1,title:'状态验证 '+(i+1),status:'ready',push_mode:'off',latest_turn:i===4?null:{id:'turn-'+i,status:statuses[i]}}));
 const snapshots=Object.fromEntries(windows.map(w=>[w.id,{window:w,connected:true,cursor:1,pushes:[],permission:null,turns:w.latest_turn?[{...w.latest_turn}]:[],messages:[
  {id:'old-user',sender:'user',type:'text',text:'之前的提问'},
  {id:'old-reply',sender:'bot',type:'text',text:Array.from({length:100},(_,i)=>'历史消息第 '+(i+1)+' 行，用于验证翻阅历史时不会误清除未读提醒。').join('\n\n')},
  {id:'new-user',sender:'user',type:'text',text:'最新一轮提问'},
  {id:'result:'+w.latest_turn?.id,sender:'bot',type:'text',text:Array.from({length:30},(_,i)=>'最新回复第 '+(i+1)+' 行。').join('\n\n')},
 ]}]));
 return {windows,snapshots};
}
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});
 const reports=[];
 try{for(const width of (process.env.LOCAL_WINDOWS_WIDTHS||'1440,390').split(',').map(Number)){
  const context=await browser.newContext({viewport:{width,height:900}}),{windows,snapshots}=fixtures();let mutations=0,holdMessages=false,releases=[];const errors=[];
  await context.route('**/*',async route=>{
   const req=route.request(),url=new URL(req.url()),p=url.pathname,json=value=>route.fulfill({contentType:'application/json',body:JSON.stringify(value)});
   if(p.startsWith('/api/')&&req.method()!=='GET'){mutations++;throw Error('Read indicators must never mutate production or submit messages');}
   if(p==='/api/agents')return json({features:{local_windows:true},agents:[{id:'daxiaojie',name:'大小姐',avatar_url:'/brand.png'}]});
   if(p==='/api/local-windows')return json({enabled:true,connected:true,windows});
   if(p==='/api/local-windows/events')return route.fulfill({contentType:'text/event-stream',body:'retry: 60000\nevent: connection\ndata: {"connected":true}\n\n'});
   const match=p.match(/^\/api\/local-windows\/([a-f0-9]{32})(?:\/messages)?$/);
   if(match){if(holdMessages&&match[1]===ids[0])await new Promise(resolve=>releases.push(resolve));return json(snapshots[match[1]]);}
   if(p==='/api/state')return json(state);
   if(p==='/api/links')return json({checks:[]});if(p==='/api/manager/credits')return json({status:'disabled',realms:{}});
   if(p==='/api/fish/state')return json({memory:{name:'小鱼'},pet:{ready:true},preferences:{},events:[]});if(p==='/api/fish/history')return json({messages:[]});
   if(p.startsWith('/api/agents/')){if(p.endsWith('/state'))return json({available:true,sessions:[],active:''});if(p.endsWith('/messages'))return json({messages:[]});if(p.endsWith('/events'))return route.fulfill({contentType:'text/event-stream',body:'retry: 60000\n: keepalive\n\n'});}
   if(p.startsWith('/api/'))throw Error('Unexpected API '+p);
   const file=path.join(root,p==='/'?'index.html':p.slice(1));if(!fs.existsSync(file))return route.fulfill({status:404,body:''});
   const types={'.html':'text/html','.js':'application/javascript','.css':'text/css','.svg':'image/svg+xml','.png':'image/png'};
   let body=fs.readFileSync(file);if(file.endsWith('.html'))body=body.toString().replaceAll('{{TOKEN}}','fixture-token');
   return route.fulfill({contentType:types[path.extname(file)]||'application/octet-stream',body});
  });
  await context.addInitScript(({id,key})=>{
   const Native=window.EventSource;window.__statusStreams=[];window.EventSource=class extends Native{constructor(url,...args){super(url,...args);if(String(url).includes('/api/local-windows/events'))window.__statusStreams.push(this);}};
   if(!sessionStorage.getItem(key))sessionStorage.setItem(key,JSON.stringify({tabs:[],active:'main',positions:[[id,{top:0,bottom:false}]]}));
  },{id:ids[0],key:viewsKey});
  const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));page.setDefaultTimeout(15000);
  await page.goto(origin+'/?view=daxiaojie');await page.locator('#daxiaojie.has-window-tabs').waitFor();await page.bringToFront();
  const dot=(id=ids[0])=>page.locator('.lw-tab[data-tab-id="'+id+'"] .lw-dot');
  const log=()=>page.locator('.lw-pane[data-window-id="'+ids[0]+'"] .lw-messages');
  async function pick(target,id){if(!await target.locator('.dax-window-tabbar').isVisible())await target.getByRole('button',{name:'会话列表',exact:true}).click();await target.locator('.lw-tab[data-tab-id="'+id+'"] [role=tab]').click();}
  async function emit(){await page.evaluate(id=>window.__statusStreams.at(-1).dispatchEvent(new MessageEvent('changed',{data:JSON.stringify({window_id:id})})),ids[0]);}
  async function kind(expected){await page.waitForFunction(({id,expected})=>document.querySelector('.lw-tab[data-tab-id="'+id+'"] .lw-dot')?.classList.contains(expected),{id:ids[0],expected});}
  async function remainsUnread(){await page.waitForTimeout(700);assert(await dot().evaluate(n=>n.classList.contains('unread')&&!n.hidden),'green cleared before the latest reply was seen');}
  async function bottom(target=page){await target.locator('.lw-pane[data-window-id="'+ids[0]+'"] .lw-messages').evaluate(n=>{n.scrollTop=n.scrollHeight;});}
  await kind('unread');
  for(const [i,expected]of [[1,'running'],[2,'waiting'],[3,'failed'],[4,'none'],[5,'none'],[6,'failed']]){
   assert(await dot(ids[i]).evaluate((n,kind)=>n.classList.contains(kind),expected));
   assert.equal(await dot(ids[i]).getAttribute('hidden'),expected==='none'?'':null);
  }
  assert.equal(await dot().evaluate(n=>getComputedStyle(n).backgroundColor),'rgb(92, 155, 128)');
  assert.equal(await dot(ids[1]).evaluate(n=>getComputedStyle(n).backgroundColor),'rgb(110, 138, 202)');
  assert((await page.locator('.lw-tab[data-tab-id="'+ids[2]+'"] [role=tab]').getAttribute('title')).includes('等待审批或回答'));
  // Selecting, restoring a page, and looking at old history are all insufficient.
  await pick(page,ids[0]);await log().locator('[data-message-id="result:turn-0"]').waitFor();await remainsUnread();
  assert.equal(await log().evaluate(n=>Math.round(n.scrollTop)),0);
  await page.reload();await log().locator('[data-message-id="result:turn-0"]').waitFor();await remainsUnread();
  assert.equal(await log().evaluate(n=>Math.round(n.scrollTop)),0);
  await pick(page,ids[1]);await pick(page,ids[0]);await remainsUnread();assert.equal(await log().evaluate(n=>Math.round(n.scrollTop)),0);
  if(width<600){await page.getByRole('button',{name:'会话列表',exact:true}).click();await bottom();await remainsUnread();await log().evaluate(n=>{n.scrollTop=0;});await page.locator('.lw-list-close').click();await remainsUnread();}
  // A background page must keep its green dot, even when scrolled to the end.
  const cdp=await context.newCDPSession(page);await cdp.send('Emulation.setFocusEmulationEnabled',{enabled:false});
  const background=await context.newPage();await background.goto('about:blank');await background.bringToFront();
  await page.waitForFunction(()=>document.hidden||!document.hasFocus());await bottom();await remainsUnread();
  await background.close();await page.bringToFront();await kind('none');
  assert.equal(await dot().getAttribute('hidden'),'');
  await page.reload();await log().locator('[data-message-id="result:turn-0"]').waitFor();await kind('none');
  // Titles and arbitrary event-cursor increments are never new completion receipts.
  windows[0].title='只有标题变化';snapshots[ids[0]].cursor+=30;await emit();
  await page.waitForFunction(id=>document.querySelector('.lw-tab[data-tab-id="'+id+'"] .lw-tab-title')?.textContent==='只有标题变化',ids[0]);await kind('none');
  // Listing says a new reply completed, but its body hasn't loaded yet.
  holdMessages=true;windows[0].latest_turn={id:'turn-new',status:'completed'};await emit();await kind('unread');await remainsUnread();
  await log().evaluate(n=>{n.scrollTop=0;});
  snapshots[ids[0]].turns.push({...windows[0].latest_turn});snapshots[ids[0]].messages.push({id:'result:turn-new',sender:'bot',type:'text',text:'这是后来才加载出来的新回复。'});
  holdMessages=false;for(const release of releases)release();releases=[];
  await log().locator('[data-message-id="result:turn-new"]').waitFor();await remainsUnread();
  await page.evaluate(()=>{const dialog=document.createElement('dialog');dialog.id='read-test-dialog';dialog.textContent='遮住正文的测试弹窗';document.body.append(dialog);dialog.showModal();});
  await bottom();await remainsUnread();
  await page.evaluate(()=>document.getElementById('read-test-dialog').close());await kind('none');
  // A new completion lights green again; another tab can read it and sync the receipt.
  await log().evaluate(n=>{n.scrollTop=0;});windows[0].latest_turn={id:'turn-other-tab',status:'completed'};
  snapshots[ids[0]].turns.push({...windows[0].latest_turn});snapshots[ids[0]].messages.push({id:'result:turn-other-tab',sender:'bot',type:'text',text:'在另一个标签页查看的新结果。'});
  await emit();await kind('unread');await remainsUnread();
  const other=await context.newPage();await other.goto(origin+'/?view=daxiaojie');await other.locator('#daxiaojie.has-window-tabs').waitFor();await other.bringToFront();await pick(other,ids[0]);await bottom(other);
  await page.waitForFunction(({key,id})=>JSON.parse(localStorage.getItem(key)||'[]').some(([windowId,turns])=>windowId===id&&turns.includes('turn-other-tab')),{key:readKey,id:ids[0]});await kind('none');
  await other.close();await page.bringToFront();
  assert.equal(mutations,0);assert.deepEqual(errors,[]);
  reports.push({width,colours:true,openDoesNotMarkRead:true,historyPositionSurvivesReloadAndSwitch:true,backgroundDoesNotMarkRead:true,
   actualFinalReplyRequired:true,readReceiptPersists:true,titleAndProgressIgnored:true,newCompletionLightsAgain:true,crossTabReadSync:true,noMutations:true});
  await context.close();
 }console.log(JSON.stringify(reports));}finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
