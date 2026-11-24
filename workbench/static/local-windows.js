'use strict';
// Independent window selection is a browser view preference, never an engine active pointer.
(()=>{
const root=document.getElementById('local-windows');if(!root)return;
const token=document.querySelector('meta[name=reminder-token]').content,base='/api/local-windows';
const activeStates=['sending','accepted','running','waiting','unknown','stopping'];
const labels={draft:'尚未开始',creating:'创建待核对',ready:'可发送',sending:'提交中',accepted:'已接收',running:'进行中',waiting:'待审批',completed:'已完成',failed:'未完成',stopped:'已停止',stopping:'正在停止',unknown:'发送待核对',interrupted:'已中断'};
const pushLabels={off:'仅网页',manual:'手动推送',auto:'自动推送'},deliveryLabels={pending:'推送已排队',sending:'正在推送',sent:'已推送',quiet:'免打扰，已跳过',retry:'等待重试',unknown:'推送结果待核对',failed:'推送失败'};
let enabled=false,connected=false,windows=[],archivedWindows=[],active='main',tabs=[],source=null,refreshTimer=null,booted=false,creating=false,archiveView=false,streamError=false;
const pendingWindows=new Map(),progressOpen=new Set();let draftNumber=0;
const dirtyWindows=new Set(),panes=new Map(),snapshots=new Map(),drafts=new Map(),attachments=new Map(),inFlight=new Set(),seen=new Map(),requestVersions=new Map();
try{const saved=JSON.parse(sessionStorage.getItem('dafeiyu.local-windows.views')||'{}');tabs=saved.tabs||[];active=saved.active||'main';draftNumber=Number(saved.draftNumber)||0;for(const key of saved.progressOpen||[])progressOpen.add(key);for(const w of saved.pending||[]){if(!/^draft-[a-f0-9]{32}$/.test(w.id))continue;w.provisional=true;if(!w.customTitle&&/^新(?:新窗口|窗口\s*\d+)$/.test(w.title||''))w.title='新窗口';w.status='ready';if(w.creating)w.creationUnknown=true;w.creating=false;pendingWindows.set(w.id,w);snapshots.set(w.id,{window:w,turns:[],messages:[],pushes:[],cursor:0});}}catch{}
const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
function button(text,fn,cls=''){const b=el('button',cls,text);b.type='button';if(fn)b.addEventListener('click',fn);return b;}
function save(){try{sessionStorage.setItem('dafeiyu.local-windows.views',JSON.stringify({tabs,active,pending:[...pendingWindows.values()],draftNumber,progressOpen:[...progressOpen].slice(-500)}));}catch{}}
function draft(id,value){if(value!==undefined){drafts.set(id,value);try{sessionStorage.setItem('dafeiyu.local-windows.draft.'+id,value);}catch{}}if(!drafts.has(id)){try{drafts.set(id,sessionStorage.getItem('dafeiyu.local-windows.draft.'+id)||'');}catch{drafts.set(id,'');}}return drafts.get(id);}
function error(text){const notice=workspace?.querySelector('.lw-notice')||root.querySelector('.lw-notice');if(!notice)return;notice.textContent=text||'';notice.hidden=!text;requestAnimationFrame(fitHeight);}
async function api(path='',body,method){const response=await fetch(base+path,{method:method||(body===undefined?'GET':'POST'),headers:{'Content-Type':'application/json','X-Reminder-Token':token},...(body!==undefined?{body:JSON.stringify(body)}:{})});let value;try{value=await response.json();}catch{throw Error('窗口服务暂时不可用');}if(!response.ok)throw Object.assign(Error(value.error||'操作未完成'),{status:response.status});return value;}
function byId(id){return pendingWindows.get(id)||windows.find(w=>w.id===id)||archivedWindows.find(w=>w.id===id);}
let assistant=null,workspace=null,phoneLayout=null,tabbar=null,menu=null,rail=null,inspector=null,launcher=null;
function visible(){return !!assistant&&!assistant.hidden&&!document.hidden;}
function selected(){if(active==='main')return [];return [active];}
function state(w){return w.provisional?(w.creationUnknown?'unknown':w.creating?'creating':'draft'):w.latest_turn?.status||w.status;}
function identifier(w){return w.provisional?'新':String(w.number).padStart(2,'0');}
function windowLabel(w){return w.provisional?w.title:identifier(w)+' · '+w.title;}
function url(id,replace=false){const u=new URL(location.href);u.pathname='/';u.search='';u.searchParams.set('view','daxiaojie');if(id&&id!=='main')u.searchParams.set('window',id);if(u.href!==location.href)history[replace?'replaceState':'pushState']({},'',u);}
function closeMenu(){assistant?.classList.remove('window-panel-open');launcher?.setAttribute('aria-expanded','false');if(menu)menu.hidden=true;tabbar?.querySelector('.lw-menu-toggle').setAttribute('aria-expanded','false');}
function select(id,navigate=true){if(id!=='main'&&!byId(id))return;active=id;if(id!=='main'&&!tabs.includes(id))tabs.push(id);if(navigate)url(id);closeMenu();seen.set(id,snapshots.get(id)?.cursor||0);save();renderLayout();if(id!=='main')refreshWindow(id);}
function closeTab(id){if(id==='main')return;closeMenu();const w=pendingWindows.get(id);if(w&&!w.creating&&!w.creationUnknown&&!w.customTitle&&!draft(id).trim()&&!(attachments.get(id)||[]).length){pendingWindows.delete(id);snapshots.delete(id);drafts.delete(id);seen.delete(id);try{sessionStorage.removeItem('dafeiyu.local-windows.draft.'+id);}catch{}panes.get(id)?.root.remove();panes.get(id)?.head.remove();panes.delete(id);}const index=tabs.indexOf(id);tabs=tabs.filter(x=>x!==id);if(active===id)active=tabs[Math.max(0,index-1)]||'main';save();url(active,true);renderLayout();if(active!=='main')refreshWindow(active);}
function createWindow(){
 const id='draft-'+crypto.randomUUID().replaceAll('-',''),w={id,number:++draftNumber,title:'新窗口',status:'ready',push_mode:'off',provisional:true};
 pendingWindows.set(id,w);snapshots.set(id,{window:w,turns:[],messages:[],pushes:[],cursor:0});archiveView=false;select(id);panes.get(id)?.q('textarea').focus();
}
function promoteWindow(id,snapshot){
 const target=snapshot.window.id,text=draft(id),images=attachments.get(id);snapshots.set(target,snapshot);windows=windows.filter(w=>w.id!==target);windows.push(snapshot.window);
 draft(target,text);if(images)attachments.set(target,images);tabs=tabs.map(tab=>tab===id?target:tab);pendingWindows.delete(id);snapshots.delete(id);drafts.delete(id);attachments.delete(id);requestVersions.delete(id);
 try{sessionStorage.removeItem('dafeiyu.local-windows.draft.'+id);}catch{}
 const old=panes.get(id);old?.root.remove();old?.head.remove();panes.delete(id);inFlight.add(target);
 if(active===id){active=target;url(target,true);}save();renderLayout();return target;
}
function md(text,complete=true){if(window.ChatMarkdown)return ChatMarkdown.render(text||'',{complete});return el('p','',text||'');}
function shell(){
 assistant=document.getElementById('daxiaojie');phoneLayout=assistant?.querySelector('.agent-layout');if(!phoneLayout)return false;
 assistant.classList.add('has-window-tabs');document.body.classList.add('dax-window-tabs-enabled');root.classList.remove('view');root.hidden=true;
 workspace=el('div','dax-window-workspace');rail=el('aside','dax-window-rail');rail.setAttribute('aria-label','窗口切换与设置');inspector=el('div','dax-window-inspector');inspector.id='dax-window-settings';inspector.setAttribute('aria-label','当前窗口设置');tabbar=el('div','dax-window-tabbar');
 tabbar.innerHTML='<div class="lw-tabs" role="tablist" aria-label="大小姐的页面标签"></div><button type="button" class="lw-new lw-tab-new" aria-label="新建本地窗口" title="新建本地窗口">＋</button><div class="lw-tab-tools"><button type="button" class="lw-menu-toggle" aria-label="历史窗口" aria-haspopup="true" aria-expanded="false">历史窗口 ▾</button></div>';
 menu=el('div','lw-window-menu');menu.hidden=true;menu.innerHTML='<div class="lw-group"><span>本地窗口</span><button type="button" class="lw-menu-close" aria-label="关闭窗口菜单">×</button></div><div class="lw-window-list"></div><button type="button" class="lw-archives">查看已归档</button><p class="lw-help">关闭页面会保留会话和聊天记录，任务继续运行。<br>窗口共用项目文件，请协调对同一文件的修改。</p>';
 root.innerHTML='<div class="lw-layout"><div class="lw-workspace"><div class="lw-top"><span class="lw-connection" role="status"></span></div><p class="lw-notice" role="alert" hidden></p><div class="lw-panes"></div></div></div><dialog class="lw-name-dialog"><form><h2>修改窗口名称</h2><label>窗口名称<input name="title" maxlength="80"></label><div class="lw-dialog-actions"><button type="button" class="lw-cancel">取消</button><button type="submit" class="primary">保存</button></div></form></dialog>';
 assistant.insertBefore(workspace,phoneLayout);rail.append(tabbar,inspector);workspace.append(rail,menu,phoneLayout,root);rail.insertBefore(root.querySelector('.lw-notice'),inspector);
 tabbar.querySelector('[role=tablist]').setAttribute('aria-orientation','vertical');
 launcher=button('',()=>{const open=assistant.classList.toggle('window-panel-open');launcher.setAttribute('aria-expanded',String(open));},'dax-window-launcher');launcher.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h6m4 0h6M4 17h10m4 0h2"/><circle cx="12" cy="7" r="2"/><circle cx="16" cy="17" r="2"/></svg>';launcher.setAttribute('aria-controls',inspector.id);launcher.setAttribute('aria-label','窗口设置');launcher.setAttribute('aria-expanded','false');launcher.title='窗口设置';document.querySelector('#chat-focus-toggle').before(launcher);

 tabbar.querySelector('.lw-new').onclick=createWindow;
 tabbar.querySelector('.lw-menu-toggle').onclick=()=>{menu.hidden=!menu.hidden;tabbar.querySelector('.lw-menu-toggle').setAttribute('aria-expanded',String(!menu.hidden));};
 menu.querySelector('.lw-menu-close').onclick=closeMenu;
 menu.querySelector('.lw-archives').onclick=async()=>{try{archiveView=!archiveView;await refresh();}catch(e){error(e.message);}};
 const dialog=root.querySelector('dialog'),form=dialog.querySelector('form');dialog.querySelector('.lw-cancel').onclick=()=>dialog.close();
 form.onsubmit=async e=>{e.preventDefault();if(creating)return;creating=true;const b=form.querySelector('[type=submit]');b.disabled=true;try{const w=byId(dialog.dataset.rename);if(w?.provisional){const title=form.elements.title.value.trim();if(!title)throw Error('窗口名称不能为空');w.title=title;w.customTitle=true;save();renderLayout();}else await api('/'+dialog.dataset.rename,{title:form.elements.title.value},'PATCH');dialog.close();await refresh();}catch(e){error(e.message);}finally{creating=false;b.disabled=false;}};
 document.addEventListener('pointerdown',e=>{if(e.target.closest('dialog[open]'))return;if(!menu.hidden&&!menu.contains(e.target)&&!tabbar.querySelector('.lw-menu-toggle').contains(e.target)){menu.hidden=true;tabbar.querySelector('.lw-menu-toggle').setAttribute('aria-expanded','false');}if(assistant.classList.contains('window-panel-open')&&!rail.contains(e.target)&&!menu.contains(e.target)&&!launcher.contains(e.target))closeMenu();});
 document.addEventListener('keydown',e=>{if(e.key==='Escape')closeMenu();});
 tabbar.querySelector('.lw-tabs').addEventListener('keydown',e=>{if(!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End'].includes(e.key)||!e.target.matches('[role=tab]'))return;e.preventDefault();const buttons=[...tabbar.querySelectorAll('[role=tab]')];let i=buttons.indexOf(e.target);i=e.key==='Home'?0:e.key==='End'?buttons.length-1:(i+(['ArrowRight','ArrowDown'].includes(e.key)?1:-1)+buttons.length)%buttons.length;buttons[i].click();buttons[i].focus();});
 new ResizeObserver(()=>requestAnimationFrame(fitHeight)).observe(tabbar);
 new MutationObserver(()=>requestAnimationFrame(fitHeight)).observe(document.documentElement,{attributes:true,attributeFilter:['class']});
 return true;
}
function rename(id){const w=byId(id),d=root.querySelector('dialog');d.dataset.rename=id;d.querySelector('h2').textContent='修改窗口名称';d.querySelector('[type=submit]').textContent='保存';d.querySelector('input').value=w.title;d.showModal();}
function list(){
 if(!menu)return;launcher.disabled=active==='main';const host=menu.querySelector('.lw-window-list');host.replaceChildren();const items=archiveView?archivedWindows:[...pendingWindows.values(),...windows];
 for(const w of items){const b=button('',()=>select(w.id),'lw-window'+(w.id===active?' selected':''));b.dataset.windowId=w.id;if(!w.provisional)b.append(el('span','lw-number',identifier(w)));const info=el('span','lw-window-info');info.append(el('strong','',w.title),el('small','',labels[state(w)]+' · '+pushLabels[w.push_mode]));b.append(info,el('span','lw-dot '+state(w)));host.append(b);}
 if(!items.length)host.append(el('p','lw-empty-hint',archiveView?'还没有已归档窗口':'点击顶部“＋”新建本地窗口。'));
 menu.querySelector('.lw-group span').textContent=archiveView?'已归档窗口':'本地窗口';menu.querySelector('.lw-archives').textContent=archiveView?'返回活动窗口':'查看已归档';tabbar.querySelector('.lw-new').disabled=creating;
 root.querySelector('.lw-connection').textContent=connected?'已连接 · 独立会话':'Bridge 未连接 · 草稿保留，暂停发送';
}
function fitHeight(){if(!visible())return;assistant.style.removeProperty('--dax-phone-height');assistant.style.removeProperty('--lw-pane-height');selected().forEach(updateButtons);}
function renderTabs(){
 const host=tabbar.querySelector('.lw-tabs'),signature=JSON.stringify([active,tabs.map(id=>{const w=byId(id);return [id,w?.title,state(w||{})];})]);
 if(host.dataset.signature===signature)return;host.dataset.signature=signature;host.replaceChildren();
 const main=el('div','lw-tab lw-main-tab'+(active==='main'?' selected':'')),mainButton=button('',()=>select('main'));mainButton.setAttribute('role','tab');mainButton.dataset.tabId='main';mainButton.setAttribute('aria-selected',String(active==='main'));mainButton.title='手机与网页同步的主通道';mainButton.setAttribute('aria-label','手机同步主通道');mainButton.append(el('span','lw-tab-code','主'),el('span','lw-tab-icon','📱'),el('span','','手机同步'),el('span','lw-pinned-label','主通道'));main.append(mainButton);host.append(main);const localTabs=el('div','lw-local-tabs');host.append(localTabs);
 for(const id of tabs){const w=byId(id);if(!w)continue;const wrap=el('div','lw-tab'+(id===active?' selected':''));wrap.dataset.tabId=id;const b=button('',()=>select(id));b.setAttribute('role','tab');b.dataset.tabId=id;b.setAttribute('aria-selected',String(id===active));b.title=w.title+' · '+labels[state(w)];b.setAttribute('aria-label',windowLabel(w));b.append(el('span','lw-tab-code',identifier(w)),el('span','lw-dot '+state(w)),el('span','lw-tab-title',windowLabel(w)));wrap.append(b);const close=button('×',()=>closeTab(id),'lw-tab-close');close.setAttribute('aria-label','关闭 '+w.title+' 页面，保留会话和聊天记录');close.title='关闭页面，保留会话和聊天记录';wrap.append(close);wrap.addEventListener('auxclick',e=>{if(e.button===1){e.preventDefault();closeTab(id);}});localTabs.append(wrap);}
 requestAnimationFrame(()=>host.querySelector('.lw-tab.selected:not(.lw-main-tab)')?.scrollIntoView({block:'nearest',inline:'nearest'}));
}
function renderLayout(){
 if(!workspace)return;tabs=tabs.filter(id=>byId(id));if(active!=='main'&&!byId(active))active='main';list();renderTabs();
 const phone=active==='main';root.hidden=phone;phoneLayout.hidden=!phone;assistant.dataset.windowTab=phone?'main':'local';
 if(!phone){assistant.classList.remove('aside-expanded');document.querySelectorAll('[aria-controls="agent-sessions-daxiaojie"]').forEach(n=>n.setAttribute('aria-expanded','false'));}
 window.WorkbenchChatFocus?.refresh();
 if(phone){inspector.replaceChildren();}
 if(!phone){const body=root.querySelector('.lw-panes');const wanted=[active];for(const child of [...body.children])if(!wanted.includes(child.dataset.windowId))child.remove();for(const id of wanted){if(!byId(id))continue;let pane=panes.get(id);if(!pane){pane=makePane(id);panes.set(id,pane);}if(pane.root.parentNode!==body)body.append(pane.root);if(pane.head.parentNode!==inspector)inspector.append(pane.head);updatePane(id);}for(const head of [...inspector.children])if(!wanted.includes(head.dataset.windowId))head.remove();}
 save();requestAnimationFrame(fitHeight);
}
function makePane(id){
 const node=el('section','lw-pane');node.dataset.windowId=id;
 node.innerHTML='<div class="lw-pane-head"><div class="lw-identity"><span class="lw-number"></span><h2></h2><button type="button" class="lw-settings-close" aria-label="关闭窗口设置">×</button></div><span class="lw-status" role="status"></span><label class="lw-setting-field">结果推送<select class="lw-push" aria-label="结果推送方式"><option value="off">关闭</option><option value="manual">手动推送</option><option value="auto">自动推送</option></select></label><div class="lw-delivery" role="status"></div><div class="lw-tools"><button type="button" class="lw-push-once">推送本轮</button><button type="button" class="lw-stop">停止</button><button type="button" class="lw-rename">改名</button><button type="button" class="lw-close-page">关闭标签</button><button type="button" class="lw-archive">归档</button></div><p class="lw-settings-help">窗口共用项目文件，请协调对同一文件的修改。</p></div><div class="lw-message-wrap"><div class="lw-messages" role="log" aria-label="窗口聊天记录"></div><button type="button" class="lw-latest" hidden>回到最新 ↓</button></div><form class="lw-composer"><div class="lw-attachments" hidden></div><label class="sr-only">发送到此窗口</label><textarea rows="1" maxlength="32000"></textarea><div class="lw-compose-foot"><button type="button" class="lw-attach" aria-label="添加图片" title="添加图片"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="9" cy="10" r="1.6"/><path d="m4 18 5-5 3.5 3.5L16 13l4 4"/></svg></button><input type="file" accept="image/png,image/jpeg,image/gif,image/webp" multiple hidden><span>Enter 发送 · Shift + Enter 换行</span><button type="submit" class="primary">发送 ↗</button></div></form><p class="lw-pane-note">独立上下文 · 共用项目文件</p>';
 const head=node.querySelector('.lw-pane-head');head.dataset.windowId=id;const q=s=>head.querySelector(s)||node.querySelector(s),pane={root:node,head,q,hash:'',scroll:0};const input=q('textarea');input.value=draft(id);input.oninput=()=>{draft(id,input.value);updateButtons(id);};input.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&!matchMedia('(pointer:coarse)').matches){e.preventDefault();q('form').requestSubmit();}};
 q('.lw-settings-close').onclick=()=>{closeMenu();launcher.focus();};q('.lw-close-page').onclick=()=>closeTab(id);q('.lw-rename').onclick=()=>rename(id);q('.lw-push').onchange=async e=>{try{const w=byId(id);if(w?.provisional){w.push_mode=e.target.value;save();updatePane(id);}else{await api('/'+id,{push_mode:e.target.value},'PATCH');await refresh();}}catch(e){error(e.message);updatePane(id);}};
 q('.lw-push-once').onclick=()=>pushOnce(id);q('.lw-stop').onclick=async()=>{await action(id,'stop');};q('.lw-archive').onclick=async()=>{if(!confirm('归档此窗口并保留历史？正在执行的任务需要先停止。'))return;await action(id,'archive');tabs=tabs.filter(x=>x!==id);if(active===id)active=tabs.at(-1)||'main';await refresh();renderLayout();};
 q('.lw-attach').onclick=()=>q('[type=file]').click();q('[type=file]').onchange=async e=>{try{await addImages(id,[...e.target.files]);}catch(e){error(e.message);}e.target.value='';};
 input.addEventListener('paste',async e=>{const files=[...e.clipboardData.items].filter(i=>i.kind==='file').map(i=>i.getAsFile()).filter(Boolean);if(files.length){e.preventDefault();try{await addImages(id,files);}catch(e){error(e.message);}}});
 q('form').onsubmit=async e=>{e.preventDefault();await send(id);};q('.lw-messages').onscroll=()=>{pane.scroll=q('.lw-messages').scrollTop;};q('.lw-latest').onclick=()=>{q('.lw-messages').scrollTop=q('.lw-messages').scrollHeight;q('.lw-latest').hidden=true;};
 return pane;
}
async function addImages(id,files){let list=attachments.get(id)||[];if(list.length+files.length>4)throw Error('最多添加 4 张图片');for(const file of files){if(!['image/png','image/jpeg','image/gif','image/webp'].includes(file.type)||file.size>10*1024*1024)throw Error('图片格式不支持或超过 10 MB');const data=await new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(String(r.result).split(',')[1]);r.onerror=()=>reject(Error('图片读取失败'));r.readAsDataURL(file);});list.push({mime_type:file.type,file_name:file.name,data});}attachments.set(id,list);updatePane(id);}
function updateButtons(id){const p=panes.get(id),s=snapshots.get(id),w=byId(id);if(!p||!w)return;const input=p.q('textarea');input.style.height='auto';const minimum=parseFloat(getComputedStyle(input).minHeight)||42;input.style.height=Math.min(180,Math.max(minimum,input.value?input.scrollHeight:minimum))+'px';const busy=activeStates.includes(s?.turns.at(-1)?.status||state(w));p.q('[type=submit]').disabled=!connected||!!w.archived||busy||inFlight.has(id)||(!p.q('textarea').value.trim()&&!(attachments.get(id)||[]).length)||w.status!=='ready'||!!w.creating||!!w.creationUnknown;p.q('.lw-stop').disabled=!connected||!!w.archived||!busy||!!w.provisional;p.q('.lw-archive').disabled=!connected||!!w.archived||busy||!!w.provisional;p.q('.lw-push-once').disabled=!!w.archived||s?.turns.at(-1)?.status!=='completed';p.q('textarea').readOnly=!!w.archived||!!w.creating;p.q('.lw-rename').disabled=!!w.archived||!!w.creating;p.q('.lw-attach').disabled=!!w.creating;p.q('.lw-push').disabled=!!w.archived||!!w.creating;}
function updatePane(id){
 const p=panes.get(id),w=byId(id),s=snapshots.get(id);if(!p||!w)return;p.root.setAttribute('aria-label',windowLabel(w));p.q('.lw-number').textContent=identifier(w);p.q('.lw-number').hidden=!!w.provisional;p.q('h2').textContent=w.title;p.q('textarea').placeholder=w.provisional?'输入第一条消息，开始新会话…':'发送到 '+identifier(w);p.q('.lw-status').textContent=labels[s?.turns.at(-1)?.status||state(w)];if(document.activeElement!==p.q('.lw-push'))p.q('.lw-push').value=w.push_mode;
 const push=s?.pushes.find(item=>item.turn_id===s.turns.at(-1)?.id);p.q('.lw-delivery').textContent=push?(deliveryLabels[push.status]||push.status):pushLabels[w.push_mode];
 const attach=p.q('.lw-attachments');attach.replaceChildren();const images=attachments.get(id)||[];attach.hidden=!images.length;images.forEach((img,i)=>{const chip=el('span','lw-attachment',img.file_name);chip.append(button('×',()=>{images.splice(i,1);attachments.set(id,images);updatePane(id);}));attach.append(chip);});
 if(s&&!root.hidden&&selected().includes(id)){const hash=JSON.stringify([s.messages,s.permission,s.permission_submitted,s.turns.at(-1)?.status,w.creationUnknown]);if(hash!==p.hash){p.hash=hash;const log=p.q('.lw-messages'),bottom=log.scrollHeight-log.scrollTop-log.clientHeight<90,old=log.scrollTop;log.replaceChildren();if(!s.messages.length)log.append(el('p','lw-empty-hint',w.provisional?(w.creationUnknown?'窗口创建结果待核对，请从历史窗口检查；未自动重复创建。':'空白页尚未创建会话，发送第一条消息后开始。'):'这是一个独立的新窗口，发送消息开始任务。'));
 for(const message of s.messages){const row=el('article','lw-message '+(message.sender==='user'?'user':'assistant'));row.dataset.messageId=message.id;row.append(el('small','lw-sender',message.sender==='user'?'你':'大小姐'));
 if(message.type==='progress'){row.append(progressCard(id,message));}else if(message.type==='card'){const card=el('div','agent-card');card.dataset.color=message.card?.color||'blue';card.append(el('div','agent-card-head',message.card?.title||'执行进展'));const body=el('div','agent-card-body');body.append(md(message.text));card.append(body);row.append(card);}else if(message.type==='file'){const a=el('a','',message.text);a.href=message.url;a.download='';row.append(a);}else if(message.type==='image'){const img=el('img','lw-image');img.src=message.url;img.alt=message.text;row.append(img);}else {const body=el('div','lw-bubble');body.append(message.sender==='user'?el('p','',message.text):md(message.text,false));row.append(body);}for(const url of message.images||[]){const img=el('img','lw-image');img.src=url;img.alt='已发送图片';row.append(img);}log.append(row);}
 if(s.permission)log.append(permissionCard(id,s));
 requestAnimationFrame(()=>{if(bottom)log.scrollTop=log.scrollHeight;else{log.scrollTop=old;p.q('.lw-latest').hidden=false;}});}
 if(selected().includes(id))seen.set(id,s.cursor);
 }updateButtons(id);
}
function progressCard(windowId,message){
 const progress=message.progress||{},items=progress.items||[],state=progress.state||'running',key=windowId+':'+(message.turn_id||message.id);
 const card=el('details','agent-card lw-progress'),summary=el('summary','agent-card-head'),body=el('div','agent-card-body');card.dataset.turn=message.turn_id||message.id;
 card.dataset.color=state==='completed'?'green':['failed','stopped','interrupted'].includes(state)?'orange':'blue';
 const recorded=Number.isInteger(progress.total)?progress.total:items.length;
 summary.append(el('strong','','CC · '+(labels[state]||'进行中')),el('span','lw-progress-count',recorded+' 条过程记录'+(progress.duration?' · 用时 '+progress.duration:'')),el('span','lw-progress-toggle','展开'));
 card.append(summary,body);let rendered=false;
 function populate(){if(rendered)return;rendered=true;
  if(!items.length)body.append(el('p','lw-progress-empty','本轮暂无工具执行记录。'));
  for(const item of items){const entry=el('div','lw-progress-entry'),names={tool_use:'调用',tool_result:'结果',error:'执行异常',info:'进展',thinking:'思考'};
   entry.dataset.kind=item.kind||'info';
   entry.append(el('strong','lw-progress-label',(names[item.kind]||'进展')+(item.tool?' · '+item.tool:'')),el('pre','',item.text||''));body.append(entry);
  }
  if(progress.hidden)body.append(el('p','lw-progress-empty','另有 '+progress.hidden+' 条模型思考，未在此展开。'));
  if(progress.truncated)body.append(el('p','lw-progress-empty','仅展示最近的执行记录。'));
 }
 card.open=progressOpen.has(key);if(card.open)populate();
 card.addEventListener('toggle',()=>{if(!card.isConnected)return;if(card.open){populate();progressOpen.add(key);}else progressOpen.delete(key);save();});return card;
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
  const data=await api('/'+target+'/send',{text,client_id:clientId,images});snapshots.set(target,data);draft(target,'');const current=panes.get(target);if(current)current.q('textarea').value='';attachments.delete(target);await refresh();
 }catch(e){error(e.message);if(!pendingWindows.has(target))await refreshWindow(target).catch(()=>{});}
 finally{inFlight.delete(id);inFlight.delete(target);updatePane(target);}
}
async function action(id,name){try{await api('/'+id+'/'+name,{});await refresh();}catch(e){error(e.message);}}
async function pushOnce(id){try{const s=snapshots.get(id),last=s?.pushes.find(p=>p.turn_id===s.turns.at(-1)?.id);let urgent=false;if(last?.status==='quiet'){urgent=confirm('本轮推送已因免打扰跳过。是否标记为紧急并推送本轮？');if(!urgent)return;}const r=await api('/'+id+'/push',{urgent});error(r.status==='sent'?'这一轮已经推送过，不会重复发送。':'已提交推送；免打扰期间默认跳过。');await refreshWindow(id);}catch(e){error(e.message);}}
async function refreshWindow(id){if(!id||!byId(id))return;if(byId(id).provisional){updatePane(id);return;}const version=(requestVersions.get(id)||0)+1;requestVersions.set(id,version);try{const s=await api('/'+id+'/messages');if(requestVersions.get(id)!==version)return;snapshots.set(id,s);connected=s.connected;updatePane(id);list();}catch(e){error(e.message);}}
async function refresh(){if(!enabled||!workspace)return;const data=await api();connected=data.connected;windows=data.windows;if(archiveView){const archived=await api('?archived=1');archivedWindows=archived.windows;}const deep=new URL(location.href).searchParams.get('window');if(deep&&byId(deep)&&!resolvedInitialLink){active=deep;if(!tabs.includes(deep))tabs.push(deep);resolvedInitialLink=true;url(deep,true);}tabs=tabs.filter(id=>byId(id));if(active!=='main'&&!byId(active))active='main';renderLayout();const changed=[...dirtyWindows];dirtyWindows.clear();await Promise.all([...new Set([...selected(),...changed])].map(refreshWindow));}
function scheduleRefresh(){if(refreshTimer||!visible())return;refreshTimer=setTimeout(()=>{refreshTimer=null;refresh().catch(e=>error(e.message));},180);}
function connect(){if(source||!enabled)return;source=new EventSource(base+'/events');source.addEventListener('changed',e=>{try{const id=JSON.parse(e.data).window_id;dirtyWindows.add(id);}catch{}scheduleRefresh();});source.addEventListener('reset',scheduleRefresh);source.addEventListener('connection',e=>{try{connected=JSON.parse(e.data).connected;list();selected().forEach(updatePane);}catch{};scheduleRefresh();});source.onerror=()=>{streamError=true;if(visible())error('页面连接暂时中断，正在重连；未自动重发消息。');};source.onopen=()=>{if(streamError){streamError=false;error('');}if(visible())refresh().catch(()=>{});};}
let resolvedInitialLink=false;
function boot(data){if(booted)return;booted=true;enabled=data?.features?.local_windows===true;if(!enabled)return;queueMicrotask(()=>{if(!shell())return;const deep=new URL(location.href).searchParams.get('window');if(!deep){resolvedInitialLink=true;}connect();refresh().catch(e=>error(e.message));});}
document.addEventListener('workbench:agents',e=>boot(e.detail));if(window.WorkbenchAgents)boot(window.WorkbenchAgents);
document.addEventListener('workbench:view',e=>{if(e.detail.view==='daxiaojie'&&enabled&&workspace){const id=new URL(location.href).searchParams.get('window');if(id&&byId(id)){active=id;if(!tabs.includes(id))tabs.push(id);}connect();renderLayout();refresh().catch(e=>error(e.message));}});
window.addEventListener('popstate',()=>{if(visible()){const id=new URL(location.href).searchParams.get('window');select(id||'main',false);}});window.addEventListener('resize',()=>{if(enabled&&workspace)renderLayout();});window.addEventListener('pagehide',()=>{source?.close();source=null;});window.addEventListener('pageshow',()=>{if(enabled&&workspace)connect();});document.addEventListener('visibilitychange',()=>{if(visible()&&enabled)refresh().catch(()=>{});});setInterval(()=>{if(enabled&&visible())refresh().catch(e=>error(e.message));},4000);
})();
