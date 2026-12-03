'use strict';
// Independent window selection is a browser view preference, never an engine active pointer.
(()=>{
function assistantWindows(agentId,rootId,base){
const agentName=agentId==='hakimi'?'哈基米':'大小姐';
const storagePrefix=agentId==='daxiaojie'?'dafeiyu.local-windows':'dafeiyu.'+agentId+'.windows';
const root=document.getElementById(rootId);if(!root)return;
const token=document.querySelector('meta[name=reminder-token]').content;
const activeStates=['sending','accepted','running','waiting','unknown','stopping'];
const labels={draft:'尚未开始',creating:'创建待核对',ready:'可发送',sending:'提交中',accepted:'已接收',running:'进行中',waiting:'待审批',completed:'已完成',failed:'未完成',stopped:'已停止',stopping:'正在停止',unknown:'发送待核对',interrupted:'已中断'};
const pushLabels={off:'推送关闭',manual:'推送关闭',auto:'推送开启'};
let enabled=false,connected=false,windows=[],archivedWindows=[],active='main',tabs=[],source=null,refreshTimer=null,booted=false,creating=false,archiveView=false,streamError=false;
const pendingWindows=new Map(),progressOpen=new Set();let draftNumber=0;
const stopRequests=new Set();
const imagePreviews=new WeakMap();
const dirtyWindows=new Set(),panes=new Map(),snapshots=new Map(),drafts=new Map(),attachments=new Map(),inFlight=new Set(),seen=new Map(),windowLoads=new Map(),olderLoads=new Map();
let refreshing=null,refreshAgain=false,lastPoll=0,firstSnapshot=null;
const readKey=storagePrefix+'.read.v1',positions=new Map();let viewSaveTimer=null;
function mergeSeen(raw){try{const saved=JSON.parse(raw||'[]');if(!Array.isArray(saved))return;for(const entry of saved.slice(-500)){if(!Array.isArray(entry))continue;const [id,turns]=entry;if(!/^[a-f0-9]{32}$/.test(id)||!Array.isArray(turns))continue;const ids=new Set([...(seen.get(id)||[]),...turns.filter(turn=>typeof turn==='string'&&turn.length>0&&turn.length<=128)]);seen.set(id,new Set([...ids].slice(-20)));}}catch{}}
try{mergeSeen(localStorage.getItem(readKey));}catch{}
try{const saved=JSON.parse(sessionStorage.getItem(storagePrefix+'.views')||'{}');tabs=saved.tabs||[];active=saved.active||'main';draftNumber=Number(saved.draftNumber)||0;for(const key of saved.progressOpen||[])progressOpen.add(key);for(const w of saved.pending||[]){if(!/^draft-[a-f0-9]{32}$/.test(w.id))continue;w.provisional=true;if(!w.customTitle&&/^新(?:新窗口|窗口\s*\d+)$/.test(w.title||''))w.title='新窗口';w.status='ready';if(w.creating)w.creationUnknown=true;w.creating=false;pendingWindows.set(w.id,w);snapshots.set(w.id,{window:w,turns:[],messages:[],pushes:[],cursor:0});}}catch{}
try{for(const [id,position] of JSON.parse(sessionStorage.getItem(storagePrefix+'.views')||'{}').positions||[]){if(typeof id==='string'&&Number.isFinite(position?.top)&&position.top>=0)positions.set(id,{top:position.top,bottom:!!position.bottom});}}catch{}
const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
function button(text,fn,cls=''){const b=el('button',cls,text);b.type='button';if(fn)b.addEventListener('click',fn);return b;}
function save(){try{sessionStorage.setItem(storagePrefix+'.views',JSON.stringify({tabs,active,pending:[...pendingWindows.values()],draftNumber,progressOpen:[...progressOpen].slice(-500),positions:[...positions].slice(-100)}));}catch{}}
function savePosition(){if(!viewSaveTimer)viewSaveTimer=setTimeout(()=>{viewSaveTimer=null;save();},150);}
function draft(id,value){if(value!==undefined){drafts.set(id,value);try{sessionStorage.setItem(storagePrefix+'.draft.'+id,value);}catch{}}if(!drafts.has(id)){try{drafts.set(id,sessionStorage.getItem(storagePrefix+'.draft.'+id)||'');}catch{drafts.set(id,'');}}return drafts.get(id);}
function error(text){const notice=workspace?.querySelector('.lw-notice')||root.querySelector('.lw-notice');if(!notice)return;notice.textContent=text||'';notice.hidden=!text;requestAnimationFrame(fitHeight);}
let quotaBusy=false;
async function refreshQuota(){
 if(agentId!=='hakimi'||quotaBusy)return;
 quotaBusy=true;
 try{window.WorkbenchFooter?.applyQuota(await api('/quota'));}catch(e){}
 finally{quotaBusy=false;}
}
async function api(path='',body,method){const response=await fetch(base+path,{method:method||(body===undefined?'GET':'POST'),headers:{'Content-Type':'application/json','X-Reminder-Token':token},...(body!==undefined?{body:JSON.stringify(body)}:{})});let value;try{value=await response.json();}catch{throw Error('窗口服务暂时不可用');}if(!response.ok)throw Object.assign(Error(value.error||'操作未完成'),{status:response.status});return value;}
function byId(id){return pendingWindows.get(id)||windows.find(w=>w.id===id)||archivedWindows.find(w=>w.id===id);}
let assistant=null,workspace=null,phoneLayout=null,phoneHistory=null,tabbar=null,menu=null,rail=null,actionBar=null,pushToggle=null,archiveButton=null,stopButton=null,listLauncher=null,listBackdrop=null;
let pushBusy=false,archiveBusy=false;
function visible(){return !!assistant&&!assistant.hidden&&!document.hidden;}
function selected(){if(active==='main')return [];return [active];}
function state(w){return w.provisional?(w.creationUnknown?'unknown':w.creating?'creating':'draft'):w.latest_turn?.status||w.status;}
function indicator(w){const value=state(w);if(['sending','accepted','running','stopping'].includes(value))return {kind:'running',label:labels[value]};if(['waiting','unknown','creating'].includes(value))return {kind:'waiting',label:value==='waiting'?'等待审批或回答':labels[value]};if(['failed','interrupted'].includes(value))return {kind:'failed',label:value==='failed'?'执行失败，需要留意':'执行中断，需要留意'};if(value==='completed'&&w.latest_turn?.id&&!seen.get(w.id)?.has(w.latest_turn.id))return {kind:'unread',label:'已完成，有结果待查看'};return {kind:'none',label:value==='completed'?'已完成，已查看':labels[value]||'可发送'};}
function identifier(w){return w.provisional?'新':String(w.number).padStart(2,'0');}
function windowLabel(w){return w.provisional?w.title:identifier(w)+' · '+w.title;}
function url(id,replace=false){const u=new URL(location.href);u.pathname='/';u.search='';u.searchParams.set('view',agentId);if(id&&id!=='main')u.searchParams.set('window',id);if(u.href!==location.href)history[replace?'replaceState':'pushState']({},'',u);}
function setArchiveView(on){archiveView=on;if(menu)menu.hidden=!on;if(tabbar)tabbar.hidden=on;rail?.classList.toggle('showing-archived',on);const title=rail?.querySelector('.lw-drawer-title');if(title)title.textContent=on?'已归档':'会话列表';rail?.querySelector('.lw-archive-toggle')?.setAttribute('aria-expanded',String(on));}
function closeMenu(){assistant?.classList.remove('window-list-open');listLauncher?.setAttribute('aria-expanded','false');if(listBackdrop)listBackdrop.hidden=true;setArchiveView(false);requestAnimationFrame(checkSelected);}
function select(id,navigate=true){if(id!=='main'&&!byId(id))return;active=id;if(id!=='main'&&!tabs.includes(id))tabs.push(id);if(navigate)url(id);closeMenu();save();renderLayout();if(id!=='main')refreshWindow(id);}
function closeTab(id){if(id==='main')return;closeMenu();const w=pendingWindows.get(id);if(w&&!w.creating&&!w.creationUnknown&&!w.customTitle&&!draft(id).trim()&&!(attachments.get(id)||[]).length){pendingWindows.delete(id);snapshots.delete(id);drafts.delete(id);seen.delete(id);try{sessionStorage.removeItem(storagePrefix+'.draft.'+id);}catch{}panes.get(id)?.resizeObserver?.disconnect();panes.get(id)?.root.remove();panes.delete(id);}const index=tabs.indexOf(id);tabs=tabs.filter(x=>x!==id);if(active===id)active=tabs[Math.max(0,index-1)]||'main';save();url(active,true);renderLayout();if(active!=='main')refreshWindow(active);}
function createWindow(){
 const id='draft-'+crypto.randomUUID().replaceAll('-',''),w={id,number:++draftNumber,title:'新窗口',status:'ready',push_mode:'off',provisional:true};
 pendingWindows.set(id,w);snapshots.set(id,{window:w,turns:[],messages:[],pushes:[],cursor:0});archiveView=false;select(id);panes.get(id)?.q('textarea').focus();
}
function promoteWindow(id,snapshot){
 const target=snapshot.window.id,text=draft(id),images=attachments.get(id);snapshots.set(target,snapshot);windows=windows.filter(w=>w.id!==target);windows.push(snapshot.window);
 draft(target,text);if(images)attachments.set(target,images);tabs=tabs.map(tab=>tab===id?target:tab);pendingWindows.delete(id);snapshots.delete(id);drafts.delete(id);attachments.delete(id);windowLoads.delete(id);
 try{sessionStorage.removeItem(storagePrefix+'.draft.'+id);}catch{}
 const old=panes.get(id);old?.resizeObserver?.disconnect();old?.root.remove();panes.delete(id);inFlight.add(target);
 if(active===id){active=target;url(target,true);}save();renderLayout();return target;
}
function renderMessage(id,message){
 const info=window.WorkbenchAgents?.agents.find(agent=>agent.id===agentId)||{id:agentId,name:agentName};
 const view={info,imageMissing:'图片暂时无法显示，可点击图片链接重新打开'};
 const row={...message,images:[],previews:message.images||[]};let body;
 if(message.type==='progress')body=progressCard(id,message);
 else if(message.type==='card')row.card={title:message.card?.title??'',color:message.card?.color||'blue',markdown:message.text??message.card?.markdown??''};
 // Feishu wraps ordinary cc-connect replies in headerless Markdown cards.
 // Bridge sends the same reply as text; normalize the envelope before rendering.
 else if(message.type==='text'&&message.sender!=='user'){row.type='card';row.card={markdown:message.text||''};}
 else if(message.type==='image'){row.type='text';row.text='';row.previews=[message.url,...row.previews];}
 else if(message.type==='file'){body=el('div','agent-text');const link=el('a','',message.text||'附件');link.href=message.url;link.download='';body.append(link);}
 const node=AgentChatMessages.render(view,row,{body,complete:!message.id.startsWith('preview:'),copy:message.type!=='progress'});
 if(message.type==='progress')node.classList.add('lw-progress-message');
 node.dataset.messageId=message.id;return node;
}
function shell(){
 assistant=document.getElementById(agentId);phoneLayout=assistant?.querySelector('.agent-layout');if(!phoneLayout)return false;
 assistant.classList.add('has-window-tabs');document.body.classList.add('dax-window-tabs-enabled');root.classList.remove('view');root.hidden=true;
 workspace=el('div','dax-window-workspace');rail=el('aside','dax-window-rail lw-drawer');rail.setAttribute('aria-label','会话列表');rail.id=agentId+'-window-list';tabbar=el('div','dax-window-tabbar');
 const heading=el('div','lw-drawer-heading');heading.append(el('strong','lw-drawer-title','会话列表'),button('×',closeMenu,'lw-list-close'));heading.querySelector('button').setAttribute('aria-label','关闭会话列表');
 tabbar.innerHTML='<button type="button" class="lw-new lw-tab-new" aria-label="新建本地窗口" title="新建本地窗口">＋ 新建窗口</button><div class="lw-tabs" role="tablist" aria-label="窗口列表"><p class="lw-list-loading" role="status">正在读取会话…</p></div>';
 const tools=el('div','lw-tab-tools');tools.innerHTML='<button type="button" class="lw-archive-toggle" aria-label="已归档窗口" aria-expanded="false">已归档<span aria-hidden="true">›</span></button>';
 menu=el('div','lw-window-menu');menu.hidden=true;menu.innerHTML='<div class="lw-group"><button type="button" class="lw-menu-close" aria-label="返回会话列表">← 返回会话列表</button></div><div class="lw-window-list"></div><p class="lw-help">移出归档后，可在原窗口继续聊天。</p>';
 root.innerHTML='<div class="lw-layout"><div class="lw-workspace"><div class="lw-top"><span class="lw-session-chip" data-window-title hidden></span><span class="lw-connection" role="status"></span></div><p class="lw-notice" role="alert" hidden></p><div class="lw-panes"></div></div></div>';
 assistant.insertBefore(workspace,phoneLayout);rail.append(heading,tabbar,tools,menu);workspace.append(rail,phoneLayout,root);rail.append(root.querySelector('.lw-notice'));
 // The existing main-channel session controls live inside the shared list.
 // Keep their original handlers, but remove the second menu entrance.
 const phonePanel=phoneLayout.querySelector('.agent-aside .panel');
 if(phonePanel){phoneHistory=el('details','lw-phone-history');phoneHistory.append(el('summary','','手机同步的历史会话'),phonePanel);tabbar.append(phoneHistory);phonePanel.querySelector('h2').classList.add('sr-only');phonePanel.querySelector('[data-new-session]').textContent='新建手机同步会话';phonePanel.querySelector('.aside-hint').textContent='切换仅影响手机同步主通道。';}
 if(phoneHistory)phoneHistory.addEventListener('toggle',()=>{if(phoneHistory.open)requestAnimationFrame(()=>{if(phoneHistory.open&&!phoneHistory.hidden&&phoneHistory.getClientRects().length)phoneHistory.scrollIntoView({block:'start',behavior:'auto'});});});
 for(const selector of ['[data-sessions-open]','[data-sessions-toggle]','[data-new-session-quick]'])assistant.querySelectorAll(selector).forEach(node=>{node.hidden=true;node.classList.add('lw-replaced-control');});
 tabbar.querySelector('[role=tablist]').setAttribute('aria-orientation','vertical');
 listBackdrop=button('',closeMenu,'dax-window-list-backdrop');listBackdrop.hidden=true;listBackdrop.setAttribute('aria-label','关闭窗口列表');workspace.prepend(listBackdrop);
 listLauncher=button('',()=>{const open=!assistant.classList.contains('window-list-open');closeMenu();assistant.classList.toggle('window-list-open',open);listLauncher.setAttribute('aria-expanded',String(open));listBackdrop.hidden=!open;},'dax-window-list-launcher');listLauncher.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16"/></svg>';listLauncher.dataset.windowAgent=agentId;listLauncher.setAttribute('aria-controls',rail.id);listLauncher.setAttribute('aria-label','会话列表');listLauncher.setAttribute('aria-expanded','false');listLauncher.title='会话列表';rail.setAttribute('aria-label','会话列表');document.querySelector('#chat-focus-toggle').before(listLauncher);

 actionBar=el('div','dax-window-actions');actionBar.dataset.windowAgent=agentId;actionBar.setAttribute('aria-label',agentName+'当前窗口操作');actionBar.hidden=true;
 pushToggle=button('',togglePush,'dax-window-action dax-window-push');pushToggle.setAttribute('role','switch');pushToggle.setAttribute('aria-label','结果推送');pushToggle.setAttribute('aria-checked','false');
 pushToggle.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="6" width="20" height="12" rx="6"/><circle class="dax-push-thumb" cx="8" cy="12" r="3"/></svg>';
 archiveButton=button('',()=>byId(active)?.archived?restoreWindow(active):archiveCurrent(),'dax-window-action dax-window-archive');archiveButton.setAttribute('aria-label','归档窗口');archiveButton.title='归档窗口';
 archiveButton.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 4h18v4H3zM5 8v12h14V8M9 12h6"/></svg>';
 stopButton=button('',stopCurrent,'dax-window-action dax-window-stop');stopButton.setAttribute('aria-label','停止任务');stopButton.hidden=true;
 stopButton.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="7" y="7" width="10" height="10" rx="1.5" fill="currentColor"/></svg>';
 actionBar.append(pushToggle,stopButton,archiveButton);document.querySelector('#chat-focus-toggle').before(actionBar);

 tabbar.querySelector('.lw-new').onclick=createWindow;
 tools.querySelector('.lw-archive-toggle').onclick=async()=>{setArchiveView(true);try{await refresh();}catch(e){error(e.message);}};
 menu.querySelector('.lw-menu-close').onclick=()=>{setArchiveView(false);tools.querySelector('.lw-archive-toggle').focus({preventScroll:true});};
 document.addEventListener('keydown',e=>{if(e.key==='Escape')closeMenu();});
 tabbar.querySelector('.lw-tabs').addEventListener('keydown',e=>{if(!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End'].includes(e.key)||!e.target.matches('[role=tab]'))return;e.preventDefault();const buttons=[...tabbar.querySelectorAll('[role=tab]')];let i=buttons.indexOf(e.target);i=e.key==='Home'?0:e.key==='End'?buttons.length-1:(i+(['ArrowRight','ArrowDown'].includes(e.key)?1:-1)+buttons.length)%buttons.length;buttons[i].click();buttons[i].focus();});
 new ResizeObserver(()=>requestAnimationFrame(fitHeight)).observe(tabbar);
 new MutationObserver(()=>requestAnimationFrame(fitHeight)).observe(document.documentElement,{attributes:true,attributeFilter:['class']});
 return true;
}

function list(){
 if(!menu)return;syncActions();const host=menu.querySelector('.lw-window-list');host.replaceChildren();const items=archivedWindows;
 for(const w of items){const entry=el('div','lw-archived-entry'),b=button('',()=>select(w.id),'lw-window'+(w.id===active?' selected':''));b.dataset.windowId=w.id;if(!w.provisional)b.append(el('span','lw-number',identifier(w)));const info=el('span','lw-window-info');info.append(el('strong','',w.title),el('small','','已归档 · 点击查看记录'));b.append(info);const restore=button('移出归档',()=>restoreWindow(w.id),'lw-restore');restore.setAttribute('aria-label','移出归档：'+w.title);restore.disabled=archiveBusy;entry.append(b,restore);host.append(entry);}
 if(!items.length)host.append(el('p','lw-empty-hint','还没有已归档窗口'));
 tabbar.querySelector('.lw-new').disabled=creating;
 root.querySelector('.lw-connection').textContent=connected?'已连接 · 独立会话':'Bridge 未连接 · 草稿保留，暂停发送';
}
function fitConversationWidth(pane){
 if(!pane.root.isConnected||!pane.root.clientWidth)return;
 const style=getComputedStyle(pane.q('.lw-messages'));
 for(const [name,value]of[['--lw-progress-start',style.paddingLeft],['--lw-progress-end',style.paddingRight]])if(pane.root.style.getPropertyValue(name)!==value)pane.root.style.setProperty(name,value);
}
function syncLatest(pane){
 const log=pane.q('.lw-messages');if(!pane.root.isConnected||!log.clientHeight||pane.restoring)return;
 pane.scroll=log.scrollTop;pane.atBottom=log.scrollHeight-log.scrollTop-log.clientHeight<90;pane.q('.lw-latest').hidden=pane.atBottom;
 positions.set(pane.root.dataset.windowId,{top:pane.scroll,bottom:pane.atBottom});savePosition();checkRead(pane);
}
function replyVisible(pane){
 const id=pane.root.dataset.windowId,w=byId(id),s=snapshots.get(id),turn=s?.turns.at(-1);
 if(!visible()||!document.hasFocus()||active!==id||root.hidden||pane.restoring||!pane.root.isConnected||!turn||turn.status!=='completed'||w?.latest_turn?.id!==turn.id||seen.get(id)?.has(turn.id))return false;
 if(!listBackdrop.hidden||document.querySelector('dialog[open]'))return false;
 const log=pane.q('.lw-messages'),reply=[...log.children].find(row=>row.dataset.messageId==='result:'+turn.id);if(!reply||!log.clientHeight)return false;
 if([...reply.querySelectorAll('img')].some(img=>!img.complete))return false;
 const viewport=log.getBoundingClientRect(),box=reply.getBoundingClientRect(),top=Math.max(0,viewport.top),bottom=Math.min(innerHeight,viewport.bottom);
 // The end of the final reply must actually be inside the visible reading area.
 return bottom>top&&box.bottom<=bottom+1&&box.bottom>top+16&&box.top<bottom-16;
}
function checkRead(pane){
 if(!replyVisible(pane)){clearTimeout(pane.readTimer);pane.readTimer=null;return;}
 const id=pane.root.dataset.windowId,turn=snapshots.get(id).turns.at(-1).id;
 if(pane.readTimer)return;pane.readTimer=setTimeout(()=>{pane.readTimer=null;if(snapshots.get(id)?.turns.at(-1)?.id!==turn||!replyVisible(pane))return;
  try{mergeSeen(localStorage.getItem(readKey));}catch{}const turns=seen.get(id)||new Set();turns.add(turn);seen.delete(id);seen.set(id,new Set([...turns].slice(-20)));
  try{localStorage.setItem(readKey,JSON.stringify([...seen].slice(-500).map(([windowId,ids])=>[windowId,[...ids]])));}catch{}renderTabs();
 },500);
}
function restorePosition(pane){requestAnimationFrame(()=>{
 const log=pane.q('.lw-messages');if(!pane.root.isConnected||!log.clientHeight||!pane.rendered)return;
 if(pane.historyAnchor){const anchor=[...log.children].find(row=>row.dataset.messageId===pane.historyAnchor.id);if(anchor)log.scrollTop+=anchor.getBoundingClientRect().top-pane.historyAnchor.top;pane.historyAnchor=null;}
 else log.scrollTop=pane.atBottom?log.scrollHeight:pane.scroll;
 pane.restoring=false;syncLatest(pane);
});}
function fitHeight(){if(!visible())return;if(listBackdrop&&!listBackdrop.hidden&&(document.documentElement.classList.contains('chat-focus')?innerWidth>=1280:document.body.classList.contains('chat-side-rails'))){assistant.classList.remove('window-list-open');listBackdrop.hidden=true;listLauncher.setAttribute('aria-expanded','false');}assistant.style.removeProperty('--dax-phone-height');assistant.style.removeProperty('--lw-pane-height');root.style.setProperty('--lw-title-height',(root.querySelector('.lw-top')?.getBoundingClientRect().height||0)+'px');selected().forEach(id=>{updateButtons(id);const pane=panes.get(id);if(pane)fitConversationWidth(pane);});}
function renderTabs(){
 const items=[...pendingWindows.values()].sort((a,b)=>b.number-a.number).concat([...windows].sort((a,b)=>String(b.updated_at||b.created_at||'').localeCompare(String(a.updated_at||a.created_at||''))||b.number-a.number));
 const chosen=byId(active);if(chosen&&chosen.archived&&!items.some(w=>w.id===active))items.push(chosen);
 const host=tabbar.querySelector('.lw-tabs'),signature=JSON.stringify([active,items.map(w=>[w.id,w.title,state(w),indicator(w).kind,tabs.includes(w.id)])]);
 if(host.dataset.signature===signature)return;const scroll=host.querySelector('.lw-local-tabs')?.scrollTop||0;host.dataset.signature=signature;host.replaceChildren();
 const main=el('div','lw-tab lw-main-tab'+(active==='main'?' selected':'')),mainButton=button('',()=>select('main'));mainButton.setAttribute('role','tab');mainButton.dataset.tabId='main';mainButton.setAttribute('aria-selected',String(active==='main'));mainButton.title='手机与网页同步的主通道';mainButton.setAttribute('aria-label','手机同步主通道');mainButton.append(el('span','lw-tab-code','主'),el('span','lw-tab-icon','📱'),el('span','','手机同步'),el('span','lw-pinned-label','主通道'));main.append(mainButton);host.append(main);
 const localTabs=el('div','lw-local-tabs');localTabs.setAttribute('aria-label','独立窗口');host.append(el('p','lw-list-section','独立窗口'),localTabs);
 for(const w of items){
  const id=w.id,wrap=el('div','lw-tab'+(id===active?' selected':''));wrap.dataset.tabId=id;
  const status=indicator(w),b=button('',()=>select(id));b.setAttribute('role','tab');b.dataset.tabId=id;b.setAttribute('aria-selected',String(id===active));b.title=w.title+' · '+status.label;b.setAttribute('aria-label',windowLabel(w)+' · '+status.label);
  const dot=el('span','lw-dot '+status.kind);dot.hidden=status.kind==='none';dot.title=status.label;dot.setAttribute('aria-hidden','true');
  b.append(el('span','lw-tab-code',identifier(w)),dot,el('span','lw-tab-title',w.title));wrap.append(b);
  if(w.provisional&&tabs.includes(id)){const close=button('×',()=>closeTab(id),'lw-tab-close');close.setAttribute('aria-label','关闭 '+w.title+' 页面，保留会话和聊天记录');close.title='关闭页面，保留会话和聊天记录';wrap.append(close);}
  wrap.addEventListener('auxclick',e=>{if(w.provisional&&e.button===1){e.preventDefault();closeTab(id);}});localTabs.append(wrap);
 }
 localTabs.scrollTop=scroll;
 if(!items.length)localTabs.append(el('p','lw-empty-hint','点击“新建窗口”开始会话。'));
}

function syncSessionChip(){
 const chip=root.querySelector('[data-window-title]');if(!chip)return;
 const w=byId(active);
 if(active==='main'){chip.hidden=false;chip.textContent='手机同步';chip.title='手机同步主会话';}
 else if(w){const title=w.title||windowLabel(w);chip.hidden=false;chip.textContent=title;chip.title=title;}
 else chip.hidden=true;
}
function renderLayout(){
 if(!workspace)return;tabs=tabs.filter(id=>byId(id));if(active!=='main'&&!byId(active))active='main';list();renderTabs();
 const phone=active==='main';root.hidden=phone;phoneLayout.hidden=!phone;assistant.dataset.windowTab=phone?'main':'local';syncSessionChip();root.style.setProperty('--lw-title-height',(root.querySelector('.lw-top')?.getBoundingClientRect().height||0)+'px');
 if(phoneHistory){phoneHistory.hidden=!phone;if(!phone)phoneHistory.open=false;}
 if(!phone){assistant.classList.remove('aside-expanded');assistant.querySelectorAll('[aria-controls="agent-sessions-'+agentId+'"]').forEach(n=>n.setAttribute('aria-expanded','false'));}
 window.WorkbenchChatFocus?.refresh();
 if(!phone){const body=root.querySelector('.lw-panes');const wanted=[active];for(const child of [...body.children])if(!wanted.includes(child.dataset.windowId)){const old=panes.get(child.dataset.windowId);if(old)syncLatest(old);child.remove();}for(const id of wanted){if(!byId(id))continue;let pane=panes.get(id);if(!pane){pane=makePane(id);panes.set(id,pane);}if(pane.root.parentNode!==body){pane.restoring=true;body.append(pane.root);}updatePane(id);}}
 save();requestAnimationFrame(fitHeight);
}
function makePane(id){
 const node=el('section','lw-pane agent-conversation chat-conversation');node.dataset.windowId=id;
 node.innerHTML='<div class="lw-message-wrap agent-messages-wrap chat-history"><div class="lw-messages agent-messages chat-messages" role="log" aria-label="窗口聊天记录" aria-live="polite" aria-relevant="additions text"></div><button type="button" class="lw-latest latest-message" hidden>回到最新 ↓</button></div><form class="lw-composer agent-composer chat-composer"><div class="lw-attachments agent-attachments" hidden></div><label class="sr-only">发送到此窗口</label><textarea rows="1" maxlength="32000"></textarea><div class="lw-compose-foot composer-foot"><button type="button" class="lw-attach agent-attach" aria-label="添加图片" title="添加图片"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="9" cy="10" r="1.6"/><path d="m4 18 5-5 3.5 3.5L16 13l4 4"/></svg></button><input type="file" accept="image/png,image/jpeg,image/gif,image/webp" multiple hidden><small>Enter 发送 · Shift + Enter 换行</small><button type="submit" data-send>发送 ↗</button></div></form><p class="lw-pane-note">独立上下文 · 共用项目文件</p>';
 const q=s=>node.querySelector(s),position=positions.get(id),pane={root:node,q,hash:'',scroll:position?.top||0,atBottom:position?.bottom??true,rendered:false,restoring:true,readTimer:null};
 const sendStatus=el('p','lw-send-status');sendStatus.hidden=true;sendStatus.setAttribute('role','status');q('form').prepend(sendStatus);
 // Both viewport and message sizes can change without a new server snapshot.
 pane.resizeObserver=new ResizeObserver(()=>{fitConversationWidth(pane);syncLatest(pane);});pane.resizeObserver.observe(q('.lw-messages'));
 const input=q('textarea');input.id='local-window-input-'+id;q('label.sr-only').htmlFor=input.id;input.value=draft(id);input.oninput=()=>{draft(id,input.value);updateButtons(id);};input.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&!matchMedia('(pointer:coarse)').matches){e.preventDefault();q('form').requestSubmit();}};
 q('.lw-attach').onclick=()=>q('[type=file]').click();q('[type=file]').onchange=async e=>{try{await addImages(id,[...e.target.files]);}catch(e){error(e.message);}e.target.value='';};
 input.addEventListener('paste',async e=>{const files=[...e.clipboardData.items].filter(i=>i.kind==='file').map(i=>i.getAsFile()).filter(Boolean);if(files.length){e.preventDefault();try{await addImages(id,files);}catch(e){error(e.message);}}});
 q('form').onsubmit=async e=>{e.preventDefault();await send(id);};q('.lw-messages').addEventListener('scroll',()=>{syncLatest(pane);if(!pane.restoring&&q('.lw-messages').scrollTop<60&&snapshots.get(id)?.has_older)loadOlder(id);},{passive:true});q('.lw-latest').onclick=()=>{q('.lw-messages').scrollTop=q('.lw-messages').scrollHeight;syncLatest(pane);};
 return pane;
}
async function addImages(id,files){let list=attachments.get(id)||[];if(list.length+files.length>4)throw Error('最多添加 4 张图片');for(const file of files){if(!['image/png','image/jpeg','image/gif','image/webp'].includes(file.type)||file.size>10*1024*1024)throw Error('图片格式不支持或超过 10 MB');const data=await new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(String(r.result).split(',')[1]);r.onerror=()=>reject(Error('图片读取失败'));r.readAsDataURL(file);});const image={mime_type:file.type,file_name:file.name,data};imagePreviews.set(image,URL.createObjectURL(file));list.push(image);}attachments.set(id,list);updatePane(id);}
function syncActions(){
 if(!actionBar)return;const w=byId(active);actionBar.hidden=!w||active==='main';if(!w)return;
 const turn=snapshots.get(active)?.turns.at(-1),status=w.latest_turn&&turn?.id!==w.latest_turn.id?w.latest_turn.status:turn?.status||state(w);
 const on=w.push_mode==='auto',busy=activeStates.includes(status),stopping=status==='stopping'||stopRequests.has(w.id);
 pushToggle.setAttribute('aria-checked',String(on));pushToggle.title='结果推送：'+(on?'开启':'关闭');pushToggle.disabled=pushBusy||!!w.archived||!!w.creating;pushToggle.setAttribute('aria-busy',String(pushBusy));
 stopButton.hidden=!!w.provisional||!!w.archived||!busy;stopButton.disabled=!connected||stopping;stopButton.setAttribute('aria-busy',String(stopping));stopButton.title=!connected?'执行连接已断开，暂时无法停止':stopping?'正在停止任务，请稍候':'停止当前窗口的任务';stopButton.dataset.tooltip=stopButton.title;
 archiveButton.hidden=!!w.provisional||(!w.archived&&busy);archiveButton.disabled=archiveBusy||(!w.archived&&busy);archiveButton.title=w.archived?'移出归档':busy?'任务结束后可归档':'归档窗口';archiveButton.setAttribute('aria-label',w.archived?'移出归档':'归档窗口');
 const action=w.archived?'restore':'archive';if(archiveButton.dataset.action!==action){archiveButton.dataset.action=action;archiveButton.innerHTML=w.archived?'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 4h18v4H3zM5 8v12h14V8M12 17v-7m-3 3 3-3 3 3"/></svg>':'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 4h18v4H3zM5 8v12h14V8M9 12h6"/></svg>';}
}
async function togglePush(){
 const id=active,w=byId(id);if(!w||pushBusy||w.archived)return;const next=w.push_mode==='auto'?'off':'auto';pushBusy=true;syncActions();
 try{if(w.provisional){w.push_mode=next;save();}else await api('/'+id,{push_mode:next},'PATCH');await refresh();}
 catch(e){error(e.message);}finally{pushBusy=false;syncActions();}
}
async function stopCurrent(){
 const id=active,w=byId(id);if(!w||w.provisional||w.archived||stopButton.disabled||stopButton.hidden||stopRequests.has(id))return;
 stopRequests.add(id);syncActions();
 try{await api('/'+id+'/stop',{});await refreshWindow(id);await refresh();}
 catch(e){error(w.title+'：'+e.message);await refreshWindow(id).catch(()=>{});}
 finally{stopRequests.delete(id);syncActions();}
}
async function archiveCurrent(){
 const id=active,w=byId(id);if(!w||w.provisional||archiveBusy||archiveButton.disabled)return;archiveBusy=true;syncActions();
 try{await api('/'+id+'/archive',{});tabs=tabs.filter(x=>x!==id);if(active===id)active='main';closeMenu();url(active,true);await refresh();}
 catch(e){error(e.message);}finally{archiveBusy=false;syncActions();}
}
async function restoreWindow(id){
 const w=byId(id);if(!w?.archived||archiveBusy)return;archiveBusy=true;list();error('');
 try{const snapshot=await api('/'+id+'/restore',{});applySnapshot(id,snapshot,'preserve');archivedWindows=archivedWindows.filter(w=>w.id!==id);windows=windows.filter(w=>w.id!==id);windows.push(snapshot.window);await refresh();select(id);}
 catch(e){error(e.message);}finally{archiveBusy=false;list();}
}
function updateButtons(id){
 const p=panes.get(id),s=snapshots.get(id),w=byId(id);if(!p||!w)return;const input=p.q('textarea');input.style.height='auto';const minimum=parseFloat(getComputedStyle(input).minHeight)||42;input.style.height=Math.min(180,Math.max(minimum,input.value?input.scrollHeight:minimum))+'px';
 const busy=activeStates.includes(s?.turns.at(-1)?.status||state(w));
 const reason=!connected?agentName+'的执行连接已断开，正在自动重连；输入内容会保留。':w.creationUnknown?'窗口创建结果待核对，请先检查窗口列表；输入内容已保留。':w.creating?'正在创建会话，请稍候…':w.archived?'此窗口已归档。':inFlight.has(id)?'正在发送，请稍候…':busy?'当前任务'+(labels[s?.turns.at(-1)?.status||state(w)]||'进行中')+'，结束后可继续发送。':w.status!=='ready'?'窗口尚未就绪，请稍后重试。':'';
 const submit=p.q('[type=submit]'),status=p.q('.lw-send-status');submit.disabled=!!reason||(!input.value.trim()&&!(attachments.get(id)||[]).length);submit.title=reason;status.textContent=reason;status.hidden=!reason;input.readOnly=!!w.archived||!!w.creating;p.q('.lw-attach').disabled=!!w.creating;syncActions();
}

function updatePane(id){
 const p=panes.get(id),w=byId(id),s=snapshots.get(id);if(!p||!w)return;p.root.setAttribute('aria-label',windowLabel(w));p.q('textarea').placeholder='聊点什么，或交给我一件事...';
 const attach=p.q('.lw-attachments');attach.replaceChildren();const images=attachments.get(id)||[];attach.hidden=!images.length;images.forEach((img,i)=>{const chip=el('span','lw-attachment agent-attachment'),preview=el('img');preview.src=imagePreviews.get(img);preview.alt='待发送图片 '+(i+1);chip.title=img.file_name;const remove=button('×',()=>{URL.revokeObjectURL(imagePreviews.get(img));imagePreviews.delete(img);images.splice(i,1);attachments.set(id,images);updatePane(id);});remove.setAttribute('aria-label','移除图片 '+(i+1));chip.append(preview,remove);attach.append(chip);});
 if(s&&!root.hidden&&selected().includes(id)){const hash=JSON.stringify([s.messages,s.permission,s.permission_submitted,s.turns.at(-1)?.status,w.creationUnknown,connected,s.has_older,s.before,olderLoads.has(id)]);if(hash!==p.hash){p.hash=hash;const log=p.q('.lw-messages');p.atBottom=p.restoring?p.atBottom:log.scrollHeight-log.scrollTop-log.clientHeight<90;p.scroll=p.restoring?p.scroll:log.scrollTop;p.restoring=true;p.rendered=true;const rows=new Map([...log.querySelectorAll(':scope > [data-message-id]')].map(row=>[row.dataset.messageId,row])),wanted=new Set();let previous=null;
 function place(row){const next=previous?previous.nextSibling:log.firstChild;if(next!==row)log.insertBefore(row,next);previous=row;wanted.add(row);p.resizeObserver.observe(row);}
 if(s.has_older){const older=log.querySelector('.lw-load-older')||button('加载更早的消息',()=>loadOlder(id),'lw-load-older');older.disabled=olderLoads.has(id);older.textContent=older.disabled?'正在加载…':'加载更早的消息';place(older);}
 if(!s.messages.length){const hint=el('p','lw-empty-hint',w.provisional?(w.creationUnknown?'窗口创建结果待核对，请在右侧窗口列表检查；未自动重复创建。':'空白页尚未创建会话，发送第一条消息后开始。'):'这是一个独立的新窗口，发送消息开始任务。');place(hint);}
 for(const message of s.messages){const cached=rows.get(message.id),signature=JSON.stringify(message);if(cached?._signature===signature){place(cached);continue;}if(cached&&message.type==='progress'&&cached.querySelector('.lw-progress')){cached.querySelector('.lw-progress').updateProgress(message);cached._signature=signature;place(cached);continue;}
 const row=renderMessage(id,message);row._signature=signature;
 if(cached&&window.ChatMarkdown)ChatMarkdown.update(cached,row);place(cached&&window.ChatMarkdown?Object.assign(cached,{_signature:signature}):row);}
 if(s.permission){const signature=JSON.stringify([s.permission,s.permission_submitted,connected]);let permission=log.querySelector(':scope > .lw-permission');if(permission?._signature!==signature){permission=permissionCard(id,s);permission._signature=signature;}place(permission);}
 for(const child of [...log.children])if(!wanted.has(child)){p.resizeObserver.unobserve(child);window.ChatVisuals?.dispose(child);child.remove();}
 restorePosition(p);}else if(p.restoring)restorePosition(p);
 }updateButtons(id);syncLatest(p);
}
function progressCard(windowId,message){
 const key=windowId+':'+(message.turn_id||message.id),card=el('details','agent-card lw-progress'),summary=el('summary','agent-card-head');card.dataset.turn=message.turn_id||message.id;
 const symbol=el('span','lw-progress-symbol'),heading=el('span','lw-progress-heading'),title=el('span','lw-progress-title'),status=el('span','lw-progress-state'),meta=el('span','lw-progress-count'),latest=el('span','lw-progress-preview'),chevron=el('span','lw-progress-chevron','⌄');
 symbol.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="4"/><path d="m7 9 3 3-3 3m6 0h4"/></svg>';chevron.setAttribute('aria-hidden','true');title.append(el('strong','','执行过程'),status);heading.append(title,meta,latest);summary.append(symbol,heading,chevron);
 const body=el('div','agent-card-body'),timeline=el('div','lw-progress-timeline'),notes=el('p','lw-progress-empty'),footer=el('div','lw-progress-footer');
 const follow=button('查看最新记录 ↓',()=>{body.scrollTop=body.scrollHeight;follow.hidden=true;},'lw-progress-follow');follow.hidden=true;footer.append(el('span','','工具调用与返回结果'),follow);body.append(timeline,notes);card.append(summary,body,footer);
 let progress={},items=[],rendered=false;
 const names={tool_use:'调用工具',tool_result:'返回结果',error:'执行异常',info:'进展'};
 function populate(){
  const old=body.scrollTop,bottom=body.scrollHeight-old-body.clientHeight<32;
  items.forEach((item,index)=>{let entry=timeline.children[index];const signature=JSON.stringify(item);if(entry?._signature===signature)return;
   if(!entry){entry=el('div','lw-progress-entry');timeline.append(entry);}entry._signature=signature;entry.dataset.kind=item.kind||'info';
   const head=el('div','lw-progress-entry-head'),label=el('strong','lw-progress-label',item.tool||names[item.kind]||'进展');
   head.append(el('span','lw-progress-step',String(index+1).padStart(2,'0')),label,el('span','lw-progress-kind',names[item.kind]||'进展'));
   const text=item.text||'',pre=el('pre','',text),lines=text.split('\n').length,expanded=entry.querySelector('.lw-progress-output')?.open,outputScroll=entry.querySelector('pre')?.scrollTop||0;entry.replaceChildren(head);
   if(lines>6||text.length>420){const output=el('details','lw-progress-output'),toggle=el('summary','',`查看完整${item.kind==='tool_result'?'输出':'内容'} · ${lines} 行`),preview=el('p','lw-progress-excerpt',text.trim().split('\n').find(v=>v.trim())?.slice(0,180)||'');output.open=!!expanded;output.append(toggle,pre);entry.append(preview,output);pre.scrollTop=outputScroll;}else if(text)entry.append(pre);
  });
  while(timeline.children.length>items.length)timeline.lastChild.remove();
  notes.textContent=[!items.length?(activeStates.includes(progress.state)?'已接收任务，等待执行记录…':'本轮暂无工具执行记录。'):'',progress.hidden?'部分模型思考不在执行记录中展示。':'',progress.truncated?'仅展示最近的执行记录。':''].filter(Boolean).join(' ');notes.hidden=!notes.textContent;
  rendered=true;
  if(card.open)requestAnimationFrame(()=>{if(!card.isConnected||!card.open)return;if(bottom){body.scrollTop=body.scrollHeight;follow.hidden=true;}else{body.scrollTop=old;follow.hidden=false;}});
 }
 body.addEventListener('scroll',()=>{if(body.scrollHeight-body.scrollTop-body.clientHeight<32)follow.hidden=true;});
 card.updateProgress=next=>{
  progress=next.progress||{};items=progress.items||[];const state=progress.state||'running';card.dataset.state=state;card.dataset.color=state==='completed'?'green':state==='failed'?'red':['stopped','interrupted','waiting','unknown'].includes(state)?'orange':'blue';
  status.textContent=labels[state]||'进行中';const calls=items.filter(item=>item.kind==='tool_use').length,recorded=Number.isInteger(progress.total)?progress.total:items.length;
  meta.textContent=[calls?calls+' 次工具调用':'',recorded+' 条记录',progress.duration?'用时 '+progress.duration:''].filter(Boolean).join(' · ');
  const last=items.at(-1);latest.textContent=last?[(last.tool||names[last.kind]||'进展'),(last.text||'').trim().split('\n').find(v=>v.trim())].filter(Boolean).join(' · '):activeStates.includes(state)?'正在准备执行…':'执行记录已保留';latest.title=latest.textContent;
  if(card.open||rendered)populate();
 };
 card.open=progressOpen.has(key);card.updateProgress(message);
 card.addEventListener('toggle',()=>{if(!card.isConnected)return;if(card.open){if(!rendered)populate();progressOpen.add(key);}else progressOpen.delete(key);save();});return card;
}
function permissionCard(id,s){const request=s.permission,card=el('div','lw-permission');card.append(el('strong','',request.is_question?'大小姐需要你的回答':'需要你的审批'),el('pre','',request.input||request.tool||''));const submitted=s.permission_submitted?.request_id===request.request_id;if(submitted)card.append(el('p','','已提交，等待确认…'));const actions=el('div','lw-permission-actions');
 const resolve=async(action,answer)=>{try{await api('/'+id+'/permissions/'+encodeURIComponent(request.request_id)+'/resolve',{action,...(answer?{answer}: {})});await refreshWindow(id);}catch(e){error(e.message);}};
 if(request.is_question){const idx=request.question_index||0,q=request.questions?.[idx];card.append(el('p','',q?.question||'请选择'));for(const [i,opt]of(q?.options||[]).entries()){const b=button(opt.label,()=>resolve('askq:'+idx+':'+(i+1)));b.disabled=!connected||submitted;b.title=opt.description||'';actions.append(b);}const form=el('form','lw-answer-form'),input=el('input');input.placeholder=q?.multiSelect?'可输入多个选项编号，以逗号分隔，或直接回答':'也可以直接输入回答';input.setAttribute('aria-label','回答当前问题');const submit=el('button','primary','提交回答');submit.type='submit';submit.disabled=!connected||submitted;form.append(input,submit);form.onsubmit=e=>{e.preventDefault();if(input.value.trim())resolve('askq:answer',input.value.trim());};card.append(form);}else{for(const [label,action]of[['允许本次','perm:allow'],['拒绝','perm:deny']]){const b=button(label,()=>resolve(action),action==='perm:allow'?'primary':'');b.disabled=!connected||submitted;actions.append(b);}}card.append(actions);return card;}
async function send(id){
 const p=panes.get(id);if(!p||p.q('[type=submit]').disabled)return;const text=p.q('textarea').value,images=attachments.get(id)||[],pending=pendingWindows.get(id);let target=id;
 inFlight.add(id);updateButtons(id);error('');const clientId=crypto.randomUUID().replaceAll('-','');
 try{
  if(pending){
   pending.creating=true;save();updateButtons(id);let snapshot;
   try{snapshot=await api('',{title:pending.title,title_source:pending.customTitle?'custom':'auto'});}
   catch(e){pending.creating=false;pending.creationUnknown=!e.status||e.status>=500;save();updatePane(id);throw e;}
   target=promoteWindow(id,snapshot);
   if(pending.push_mode!=='off')await api('/'+target,{push_mode:pending.push_mode},'PATCH');
  }
  const data=await api('/'+target+'/send',{text,client_id:clientId,images});applySnapshot(target,data,'preserve');draft(target,'');const current=panes.get(target);if(current)current.q('textarea').value='';for(const img of images){URL.revokeObjectURL(imagePreviews.get(img));imagePreviews.delete(img);}attachments.delete(target);await refresh();
 }catch(e){error(e.message);if(!pendingWindows.has(target))await refreshWindow(target).catch(()=>{});}
 finally{inFlight.delete(id);inFlight.delete(target);updatePane(target);}
}
function applySnapshot(id,data,mode='sync'){
 const previous=snapshots.get(id);
 if(data.unchanged&&previous){snapshots.set(id,{...previous,...data,turns:previous.turns,messages:previous.messages});return;}
 if(previous&&(data.delta||mode==='older'||mode==='preserve')){
  const changed=new Set(data.turns.map(t=>t.id)),turns=new Map(previous.turns.map(t=>[t.id,t]));
  for(const turn of data.turns)turns.set(turn.id,turn);
  const ordered=[...turns.values()].sort((a,b)=>(a.position||0)-(b.position||0));
  const messages=previous.messages.filter(m=>!changed.has(m.turn_id)).concat(data.messages),byTurn=new Map();
  for(const message of messages){const key=message.turn_id||'';if(!byTurn.has(key))byTurn.set(key,[]);byTurn.get(key).push(message);}
  const merged=ordered.flatMap(t=>byTurn.get(t.id)||[]).concat(byTurn.get('')||[]);
  let meta=mode==='older'?{...previous,has_older:data.has_older,before:data.before,revision:null}:{...previous,...data};
  if(mode==='preserve'&&previous.turns[0]?.position<=data.turns[0]?.position)meta={...meta,before:previous.before,has_older:previous.has_older,revision:null};
  snapshots.set(id,{...meta,turns:ordered,messages:merged,unchanged:false});
 }else snapshots.set(id,data);
}
async function loadOlder(id){
 const previous=snapshots.get(id),pane=panes.get(id);if(!previous?.has_older||!pane||olderLoads.has(id))return;
 if(windowLoads.has(id))await windowLoads.get(id);
 const current=snapshots.get(id);if(!current?.has_older)return;
 const task=(async()=>{
  // Yield once so the loading marker is registered before rendering.
  await Promise.resolve();updatePane(id);
  const data=await api('/'+id+'/messages?limit=20&before='+current.before),log=pane.q('.lw-messages');
  const anchor=[...log.querySelectorAll('[data-message-id]')].find(row=>row.getBoundingClientRect().bottom>log.getBoundingClientRect().top);
  if(anchor)pane.historyAnchor={id:anchor.dataset.messageId,top:anchor.getBoundingClientRect().top};
  pane.atBottom=false;pane.scroll=log.scrollTop;pane.restoring=true;
  applySnapshot(id,data,'older');
 })().catch(e=>error(e.message)).finally(()=>{olderLoads.delete(id);updatePane(id);if(dirtyWindows.has(id))scheduleRefresh();});
 olderLoads.set(id,task);return task;
}
async function refreshWindow(id){
 if(!id||!byId(id))return;if(byId(id).provisional){updatePane(id);return;}
 if(windowLoads.has(id))return windowLoads.get(id);if(olderLoads.has(id))return olderLoads.get(id);
 dirtyWindows.delete(id);
 const previous=snapshots.get(id),params=new URLSearchParams({limit:'20'});
 if(previous?.turns[0]?.position){params.set('after',String(previous.cursor));params.set('start',String(previous.turns[0].position));if(previous.revision)params.set('revision',previous.revision);}
 const prefetched=firstSnapshot?.id===id?firstSnapshot.promise:null;if(prefetched)firstSnapshot=null;
 const request=prefetched?prefetched.then(value=>value||api('/'+id+'/messages?'+params)):api('/'+id+'/messages?'+params);
 const task=request.then(data=>{
  if(snapshots.get(id)!==previous){dirtyWindows.add(id);return;}
  applySnapshot(id,data);connected=data.connected;updatePane(id);list();
  if(data.revision&&needsHistory(id))dirtyWindows.add(id);
 }).catch(e=>error(e.message)).finally(()=>{windowLoads.delete(id);if(dirtyWindows.has(id)&&selected().includes(id))scheduleRefresh();});
 windowLoads.set(id,task);return task;
}
function needsHistory(id){
 const s=snapshots.get(id),w=byId(id),latest=s?.turns.at(-1);
 return !s||w?.cursor!==undefined&&w.cursor!==s.cursor||w?.latest_turn?.id!==latest?.id||w?.latest_turn?.status!==latest?.status||(w?.latest_turn?.error||'')!==(latest?.error||'')||w?.agent_session_id!==s.window?.agent_session_id||!s.revision;
}
async function refresh(){
 if(!enabled||!workspace)return;if(refreshing){refreshAgain=true;return refreshing;}
 refreshing=(async()=>{
  refreshQuota();const data=await api();connected=data.connected;windows=data.windows;
  if(archiveView){const archived=await api('?archived=1');archivedWindows=archived.windows;}
  const deep=new URL(location.href).searchParams.get('window');if(document.body.dataset.view===agentId&&deep&&byId(deep)&&!resolvedInitialLink){active=deep;if(!tabs.includes(deep))tabs.push(deep);resolvedInitialLink=true;url(deep,true);}
  tabs=tabs.filter(id=>byId(id));if(active!=='main'&&!byId(active))active='main';renderLayout();
  await Promise.all(selected().filter(id=>dirtyWindows.has(id)||needsHistory(id)).map(refreshWindow));
 })().finally(()=>{refreshing=null;if(refreshAgain){refreshAgain=false;scheduleRefresh();}});
 return refreshing;
}
function scheduleRefresh(){if(refreshTimer||!visible())return;refreshTimer=setTimeout(()=>{refreshTimer=null;refresh().catch(e=>error(e.message));},180);}
function connect(){if(source||!enabled)return;source=new EventSource(base+'/events');source.addEventListener('changed',e=>{try{const id=JSON.parse(e.data).window_id;dirtyWindows.add(id);}catch{}scheduleRefresh();});source.addEventListener('reset',()=>{selected().forEach(id=>dirtyWindows.add(id));scheduleRefresh();});source.addEventListener('connection',e=>{try{connected=JSON.parse(e.data).connected;list();selected().forEach(updatePane);}catch{};scheduleRefresh();});source.onerror=()=>{streamError=true;if(visible())error('页面连接暂时中断，正在重连；未自动重发消息。');};source.onopen=()=>{if(streamError){streamError=false;error('');}if(visible()){selected().forEach(id=>dirtyWindows.add(id));refresh().catch(()=>{});}};}
let resolvedInitialLink=false;
function boot(data){if(booted)return;booted=true;enabled=data?.features?.local_window_agents?.includes(agentId)||(agentId==='daxiaojie'&&data?.features?.local_windows===true);if(!enabled)return;queueMicrotask(()=>{if(!shell())return;const deep=new URL(location.href).searchParams.get('window');if(!deep||document.body.dataset.view!==agentId){resolvedInitialLink=true;}if(deep&&/^[a-f0-9]{32}$/.test(deep)&&document.body.dataset.view===agentId)firstSnapshot={id:deep,promise:api('/'+deep+'/messages?limit=20').catch(()=>null)};connect();refresh().catch(e=>error(e.message));setInterval(()=>{if(visible())refreshQuota();},300000);});}
document.addEventListener('workbench:agents',e=>boot(e.detail));if(window.WorkbenchAgents)boot(window.WorkbenchAgents);
document.addEventListener('workbench:view',e=>{if(e.detail.view===agentId&&enabled&&workspace){const id=new URL(location.href).searchParams.get('window');if(id&&byId(id)){active=id;if(!tabs.includes(id))tabs.push(id);}connect();renderLayout();refresh().catch(e=>error(e.message));}});
document.addEventListener('workbench:chat-layout',()=>requestAnimationFrame(fitHeight));
window.addEventListener('popstate',()=>{if(visible()){const id=new URL(location.href).searchParams.get('window');select(id||'main',false);}});window.addEventListener('resize',()=>{if(enabled&&workspace)renderLayout();});window.addEventListener('pagehide',()=>{save();for(const pane of panes.values()){clearTimeout(pane.readTimer);pane.readTimer=null;}source?.close();source=null;});window.addEventListener('pageshow',()=>{if(enabled&&workspace)connect();});
function checkSelected(){for(const id of selected()){const pane=panes.get(id);if(pane)checkRead(pane);}}
document.addEventListener('visibilitychange',()=>{checkSelected();if(visible()&&enabled)refresh().catch(()=>{});});window.addEventListener('focus',checkSelected);window.addEventListener('blur',checkSelected);document.addEventListener('close',checkSelected,true);
window.addEventListener('storage',e=>{if(e.key!==readKey)return;if(e.newValue===null)seen.clear();else mergeSeen(e.newValue);if(workspace){renderTabs();checkSelected();}});
setInterval(()=>{if(!enabled||!visible())return;const running=selected().some(id=>activeStates.includes(state(byId(id)||{}))),interval=running||streamError||windows.some(w=>w.cursor===undefined)?4000:30000;if(Date.now()-lastPoll<interval)return;lastPoll=Date.now();refresh().catch(e=>error(e.message));},4000);
}
assistantWindows('daxiaojie','local-windows','/api/local-windows');
assistantWindows('hakimi','hakimi-windows','/api/agents/hakimi/windows');
})();
