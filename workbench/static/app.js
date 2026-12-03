'use strict';
const $ = selector => document.querySelector(selector);
const token = $('meta[name=reminder-token]').content;
let state = null, currentView = 'overview', dirty = false, saving = false, settingsRevision = 0, tunnelBusy = false;
let taskFilter = (()=>{try{const v=localStorage.getItem('dafeiyu.task-filter');return ['all','active','finished'].includes(v)?v:'active';}catch{return 'active';}})(), workTab = 'tasks', workScope = 'all', toastTimer, lastConnectionError = '', taskRequestKey = null;
const cache = new WeakMap();
const names = {'local-windows':'本地窗口',files:'文件',codex:'Codex 聊天记录',claude:'Claude 聊天记录',fish:'小鱼',bailong:'白龙',hakimi:'哈基米',daxiaojie:'大小姐',inbox:'文本箱',overview:'总览',work:'定时任务',auto:'AI 任务',activity:'执行记录',runs:'检查记录',items:'事项',timeline:'时间线',inspection:'检查待办',settings:'设置'};
const descriptions = {'local-windows':'独立窗口，可同时推进多个任务。',files:'浏览本地磁盘并下载原文件。',codex:'查看官方 Codex、白龙与小鱼的历史对话。',claude:'查看 Windows、WSL 与大小姐的历史对话。',activity:'回看实际执行过程、结果、产物与通知状态。',runs:'回看检查待办的历史结果、读取情况与异常。',fish:'桌面和工作台里的同一个伙伴。',bailong:'在网页上和白龙（Codex）对话，与飞书同源。',hakimi:'Antigravity · 飞书同步与独立窗口。',daxiaojie:'在网页上和大小姐对话，与飞书同源。',inbox:'手机飞书发文字，电脑查看和复制。',overview:'',work:'安排查询与通知，到点执行，随时查看结果。',auto:'给出目标，选择轮数，让下一步接着发生。',items:'跟进每一件事，完成后停止后续提醒。',timeline:'事项、提醒与系统任务在时间上的统一视图。',inspection:'定时读取邮件、飞书与对话，整理事项并安排提醒。',settings:'模型、预算与提醒规则；检查待办的设置在它自己的任务里。'};
const statusNames = {open:'待处理',pending:'等待到期',ready:'已就绪',retry:'等待重试',unknown:'待核对',sending:'发送中',sent:'已发送',expired:'已过期',completed:'已完成',dismissed:'已取消',cancelled:'已取消',deferred:'已暂缓',suppressed:'已停止',scheduled:'已安排',legacy:'已安排',failed:'失败',uncertain:'待核对',creating:'待核对',running:'执行中',partial:'部分失败',interrupted:'已中断',paused:'已暂停',interrupted_send:'待核对'};
const actionNames = {query:'信息查询',notify:'发送通知',scan:'例行检查',mcd:'麦当劳优惠',location:'城市定位（已移除）'};
const sourceNames = {tracker:'招聘记录',tasks:'飞书任务',calendar:'飞书日历',mail_primary:'主邮箱',mail_secondary:'备用邮箱',codex:'Codex 对话',claude:'Claude 对话'};
const originNames = {scan:'来自规划',web:'手动创建',schedule:'定时计划',capability:'能力创建'};
const paths = {home:'M3 10 12 3l9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1Z',play:'m8 5 11 7-11 7Z',check:'M8 6h12M8 12h12M8 18h12M3 6h.01M3 12h.01M3 18h.01',bell:'M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4',history:'M3 10a9 9 0 1 1 2 8M3 4v6h6M12 7v5l3 2',settings:'M4 7h16M4 17h16M8 4v6M16 14v6',globe:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM3 12h18M12 3c-5 5-5 13 0 18 5-5 5-13 0-18',chevron:'m7 10 5 5 5-5',arrow:'M5 12h14m-5-5 5 5-5 5',external:'M14 3h7v7m0-7L10 14M10 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-5',refresh:'M20 8a8 8 0 0 0-14-3L3 8m0-5v5h5M4 16a8 8 0 0 0 14 3l3-3m0 5v-5h-5',plus:'M12 5v14M5 12h14',close:'m6 6 12 12M6 18 18 6',menu:'M4 6h16M4 12h16M4 18h16',clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 7v5l3 2',search:'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0Zm-2 5 6 6'};
Object.assign(paths, {
  folder:'M3 7h7l2-3h9v16H3ZM3 7V4h7l2 3',
  timeline:'M5 3v18M5 6h14M5 12h10M5 18h14M3 6h4M3 12h4M3 18h4',
  sparkles:'m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5ZM20 2v4M18 4h4',
  'list-play':'M4 5h16M4 12h7M4 19h7m4-10 6 4-6 4Z',
  terminal:'M4 4h16v16H4Zm3 4 4 4-4 4m6 0h4',
  message:'M21 11a8 8 0 0 1-8 8H7l-4 3V11a8 8 0 0 1 8-8h2a8 8 0 0 1 8 8ZM7 9h10M7 13h7',
  fish:'M3 12c3.5-4.5 8.5-6 13-3.5L21 5v14l-5-3.5C11.5 18 6.5 16.5 3 12Zm6.5-1h.01',
  server:'M4 3h16v7H4ZM4 14h16v7H4ZM7 6.5h.01M7 17.5h.01M11 6.5h6M11 17.5h6',
  'clipboard-check':'M9 4H5v17h14V4h-4M9 2h6v5H9Zm-1 12 3 3 5-6',
});
const icon = name => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[name]||paths.arrow}"/></svg>`;
document.querySelectorAll('[data-icon]').forEach(node => {node.innerHTML=icon(node.dataset.icon);});
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function paint(selector, markup){const node=typeof selector==='string'?$(selector):selector;if(cache.get(node)!==markup){node.innerHTML=markup;cache.set(node,markup);}}
const date = value => {if(!value)return '未设置';const d=new Date(value);return Number.isNaN(d.getTime())?'时间无效':new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',...(d.getFullYear()!==new Date().getFullYear()?{year:'numeric'}:{}),month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(d);};
const badge = (status,label) => `<span class="badge ${['completed','scheduled','sent'].includes(status)?'good':['failed','interrupted','expired'].includes(status)?'bad':['partial','uncertain','creating','running','retry','unknown'].includes(status)?'warn':''}">${escapeHTML(label||statusNames[status]||status)}</span>`;
const empty = (title,description='') => `<div class="empty"><b>${escapeHTML(title)}</b>${description?`<p>${escapeHTML(description)}</p>`:''}</div>`;
const emptyRow = (columns,title,description='') => `<tr><td colspan="${columns}" class="empty-cell">${empty(title,description)}</td></tr>`;
const rowButton = (key,id,label='查看详情') => `<button class="icon-button" data-${key}="${escapeHTML(id)}" aria-label="${escapeHTML(label)}">${icon('arrow')}</button>`;
const titleButton = (key,id,title) => `<button class="record-title" data-${key}="${escapeHTML(id)}">${escapeHTML(title)}</button>`;
const paragraph = value => `<p class="detail-copy">${escapeHTML(value||'暂无记录')}</p>`;
const section = (title,content) => `<section class="detail-section"><h3>${escapeHTML(title)}</h3>${content}</section>`;
const facts = pairs => `<dl class="detail-facts">${pairs.map(([key,value])=>`<div><dt>${escapeHTML(key)}</dt><dd>${escapeHTML(value??'未设置')}</dd></div>`).join('')}</dl>`;
const technical = value => `<details class="technical"><summary>技术详情</summary><pre>${escapeHTML(JSON.stringify(value,null,2))}</pre></details>`;
function webLink(value,label){try{const url=new URL(value);if(!['https:','http:'].includes(url.protocol))return '';return `<a href="${escapeHTML(url.href)}" target="_blank" rel="noopener noreferrer">${escapeHTML(label||url.hostname)} ↗</a>`;}catch{return '';}}
function feishuLink(value){try{const url=new URL(value);if(url.protocol==='https:'&&(url.hostname==='applink.feishu.cn'||url.hostname==='feishu.cn'||url.hostname.endsWith('.feishu.cn')))return webLink(url.href,'在飞书查看');}catch{}return '';}
function notice(message,error=false){clearTimeout(toastTimer);$('#notice').textContent=message;$('#notice').className='toast'+(error?' error':'');$('#notice').hidden=false;toastTimer=setTimeout(()=>{$('#notice').hidden=true;},error?8000:4000);}
function askConfirm(text,label='确认执行'){return new Promise(resolve=>{const dialog=$('#confirm-dialog');$('#confirm-text').textContent=text;$('#confirm-ok').textContent=label;dialog.returnValue='';const done=()=>{dialog.removeEventListener('close',done);resolve(dialog.returnValue==='ok');};dialog.addEventListener('close',done);dialog.showModal();});}
async function api(path,body,retried=false){const response=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Reminder-Token':token},body:JSON.stringify(body)});let result;try{result=await response.json();}catch{throw Error('服务暂时不可用，请稍后重试。');}if(response.status===409&&result.confirm_required&&!retried){if(!await askConfirm(result.error||'这个操作需要确认'))throw Error('已取消');return api(path,{...(body||{}),confirm:true},true);}if(!response.ok)throw Error(result.error||'操作失败');return result;}
function closeNavigation(restoreFocus=false){window.WorkbenchNavigation.dismiss(restoreFocus);}
function show(view,navigate=true){
  if(['local-windows','fish','bailong','hakimi'].includes(view))view='daxiaojie';if(view==='reminders')view='items';if(!names[view])view='overview';
  const changed=currentView!==view;currentView=view;document.body.dataset.view=view;
  document.querySelectorAll('.view').forEach(node=>node.hidden=node.id!==view);
  window.WorkbenchNavigation.sync(view);
  $('#breadcrumb').textContent=names[view];$('#page-title').textContent=names[view];
  $('#page-description').textContent=descriptions[view];document.title=names[view]+' · 大肥鱼';
  $('.page-head [data-new-task]').hidden=!['overview','work'].includes(view);$('#page-new-auto').hidden=!['overview','auto'].includes(view);
  $('#page-new-auto').className='button '+(view==='auto'?'primary':'secondary');$('#page-eyebrow').textContent='';$('#page-description').hidden=true;
  closeNavigation();toggleRemote(false);
  if(changed){window.scrollTo({top:0,behavior:'instant'});if(navigate)$('#page-title').focus({preventScroll:true});}
  if(navigate){const url=new URL(location.href);url.pathname=view==='fish'?'/fish':view==='files'?'/files':'/';url.search='';if(!['overview','fish','files'].includes(view))url.searchParams.set('view',view);if(url.href!==location.href)history.pushState({view},'',url);}
  if(changed&&state){render();refresh();}
  document.dispatchEvent(new CustomEvent('workbench:view',{detail:{view}}));
}
function taskStatus(task){return task.status==='completed'?({query:'查询完成',scan:'检查完成',notify:'处理完成'}[task.action]||'执行完成'):statusNames[task.status]||task.status;}
function taskNotification(task){const note=(state.notifications||[]).find(n=>n.task_id===task.id);if(note)return badge(note.status);if(!task.notify)return '<span class="muted">不通知</span>';if(task.status==='cancelled')return '<span class="muted">已停止</span>';return `<span class="muted">${['failed','expired'].includes(task.status)?'未生成':'等待结果'}</span>`;}
function timeBadge(value){return `<span class="time-badge ${value.phase}"><i></i>${escapeHTML(value.label)}</span>`;}
function compactText(value,limit=86){return plainResult(value).replace(/\s+/g,' ').slice(0,limit);}
function dateShort(value){return value?new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Taipei',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(value)):'—';}
function relatedReminder(item){return [...state.reminders].filter(r=>r.item_id===item.item_id&&['scheduled','legacy'].includes(r.status)&&ReminderTime.timestamp(r.notify_at)!==null).sort((a,b)=>{const af=new Date(a.notify_at)>new Date(),bf=new Date(b.notify_at)>new Date();return bf-af||(af?a.notify_at.localeCompare(b.notify_at):b.notify_at.localeCompare(a.notify_at));})[0];}
const INSPECTION_ID='schedule:nightly-scan',RECENT_MS=72*3600e3;
let linkIssues=[],linkCheckedAt=0;
async function checkLinks(){if(Date.now()-linkCheckedAt<600000)return;linkCheckedAt=Date.now();try{const r=await api('/api/links');linkIssues=(r.checks||[]).filter(c=>c.status==='error');if(currentView==='overview'&&state)renderOverview();}catch{linkCheckedAt=0;}}
const actionButton=(key,id,label)=>`<button class="button secondary compact" data-${key}="${escapeHTML(id)}">${escapeHTML(label)}</button>`;
const shanghai=(value,options)=>new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',...options}).format(new Date(value));
const clockTime=value=>shanghai(value,{hour:'2-digit',minute:'2-digit',hour12:false});
const dayKey=value=>shanghai(value,{year:'numeric',month:'2-digit',day:'2-digit'});
function dayLabel(value){const key=dayKey(value),today=dayKey(Date.now()),tomorrow=dayKey(Date.now()+864e5);const label=shanghai(value,{month:'long',day:'numeric',weekday:'short'});return key===today?'今天 · '+label:key===tomorrow?'明天 · '+label:label;}
// Only what needs a decision or a fix; nothing here is decoration.
function attentionRows(){
  const rows=[],recent=value=>value&&Date.now()-new Date(value)<RECENT_MS;
  for(const x of state.inspection?.issues||[])rows.push({level:x.kind==='failure'?'bad':'warn',title:x.title,detail:x.detail+(x.since&&x.since!==x.at?` · 自 ${dateShort(x.since)} 起`:'')+(x.kind==='failure'&&state.inspection.retry_at?` · ${dateShort(state.inspection.retry_at)} 自动重试`:''),action:`<button class="button secondary compact" data-go="inspection">查看</button>`});
  for(const c of linkIssues)rows.push({level:'bad',title:c.name+' 连接异常',detail:c.hint||c.detail,action:`<button class="button secondary compact" data-go="settings">查看</button>`});
  for(const t of state.auto?.tasks||[]){
    if(t.status==='waiting_user')rows.push({level:'warn',kind:'ai',title:t.title,detail:t.rounds>=t.max_rounds?'轮次用完，等你决定':'等你回答',action:actionButton('auto-detail',t.id,'去处理')});
    else if(t.status==='running'&&t.error)rows.push({level:'bad',title:t.title,detail:compactText(t.error,160),action:actionButton('auto-detail',t.id,'查看')});
  }
  const deciding=state.items.filter(x=>x.is_following&&x.needs_decision);
  if(deciding.length===1)rows.push({level:'warn',kind:'decide',title:deciding[0].title,detail:'提醒两次仍无进展',action:actionButton('item',deciding[0].item_id,'去决定')});
  else if(deciding.length)rows.push({level:'warn',kind:'decide',title:`${deciding.length} 个事项等你决定`,detail:'提醒两次仍无进展',tip:deciding.map(x=>x.title).join('\n'),action:`<button class="button secondary compact" data-go="items">去决定</button>`});
  for(const t of state.work_tasks||[])if(t.action!=='scan'&&['failed','expired'].includes(t.status)&&recent(t.updated_at))rows.push({level:'bad',title:t.title,detail:compactText(t.error||'执行未完成',160),action:actionButton('task',t.id,'查看')});
  for(const n of state.notifications||[])if(['failed','unknown'].includes(n.status)&&recent(n.updated_at||n.created_at))rows.push({level:'bad',title:'结果通知未送达',detail:compactText(n.error||statusNames[n.status],160),action:actionButton('notification',n.id,'查看')});
  for(const r of state.reminders)if(['failed','uncertain','creating'].includes(r.status)&&recent(r.updated_at))rows.push({level:'warn',title:r.title,detail:r.error||'飞书提醒的安排结果待核对',action:actionButton('reminder',r.id,'查看')});
  for(const j of state.sync_jobs||[])if(j.status==='blocked'||(j.status==='retry'&&j.last_error))rows.push({level:'warn',title:itemTitle(j.item_id),detail:'事项进展未能同步到飞书：'+compactText(j.last_error||'等待同步',120),action:actionButton('item',j.item_id,'查看')});
  return rows;
}
function agendaEvents(){
  const now=Date.now(),following=state.items.filter(x=>x.is_following),events=[];
  for(const x of following)if(x.deadline&&new Date(x.deadline)>now)events.push({kind:'item',id:x.item_id,title:x.title,time:x.deadline,label:'截止'});
  for(const r of state.reminders)if(ReminderTime.reminder(r).phase==='future'&&following.some(x=>x.item_id===r.item_id&&x.next_reminder_at===r.notify_at))events.push({kind:'item',id:r.item_id,title:itemTitle(r.item_id),time:r.notify_at,label:'提醒'});
  for(const t of state.work_tasks||[])if(t.action!=='scan'&&['pending','ready','retry'].includes(t.status)&&(t.execute_at||t.requested_for))events.push({kind:'task',id:t.id,title:t.title,time:t.execute_at||t.requested_for,label:t.action==='notify'?'通知':'查询'});
  events.sort((a,b)=>new Date(a.time)-new Date(b.time));
  const horizon=dayKey(now+864e5),soon=events.filter(e=>dayKey(e.time)<=horizon);
  return {events:soon.length?soon:events.slice(0,3),later:!soon.length&&events.length>0,all:events};
}
function agendaMarkup({events,later}){
  if(!events.length)return empty('接下来没有安排','新的事项和提醒会出现在这里。');
  let day='',html=later?'<p class="agenda-note">今明两天没有安排，最近的是：</p>':'';
  for(const e of events.slice(0,7)){const label=dayLabel(e.time);if(label!==day){day=label;html+=`<div class="agenda-day">${escapeHTML(label)}</div>`;}html+=`<div class="agenda-row" title="${escapeHTML(e.title+' · '+ReminderTime.relative(e.time))}"><span class="agenda-time">${clockTime(e.time)}</span><div class="agenda-main">${titleButton(e.kind,e.id,e.title)}</div><span class="agenda-tag">${e.label}</span></div>`;}
  return html;
}
const levelStatus={good:'completed',bad:'failed',warn:'running'};
function inspectionState(i){
  if(!i)return {level:'',label:'读取中',line:''};
  const last=i.last_success;
  if(!i.enabled)return {level:'',label:'已停用',line:'开启后按设定时刻检查。'};
  if(i.running)return {level:'warn',label:'检查中',line:'正在读取邮件、飞书和对话…'};
  if(i.failure_streak)return {level:'bad',label:i.failure_streak>1?`连续 ${i.failure_streak} 次失败`:'上次失败',line:(i.retry_at?`${dateShort(i.retry_at)} 自动重试 · `:'')+`最后一次成功：${last?dateShort(last.started_at):'无'}`};
  if(!last)return {level:'',label:'尚未检查',line:'还没有完成过检查。'};
  return {level:'good',label:'正常',line:`上次 ${dateShort(last.started_at)}${last.summary?' · '+last.summary:''}`};
}
const legendDot=(cls,label,count)=>`<span class="legend-item"><i class="swatch ${cls}"></i>${label}<b>${count}</b></span>`;
// Mark sizes are applied through CSSOM because the page policy blocks inline style attributes.
function sizeMarks(root){root.querySelectorAll('[data-grow]').forEach(n=>n.style.flexGrow=n.dataset.grow);root.querySelectorAll('[data-h]').forEach(n=>n.style.height=n.dataset.h+'%');root.querySelectorAll('[data-w]').forEach(n=>n.style.width=n.dataset.w+'%');}
function tile(label,value,viz,foot,unit=''){return `<span class="kpi-label">${label}</span><span class="kpi-value">${value}${unit?`<small>${unit}</small>`:''}</span><span class="kpi-viz">${viz}</span><span class="kpi-foot">${foot}</span>`;}
// Thin segmented bar: one whole split into exclusive parts, widths proportional, 2px gaps.
function segmentBar(parts){const total=parts.reduce((n,p)=>n+p.value,0)||1;return `<span class="segment-bar" role="img" aria-label="${escapeHTML(parts.map(p=>p.label+' '+p.value).join('，'))}">${parts.filter(p=>p.value).map(p=>`<i class="${p.cls}" data-grow="${p.value}" title="${escapeHTML(p.label+'：'+p.value)}"></i>`).join('')}</span>`;}
function weekColumns(){
  const now=Date.now(),days=[...Array(7)].map((_,n)=>({key:dayKey(now+n*864e5),at:now+n*864e5,count:0}));
  for(const e of agendaEvents().all){const d=days.find(x=>x.key===dayKey(e.time));if(d)d.count++;}
  const peak=Math.max(1,...days.map(d=>d.count));
  const cols=days.map((d,n)=>`<span class="week-col${n===0?' today':''}" title="${escapeHTML(shanghai(d.at,{month:'numeric',day:'numeric',weekday:'short'})+'：'+d.count+' 项')}"><i data-h="${d.count?Math.max(12,Math.round(d.count/peak*100)):0}"></i><em>${n===0?'今':n===1?'明':shanghai(d.at,{weekday:'narrow'})}</em></span>`).join('');
  return {total:days.reduce((n,d)=>n+d.count,0),markup:`<span class="week-chart" role="img" aria-label="${escapeHTML('未来 7 天每天的安排：'+days.map(d=>d.count).join('、'))}">${cols}</span>`};
}
function runStrip(i){
  const runs=[...(i?.runs||[])].filter(r=>r.status!=='running').slice(0,14).reverse();
  if(!runs.length)return '<span class="run-strip empty">还没有检查记录</span>';
  return `<span class="run-strip" role="img" aria-label="最近 ${runs.length} 次检查：${runs.filter(r=>['completed','partial'].includes(r.status)).length} 次成功">${runs.map(r=>{const ok=['completed','partial'].includes(r.status),bad=['failed','interrupted'].includes(r.status);return `<i class="${ok?'ok':bad?'bad':'idle'}${r.apply?'':' preview'}" title="${escapeHTML(dateShort(r.started_at)+' '+(r.apply?'':'预览 ')+(runLabels[r.status]||r.status))}"></i>`;}).join('')}</span>`;
}
function renderOverview(){
  checkLinks();
  const rows=attentionRows(),i=state.inspection,view=inspectionState(i);
  // Tile 1 - what needs you
  const problems=rows.filter(r=>r.level==='bad').length,decide=rows.filter(r=>r.kind==='decide').length,waiting=rows.length-problems-decide;
  paint('#kpi-attention',tile('需要你处理',rows.length,rows.length?`<span class="legend">${problems?legendDot('bad','异常',problems):''}${decide?legendDot('warn','待决定',decide):''}${waiting?legendDot('warn','待处理',waiting):''}</span>`:'<span class="legend"><span class="legend-item"><i class="swatch ok"></i>一切正常</span></span>',rows.length?'点击查看列表':'没有需要你处理的事','项'));
  $('#kpi-attention').classList.toggle('is-alert',problems>0);
  // Tile 2 - follow-ups split by how they are covered
  const following=state.items.filter(x=>x.is_following),need=following.filter(x=>x.needs_decision).length,planned=following.filter(x=>!x.needs_decision&&x.next_reminder_at).length,bare=following.length-need-planned;
  paint('#kpi-items',tile('跟进中事项',following.length,segmentBar([{label:'已安排提醒',value:planned,cls:'accent'},{label:'等你决定',value:need,cls:'warn'},{label:'未安排',value:bare,cls:'rest'}]),`<span class="legend">${legendDot('accent','已安排',planned)}${legendDot('warn','待决定',need)}${legendDot('rest','未安排',bare)}</span>`,'项'));
  // Tile 3 - load over the next 7 days
  const week=weekColumns(),next=agendaEvents().all[0];
  paint('#kpi-week',tile('未来 7 天',week.total,week.markup,next?`下一项 ${dateShort(next.time)}`:'暂无安排','项'));
  // Tile 4 - 检查待办 health
  paint('#kpi-inspection',`<span class="kpi-label">检查待办</span><span class="kpi-value kpi-state"><i class="swatch ${view.level==='good'?'ok':view.level||'rest'}"></i>${escapeHTML(view.label)}</span><span class="kpi-viz">${runStrip(i)}</span><span class="kpi-foot">${i?.retry_at?dateShort(i.retry_at)+' 自动重试':i?.next_at?'下次 '+dateShort(i.next_at):'未安排'}</span>`);
  $('#kpi-inspection').classList.toggle('is-alert',view.level==='bad');
  // Lists
  sizeMarks($('#overview'));
  $('#attention-panel').classList.toggle('is-clear',!rows.length);
  $('#attention-count').textContent=rows.length?`${rows.length} 项`:'';
  paint('#attention-list',rows.length?rows.map(x=>`<div class="attention-row ${x.level}"${x.tip?` title="${escapeHTML(x.tip)}"`:''}><span class="state-dot ${x.level}" aria-hidden="true"></span><b class="attention-title">${escapeHTML(x.title)}</b><span class="attention-detail">${escapeHTML(x.detail)}</span>${x.action}</div>`).join(''):'<p class="attention-clear"><span class="state-dot good" aria-hidden="true"></span>一切正常，没有需要你处理的事。</p>');
  paint('#upcoming-list',agendaMarkup(agendaEvents()));
  // AI tasks as a meter list: name, batch progress, rounds, state
  const rank=t=>t.status==='waiting_user'?0:t.status==='running'?1:2,tasks=[...(state.auto?.tasks||[])].sort((a,b)=>rank(a)-rank(b)||String(b.updated_at).localeCompare(String(a.updated_at))).slice(0,5);
  $('.ai-meters').hidden=!tasks.length;
  queueMicrotask(()=>sizeMarks($('#ai-meters')));
  paint('#ai-meters',tasks.map(t=>{const p=batchProgress(t);return `<div class="meter-row${t.status==='waiting_user'?' needs-you':''}">${titleButton('auto-detail',t.id,t.title)}<span class="meter" role="img" aria-label="本批次 ${p.done}/${p.total} 轮"><i data-w="${p.percent}"></i></span><span class="meter-figure">${p.done}/${p.total}</span>${autoBadge(t)}</div>`;}).join(''));
}
const itemRequests=new Map();
let scopedExecutions=null;
function followingBadge(item){return badge(item.status,item.is_completed?'已完成':item.status==='deferred'?'已暂缓':item.is_following?'跟进中':'已结束')+(item.needs_decision?'<span class="badge warn" title="已提醒 2 次仍无进展，系统不再提醒，等你决定继续跟进、暂缓还是放弃">需要你决定</span>':'');}
function itemControl(item){const action=item.is_following?'complete':'reopen';return `<button class="button ${item.is_following?'secondary':'quiet'} compact item-control" data-item-action="${action}" data-item-id="${escapeHTML(item.item_id)}" aria-label="${item.is_following?'标记完成':'恢复跟进'}：${escapeHTML(item.title)}">${item.is_following?'<span class="completion-circle"></span>标记完成':'恢复跟进'}</button>`;}
function renderItems(){
  const query=$('#item-search').value.toLowerCase(),filter=$('#item-filter').value;
  const rows=state.items.filter(x=>[x.title,x.source,x.progress_note].join(' ').toLowerCase().includes(query)).filter(x=>filter==='all'||(filter==='following'?x.is_following:x.is_completed)).sort((a,b)=>Number(b.is_following)-Number(a.is_following)||Number(b.needs_decision)-Number(a.needs_decision)||(a.next_reminder_at||'9999').localeCompare(b.next_reminder_at||'9999'));
  $('#item-count').textContent=`${rows.length} 项`;
  paint('#items-body',rows.length?rows.map(x=>`<tr class="${x.is_completed?'item-completed':''}"><td>${titleButton('item',x.item_id,x.title)}${x.reminder_sync_pending?'<span class="sync-note">提醒变更待同步</span>':''}</td><td data-label="跟进状态">${followingBadge(x)}</td><td data-label="下次提醒" class="numeric-date">${x.next_reminder_at?dateShort(x.next_reminder_at):x.is_following?'<span class="unscheduled" title="没有后续提醒，容易被遗忘">未安排</span>':'已停止'}</td><td data-label="事项日期" class="numeric-date">${x.deadline?dateShort(x.deadline):'—'}</td><td class="item-action-cell">${itemControl(x)}</td><td class="action-cell">${rowButton('item',x.item_id)}</td></tr>`).join(''):emptyRow(6,filter==='completed'?'暂无已完成事项':'没有匹配的事项'));
}
function duration(run){if(!run.finished_at)return '执行中';const seconds=Math.max(0,Math.round((new Date(run.finished_at)-new Date(run.started_at))/1000));return seconds<60?seconds+' 秒':Math.floor(seconds/60)+' 分 '+seconds%60+' 秒';}
function definitionBadge(task){if(task.active_status)return badge(task.active_status,task.active_status==='running'?'执行中':'已排队');return task.kind==='schedule'?badge(task.enabled?'scheduled':'paused',task.enabled?'已启用':'已关闭'):badge(task.status,['completed','failed','expired','cancelled'].includes(task.status)?'已结束':taskStatus(task));}
function executionRows(runs){return runs.map(r=>`<tr><td>${titleButton('execution',r.id,r.title)}</td><td data-label="开始时间" class="numeric-date">${dateShort(r.started_at)}</td><td data-label="用时">${duration(r)}</td><td data-label="执行结果">${badge(r.status)}</td><td class="action-cell">${rowButton('execution',r.id)}</td></tr>`).join('');}
function renderWork(){
  const view=state.task_view||{definitions:[],executions:[],execution_count:0},query=$('#task-search').value.trim().toLowerCase();
  const isTasks=workTab==='tasks';$('#task-table').hidden=!isTasks;$('#task-filters').hidden=!isTasks;$('#execution-table').hidden=isTasks;$('#task-scope').hidden=isTasks;$('#task-search').placeholder=isTasks?'搜索任务':'搜索执行记录';
  const options='<option value="all">全部任务</option>'+view.definitions.map(d=>`<option value="${escapeHTML(d.id)}">${escapeHTML(d.title)}</option>`).join('');paint('#task-scope',options);$('#task-scope').value=workScope;
  const tasks=view.definitions.filter(t=>[t.title,t.display_title,t.description,actionNames[t.action]].join(' ').toLowerCase().includes(query)).filter(t=>taskFilter==='all'||(taskFilter==='active'?t.enabled:!t.enabled));
  paint('#work-body',tasks.length?tasks.map(t=>`<tr><td>${titleButton('definition',t.id,t.display_title||t.title)}${t.kind==='once'&&t.origin?`<span class="badge">${escapeHTML(originNames[t.origin]||t.origin)}</span>`:''}<p class="sub task-purpose">${escapeHTML(t.description||actionNames[t.action]||t.action)}</p><button class="button secondary compact task-trigger" data-trigger-definition="${escapeHTML(t.id)}" ${t.can_trigger?'':'disabled'}>${t.active_status?'执行中／已排队':'立即执行'}</button></td><td data-label="执行方式">${t.kind==='schedule'?(t.daily_times?.length?t.daily_times.join('、'):'每天 '+String(t.daily_hour).padStart(2,'0')+':00'):'单次执行'}</td><td data-label="任务状态">${definitionBadge(t)}</td><td data-label="下次执行" class="numeric-date">${t.next_at?dateShort(t.next_at):'—'}</td><td data-label="最近执行">${t.last_run?badge(t.last_run.status):'<span class="muted">尚未执行</span>'}</td><td data-label="执行记录"><button class="text-button" data-definition-runs="${escapeHTML(t.id)}">${t.run_count} 次${icon('arrow')}</button></td><td class="action-cell">${rowButton('definition',t.id)}</td></tr>`).join(''):emptyRow(7,'没有匹配的任务'));
  const source=workScope!=='all'&&scopedExecutions?.id===workScope?scopedExecutions.rows:view.executions;
  const runs=source.filter(r=>(workScope==='all'||r.definition_id===workScope)&&[r.title,r.error].join(' ').toLowerCase().includes(query));
  const total=workScope!=='all'&&scopedExecutions?.id===workScope?scopedExecutions.total:view.execution_count;
  paint('#executions-body',runs.length?executionRows(runs):emptyRow(5,'暂无匹配的执行记录'));
  $('#task-queue-info').textContent=isTasks?`${tasks.length} 个任务`:`${total>source.length?'最近 '+source.length+' 条 / 共 '+total+' 次':runs.length+' 次执行'}`;
  renderResearchWork(query,isTasks);
}
function renderResearchWork(query,isTasks){
  const rows=(state.research_tasks||[]).filter(t=>t.title.toLowerCase().includes(query)).filter(t=>taskFilter==='all'||(taskFilter==='active'?['running','waiting_user'].includes(t.status):!['running','waiting_user'].includes(t.status)));
  $('#research-panel').hidden=!isTasks||!rows.length;
  paint('#research-body',rows.map(t=>`<div class="attention-row"><span>${autoBadge(t)}</span><b class="attention-title">${escapeHTML(t.title)}</b><span class="attention-detail">${escapeHTML(nextStep(t))}${t.next_at?' · '+escapeHTML(dateShort(t.next_at)):''}</span>${actionButton('auto-detail',t.id,'查看进展')}</div>`).join(''));
}
async function openDefinitionRuns(id){try{const data=await api('/api/definitions/'+encodeURIComponent(id));scopedExecutions={id,rows:data.executions.map(r=>({...r,title:data.task.title})),total:data.total};workScope=id;workTab='executions';$('#task-search').value='';updateTaskControls();show('work');renderWork();$('#detail-dialog').close();}catch(error){notice(error.message,true);}}
function scanTimes(schedule){try{const v=Array.isArray(schedule.daily_times)?schedule.daily_times:JSON.parse(schedule.daily_times||'[]');return v.length?v:[String(schedule.daily_hour).padStart(2,'0')+':00'];}catch{return [];}}
function scanConfigForm(i){
  const s=i.config,field=(name,label,min,max,unit)=>`<label>${label}<span class="input-unit"><input name="${name}" type="number" min="${min}" max="${max}" value="${escapeHTML(String(s[name]))}" required><span>${unit}</span></span></label>`;
  return `<form id="scan-config-form" class="scan-config"><div class="scan-config-switch"><div><b>启用检查待办</b><small>关闭后到点不再检查，也不能立即执行</small></div><label class="switch"><input name="enabled" type="checkbox" aria-label="启用检查待办" ${i.enabled?'checked':''}><span></span></label></div>`+
    `<label class="span-two">检查时刻<input name="times" type="text" value="${escapeHTML(i.times.join(', '))}" placeholder="09:00, 14:00, 20:00" required><small>逗号分隔，24 小时制，最多 8 个</small></label>`+
    `<div class="form-grid">${field('horizon_hours','关注未来',1,168,'小时')}${field('max_per_run','每轮最多安排',1,20,'条')}</div>`+
    `<p class="field-hint">读取范围与有效期在各个资料来源中设置。通知时段和每日上限在设置中统一管理。</p>`+
    `<div class="scan-config-foot"><span class="muted" data-scan-config-state role="status"></span><button class="button primary" type="submit">保存</button></div></form>`;
}
async function saveScanConfig(form){
  const f=form.elements,button=form.querySelector('[type=submit]'),status=form.querySelector('[data-scan-config-state]');
  const body={id:'nightly-scan',enabled:f.enabled.checked,times:f.times.value.trim(),horizon_hours:Number(f.horizon_hours.value),max_per_run:Number(f.max_per_run.value)};
  button.disabled=true;status.textContent='正在保存…';
  try{await api('/api/schedule/config',body);delete form.dataset.dirty;notice('检查待办设置已保存。');await refresh();const node=$('[data-scan-config-state]');if(node)node.textContent='已保存';}
  catch(error){status.textContent=error.message;}finally{button.disabled=false;}
}
document.addEventListener('input',event=>{const form=event.target.closest('#scan-config-form');if(form){form.dataset.dirty='1';form.querySelector('[data-scan-config-state]').textContent='有未保存的修改';}});
async function definitionDetail(id){if(id===INSPECTION_ID){if($('#detail-dialog').open)$('#detail-dialog').close();show('inspection');return;}try{
  const data=await api('/api/definitions/'+encodeURIComponent(id)),t=data.task;
  let content=definitionBadge(t)+(t.origin?`<span class="badge">${escapeHTML(originNames[t.origin]||t.origin)}</span>`:'')+`<h3 class="detail-title">${escapeHTML(t.display_title||t.title)}</h3>`+section('这个任务做什么',paragraph(t.description))+facts([['执行方式',t.kind==='schedule'?(t.daily_times?.length?t.daily_times.join('、'):'每天 '+String(t.daily_hour).padStart(2,'0')+':00'):'单次执行'],['下次执行',t.next_at?date(t.next_at):'—'],['累计执行',t.run_count+' 次']]);
  content+=section('读取哪些内容',paragraph(t.source_description));
  if(t.params?.sources?.length)content+=`<ul class="detail-list">${t.params.sources.map(url=>`<li>${webLink(url,url)}</li>`).join('')}</ul>`;
  if(t.params?.text)content+=section('通知原文',paragraph(t.params.text));
  content+=section('执行后会发生什么',paragraph(t.effect_description));
  content+=`<div class="detail-actions"><button class="button primary" data-trigger-definition="${escapeHTML(id)}" ${t.can_trigger?'':'disabled'}>${t.active_status?'执行中／已排队':'立即执行'}</button><button class="button secondary" data-definition-runs="${escapeHTML(id)}">查看执行记录</button><button class="button danger" data-delete-definition="${escapeHTML(id)}" data-kind="${escapeHTML(t.kind)}">删除任务</button>${t.kind==='once'&&(t.enabled||t.active_task_id)?`<button class="button danger" data-cancel-task="${escapeHTML(t.active_task_id||t.task_id)}">取消本次执行</button>`:''}</div>`;
  content+=section('最近执行',data.executions.length?`<ul class="detail-list">${data.executions.slice(0,5).map(r=>`<li><div class="source-row">${titleButton('execution',r.id,date(r.started_at))}${badge(r.status)}</div></li>`).join('')}</ul>`:paragraph(t.active_status?'已排队，开始后将在这里显示执行记录。':'尚无执行记录'));
  openDetail('任务详情',content);
}catch(error){notice(error.message,true);}}
let triggerDefinition=null,triggerRequests=new Map(),triggerSubmitting=false;
async function openTrigger(id){if(triggerSubmitting)return;try{
  const {task}=await api('/api/definitions/'+encodeURIComponent(id));
  if(!task.can_trigger){notice(task.active_status?'已有执行在排队或运行，请查看执行记录。':'此任务当前不能执行。',true);return;}
  triggerDefinition=task;triggerRequests=new Map();
  $('#trigger-task-title').textContent=task.display_title||task.title;
  $('#trigger-task-purpose').textContent=task.description;
  $('#trigger-task-effect').textContent=task.trigger_effect;
  $('#trigger-task-timing').textContent=task.kind==='schedule'?`原定时安排保留：下次 ${date(task.next_at)}。`:['pending','ready','retry'].includes(task.status)?'本次将提前执行，原定时间不会重复执行。':'本次会新增一条执行记录，历史结果保留。';
  $('#trigger-preview').hidden=task.action!=='scan';
  $('#trigger-submit').textContent=task.action==='notify'?'立即发送通知':'立即执行';
  $('#trigger-dialog').showModal();
}catch(error){notice(error.message,true);}}
async function triggerNow(preview){
  if(triggerSubmitting||!triggerDefinition)return;triggerSubmitting=true;
  $('#trigger-submit').disabled=$('#trigger-preview').disabled=true;
  if(!triggerRequests.has(preview))triggerRequests.set(preview,crypto.randomUUID());
  try{
    await api('/api/definitions/trigger',{definition_id:triggerDefinition.id,request_key:triggerRequests.get(preview),preview});
    await refresh();await definitionDetail(triggerDefinition.id);$('#trigger-dialog').close();
    notice(preview?'预览已排队，仅保存分析结果。':'已排队，执行进展会显示在此任务的记录中。');
  }catch(error){notice(error.message,true);}finally{triggerSubmitting=false;$('#trigger-submit').disabled=$('#trigger-preview').disabled=false;}
}
$('#trigger-submit').addEventListener('click',()=>triggerNow(false));
$('#trigger-preview').addEventListener('click',()=>triggerNow(true));
document.addEventListener('click',event=>{const button=event.target.closest('[data-trigger-definition]');if(button)openTrigger(button.dataset.triggerDefinition);});

async function executionDetail(id){return window.ExecutionRecords.open('work:'+id);}
const runLabels={completed:'完成',partial:'部分完成',failed:'失败',interrupted:'中断',cancelled:'已取消',paused:'已停用',running:'检查中'};
function renderInspection(){
  const i=state.inspection;if(!i)return;const view=inspectionState(i),latest=i.runs.find(r=>r.apply&&r.status!=='running');
  const facts=[i.failure_streak&&latest?.error?'原因：'+compactText(latest.error,140):'',view.level==='bad'?view.line:'',i.next_at?'下次 '+dateShort(i.next_at):'',i.times.length?'每天 '+i.times.join('、'):''].filter(Boolean).join(' · ');
  paint('#inspection-status',`<div class="inspection-summary">${badge(levelStatus[view.level]||'',view.label)}<h2>${escapeHTML(view.level==='bad'?'最近的检查没有成功，事项可能有遗漏':view.line)}</h2><p>${escapeHTML(facts)}</p></div><div class="inspection-actions"><button class="button secondary" data-go="runs">查看检查记录</button><button class="button primary" data-trigger-definition="${INSPECTION_ID}" ${i.enabled&&!i.running&&!i.retry_at?'':'disabled'}>立即检查</button></div>`);
  $('#inspection-sources-at').textContent=i.sources_at?'来自 '+dateShort(i.sources_at)+' 的检查':'';
  paint('#inspection-sources',i.sources.length?i.sources.map(x=>`<li class="source-item"><span class="state-dot ${x.ok?'good':'bad'}" aria-hidden="true"></span><span class="source-name">${escapeHTML(x.label)}</span><span class="source-state${x.ok?'':' bad'}" title="${escapeHTML(x.error)}">${x.ok?'读取成功':escapeHTML(compactText(x.error||'读取失败',60))}</span></li>`).join(''):`<li>${empty('还没有读取记录')}</li>`);
  if(!$('#scan-config-form')?.dataset.dirty)paint('#inspection-config',scanConfigForm(i));
}
function renderInspectionRecords(){
  const i=state.inspection;if(!i)return;
  const filter=$('#run-filter').value,rows=i.runs.filter(r=>filter==='all'||(filter==='issues'?['failed','partial','interrupted'].includes(r.status):filter==='apply'?r.apply:!r.apply));
  $('#count-runs').textContent=`最近 ${i.runs.length} 次检查`+(i.run_count>i.runs.length?` / 共 ${i.run_count} 次`:'');
  paint('#runs-body',rows.length?rows.map(r=>`<tr><td class="numeric-date">${titleButton('run',r.id,date(r.started_at))}${r.apply?'':'<span class="badge">预览</span>'}</td><td data-label="结果">${badge(r.status,runLabels[r.status])}</td><td data-label="说明" class="run-note">${escapeHTML(r.error?compactText(r.error,120):r.summary||'—')}</td><td class="action-cell">${rowButton('run',r.id)}</td></tr>`).join(''):emptyRow(4,'没有对应的检查记录'));
}
function modelLabel(id){return (state?.model_policy?.options||[]).find(m=>m.id===id)?.label||id||'尚未执行';}
function updateModelPreview(){const f=$('#settings-form').elements,enabled=f.fallback_enabled.checked,primary=f.model.value,one=$('#fallback-model-1'),two=$('#fallback-model-2'),list=[one.value,two.value].filter(Boolean);one.disabled=two.disabled=!enabled;one.setCustomValidity(enabled&&one.value===primary?'备用模型不能与首选模型重复':'');two.setCustomValidity(enabled&&two.value&&(two.value===primary||two.value===one.value)?'备用模型不能重复':'');$('#model-chain-preview').textContent=enabled?[primary,...list].join(' → '):'自动降级已关闭，仅使用首选模型。';}
function renderModelSettings(){
  const options=state.model_policy?.options||[],primary=state.settings.model,choices=options.some(m=>m.id===primary)?options:[{id:primary,label:primary},...options];
  if(!dirty&&!saving){const markup=choices.map(m=>`<option value="${escapeHTML(m.id)}">${escapeHTML(m.id)}</option>`).join('');paint('#primary-model',markup);paint('#fallback-model-1','<option value="">不设置</option>'+markup);paint('#fallback-model-2','<option value="">不设置</option>'+markup);$('#primary-model').value=primary;$('#settings-form').elements.fallback_enabled.checked=state.settings.fallback_enabled;$('#fallback-model-1').value=state.settings.fallback_models?.[0]||'';$('#fallback-model-2').value=state.settings.fallback_models?.[1]||'';updateModelPreview();}
  paint('#model-cooldown-state',(state.model_policy?.cooldowns||[]).map(m=>`<p><span class="badge warn">等待恢复</span> ${escapeHTML(modelLabel(m.model))}<span class="sub"> · 下次尝试 ${escapeHTML(date(m.until_at))}</span></p>`).join(''));
}
function render(){
  if(!state)return;
  const draw={overview:renderOverview,work:renderWork,auto:renderAuto,items:renderItems,inspection:renderInspection,runs:renderInspectionRecords,settings:renderModelSettings};
  draw[currentView]?.();renderTunnel();
  if(currentView==='settings'&&!dirty&&!saving){
    for(const [key,value] of Object.entries(state.settings)){const field=$('#settings-form').elements.namedItem(key);if(field){if(field.type==='checkbox')field.checked=value;else field.value=value;}}
  }
  $('#database-path').textContent=state.database;
}
async function pageState(view){
  try{return await api('/api/state?view='+encodeURIComponent(view));}
  catch(error){
    // Older workbench processes predate hakimi in page_state's VIEWS; chat views
    // share the same empty payload, so use a known chat view until the next restart.
    if(view!=='hakimi'||error.message!=='页面不存在')throw error;
    return api('/api/state?view=daxiaojie');
  }
}
let refreshPromise=null;
async function refresh(manual=false){
  if(refreshPromise)return refreshPromise;
  const button=$('#refresh');
  const requestedView=currentView;
  if(manual===true){button.disabled=true;button.setAttribute('aria-busy','true');button.classList.add('is-loading');}
  refreshPromise=(async()=>{try{const result=await pageState(requestedView);if(requestedView!==currentView)return;state=result;if(currentView==='work'&&workTab==='executions'&&workScope!=='all'){const scoped=await api('/api/definitions/'+encodeURIComponent(workScope));scopedExecutions={id:workScope,rows:scoped.executions,total:scoped.total};}render();$('#connection').textContent='已连接';$('#connection').className='connection';lastConnectionError='';}catch(error){$('#connection').textContent='连接中断';$('#connection').className='connection offline';if(lastConnectionError!==error.message){notice(error.message,true);lastConnectionError=error.message;}}})();
  try{return await refreshPromise;}finally{refreshPromise=null;button.disabled=false;button.removeAttribute('aria-busy');button.classList.remove('is-loading');if(requestedView!==currentView)queueMicrotask(()=>refresh());}
}
function openDetail(title,markup){$('#detail-title').textContent=title;$('#detail-content').innerHTML=markup;if(!$('#detail-dialog').open)$('#detail-dialog').showModal();else $('#detail-content').scrollTop=0;}
function detailHeader(title,status,label){return badge(status,label)+`<h3 class="detail-title">${escapeHTML(title)}</h3>`;}
function listMarkup(rows,resolve){return `<ul class="detail-list">${rows.map(x=>`<li>${resolve(x)}</li>`).join('')}</ul>`;}
function itemTitle(id){return state.items.find(i=>i.item_id===id)?.title||'相关事项';}
async function runDetail(id){try{
  const r=await api('/api/runs/'+encodeURIComponent(id)),result=r.result||{},sources=Object.entries(r.sources||{});
  let content=detailHeader(r.mode==='APPLY'?'检查待办':'检查待办（预览）',r.status,runLabels[r.status]);
  content+=facts([['开始时间',date(r.started_at)],['结束时间',r.finished_at?date(r.finished_at):'尚未结束'],['执行方式',r.mode==='APPLY'?'正式执行':'预览']]);
  content+=`<div class="detail-stats"><span><b>${result.candidates?.length||0}</b>候选事项</span><span><b>${result.created?.length||0}</b>新增提醒</span><span><b>${result.skipped?.length||0}</b>已跳过</span></div>`;
  if(r.error)content+=section('异常说明',paragraph(r.error));
  if(result.created?.length)content+=section('新安排的提醒',listMarkup(result.created,x=>escapeHTML(itemTitle(x.item_id))+`<p class="sub">${date(x.notify_at)}</p>`));
  if(result.skipped?.length)content+=section('跳过的事项',listMarkup(result.skipped,x=>escapeHTML(itemTitle(x.item_id))+`<p class="sub">${escapeHTML(x.reason)}</p>`));
  const follow=result.followups||{};if(follow.created?.length)content+=section('后续安排',listMarkup(follow.created,x=>escapeHTML(x.title)+`<p class="sub">${date(x.at)} · ${x.kind==='remind'?'到点提醒':'到点查询'}</p>`));if(follow.skipped?.length)content+=section('未接受的安排',listMarkup(follow.skipped,x=>escapeHTML(x.reason||'未接受')));if(result.say?.task_id)content+=section('现在说一句',paragraph('已排入通知队列，马上发出。'));
  if(result.state_updates?.length)content+=section('事项进展',listMarkup(result.state_updates,x=>escapeHTML(itemTitle(x.item_id))+`<p class="sub">${escapeHTML(x.evidence||x.new_status||'已记录进展')}</p>`));
  if(result.errors?.length)content+=section('处理异常',listMarkup(result.errors,x=>escapeHTML(typeof x==='string'?x:x.error||x.reason||'处理未完成')));
  if(sources.length)content+=section('数据来源',sources.map(([key,value])=>`<div class="source-row"><span>${escapeHTML(value.label||sourceNames[key]||key)}</span>${badge(value.ok?'completed':'failed',value.ok?'读取成功':'读取失败')}</div>${value.error?`<p class="sub">${escapeHTML(value.error)}</p>`:''}`).join(''));
  content+=technical(r);openDetail('运行详情',content);
}catch(error){notice(error.message,true);}}
function taskDetail(id){const execution=(state.task_view?.executions||[]).find(r=>r.task_id===id);return definitionDetail(execution?.definition_id||'task:'+id);}
async function itemDetail(id){let item=state?.items.find(i=>i.item_id===id);if(!item){try{const data=await api('/api/state?view=items');if(state)state.items=data.items;item=data.items.find(i=>i.item_id===id);}catch(error){notice(error.message,true);return;}}if(!item)return;let content=followingBadge(item)+`<h3 class="detail-title">${escapeHTML(item.title)}</h3>`+facts([['下次提醒',item.next_reminder_at?date(item.next_reminder_at):item.is_following?'尚无后续安排':'已停止'],['事项日期',item.deadline?date(item.deadline):'—']])+`<div class="detail-actions">${itemControl(item)}</div>`;if(item.reminder_sync_pending)content+=section('提醒同步',paragraph('事项状态已保存，已安排的飞书提醒正在同步停止。'));if(item.progress_note)content+=section('最近进展',paragraph(item.progress_note));if(item.source)content+=section('来源',paragraph(item.source));if(item.why_now)content+=section('关注依据',paragraph(item.why_now));const notices=item.notice_history||[];content+=`<details class="technical"><summary>通知安排记录 · ${item.reminder_count||0} 次</summary>${notices.length?listMarkup(notices,r=>`${escapeHTML(date(r.notify_at))} · ${escapeHTML(r.resource_type==='task'?'飞书任务':'飞书日历')} ${badge(r.status)}${feishuLink(r.url)}`):paragraph('暂无通知安排记录')}</details>`;content+=technical(item);openDetail('事项详情',content);}
function reminderDetail(id){const reminder=state.reminders.find(r=>r.id===id);if(reminder)itemDetail(reminder.item_id);}
function notificationDetail(id){const n=(state.notifications||[]).find(n=>n.id===id);if(!n)return;const task=(state.work_tasks||[]).find(t=>t.id===n.task_id);let content=detailHeader(task?.title||'结果通知',n.status)+facts([['记录时间',date(n.created_at)],['发送尝试',String(n.attempts||0)+' 次']])+section('通知内容',paragraph(n.text));if(n.error)content+=section('发送情况',paragraph(n.error));content+=section('所属任务',titleButton('task',n.task_id,task?.title||'查看任务'));content+=technical(n);openDetail('通知详情',content);}
function taskFields(){
  const f=$('#task-form').elements,query=f.action.value==='query',research=f.action.value==='research';
  document.querySelectorAll('.query-field').forEach(n=>n.hidden=!query);
  document.querySelectorAll('.research-field').forEach(n=>n.hidden=!research);
  f.question.closest('label').hidden=!(query||research);f.question.required=query||research;f.question.maxLength=research?12000:3000;f.sources.required=query;
  $('#task-text-field').hidden=query||research;f.text.required=!query&&!research;f.notify.disabled=!query;
  if(!query)f.notify.checked=true;
  for(const name of ['research_rounds','research_budget','research_judge_budget']){f[name].disabled=!research;f[name].required=research;}
  const later=f.when.value==='later';$('#task-time-field').hidden=!later;f.execute_at.required=later;
}
function openTask(){if(!taskRequestKey)taskRequestKey=crypto.randomUUID();taskFields();$('#task-dialog').showModal();}
$('#task-form').addEventListener('change',taskFields);
$('#task-form').addEventListener('submit',async event=>{
  event.preventDefault();const f=event.target.elements,research=f.action.value==='research';
  const stamp=v=>v+(v.length===16?':00':'')+'+08:00';
  let body={title:f.title.value.trim(),action:f.action.value,notify:f.notify.checked,request_key:taskRequestKey||(taskRequestKey=crypto.randomUUID())};
  if(f.when.value==='later')body.execute_at=stamp(f.execute_at.value);
  if(research){
    body={title:body.title,question:f.question.value.trim(),request_key:body.request_key,
      sources:f.research_sources.value.split(/\r?\n/).map(v=>v.trim()).filter(Boolean),
      max_rounds:Number(f.research_rounds.value),budget_usd:Number(f.research_budget.value),judge_budget_usd:Number(f.research_judge_budget.value),
      ...(body.execute_at?{execute_at:body.execute_at}:{})};
    if(f.research_cwd.value.trim())body.cwd=f.research_cwd.value.trim();
    if(f.research_deliver_at.value)body.deliver_at=stamp(f.research_deliver_at.value);
    if(f.research_deadline.value)body.deadline=stamp(f.research_deadline.value);
  }else if(body.action==='query'){body.question=f.question.value.trim();body.sources=f.sources.value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);}else body.text=f.text.value;
  $('#create-task').disabled=true;
  try{await api(research?'/api/research/create':'/api/tasks/create',body);$('#task-dialog').close();event.target.reset();taskRequestKey=null;taskFields();if(taskFilter==='finished')taskFilter='active';workTab='tasks';$('#task-search').value='';updateTaskControls();show('work');await refresh();notice(research?'资料查询已安排，可在这里查看进展和回答问题。':'任务已创建，将按安排执行。');}
  catch(error){notice(error.message,true);}finally{$('#create-task').disabled=false;}
});
function updateTaskControls(){document.querySelectorAll('[data-task-filter]').forEach(n=>{const active=n.dataset.taskFilter===taskFilter;n.classList.toggle('active',active);n.setAttribute('aria-pressed',String(active));});document.querySelectorAll('[data-work-tab]').forEach(n=>{const active=n.dataset.workTab===workTab;n.classList.toggle('selected',active);n.setAttribute('aria-pressed',String(active));});}
updateTaskControls();
$('#settings-form').addEventListener('input',()=>{settingsRevision++;dirty=true;$('#settings-save-state').textContent='有未保存的修改';});
$('#settings-form').addEventListener('change',updateModelPreview);
$('#settings-form').addEventListener('invalid',event=>{const parent=event.target.closest('details');if(parent)parent.open=true;},true);
$('#settings-form').addEventListener('submit',async event=>{
  event.preventDefault();
  if(saving)return;
  const values={};
  for(const field of event.target.elements){
    if(!field.name)continue;
    values[field.name]=field.type==='checkbox'?field.checked:field.type==='number'?Number(field.value):field.value.trim();
  }
  values.fallback_models=[$('#fallback-model-1').value,$('#fallback-model-2').value].filter(Boolean);
  const submittedRevision=settingsRevision,button=$('#save-settings');
  saving=true;button.disabled=true;button.setAttribute('aria-busy','true');button.textContent='保存中…';
  try{
    await api('/api/settings',values);
    dirty=settingsRevision!==submittedRevision;
    $('#settings-save-state').textContent=dirty?'已保存提交内容，另有未保存修改':'设置已同步';
    notice(dirty?'已保存提交内容，继续编辑的修改尚未保存。':'设置已保存，下一次模型调用生效。');
    await refresh();
  }catch(error){notice(error.message,true);}
  finally{saving=false;button.disabled=false;button.setAttribute('aria-busy','false');button.textContent='保存设置';}
});
function randomAccessPassword(){const alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_',bytes=new Uint8Array(22);crypto.getRandomValues(bytes);return Array.from(bytes,byte=>alphabet[byte&63]).join('');}
$('#access-password-random').addEventListener('click',()=>{const input=$('#access-password-input');input.value=randomAccessPassword();input.focus();input.select();$('#access-password-state').textContent='已生成，保存前请先复制或记下。';});
$('#access-password-save').addEventListener('click',async()=>{const input=$('#access-password-input'),stateNode=$('#access-password-state'),value=input.value.trim();if(value.length<12){stateNode.textContent='新口令至少需要 12 个字符。';input.focus();return;}const button=$('#access-password-save');button.disabled=true;try{await api('/api/access/password',{password:value});stateNode.textContent='已更新：其他设备需重新登录，请把新口令存入密码管理器。';notice('访问口令已更新。');}catch(error){stateNode.textContent=error.message;}finally{button.disabled=false;}});
window.addEventListener('beforeunload',event=>{if(dirty){event.preventDefault();event.returnValue='';}});
function toggleRemote(open){$('#remote-panel').hidden=!open;$('#remote-toggle').setAttribute('aria-expanded',String(open));}
function renderTunnel(){const t=state?.tunnel||{status:'disabled',url:null,error:''},active=['starting','running'].includes(t.status);const labels={disabled:'仅本地',starting:'正在开启',running:'公网已开启',stopping:'正在关闭',error:'连接异常'};$('#tunnel-status').textContent=labels[t.status]||'仅本地';$('#remote-label').textContent=t.status==='running'?'公网已开启':t.status==='starting'?'连接中':'仅本地';$('#tunnel-status').className='badge '+(t.status==='running'?'good':t.status==='error'?'bad':'');$('#tunnel-start').hidden=active||t.status==='stopping';$('#tunnel-stop').hidden=!active&&t.status!=='stopping';$('#tunnel-start').disabled=tunnelBusy;$('#tunnel-stop').disabled=tunnelBusy||t.status==='stopping';$('#tunnel-message').textContent={disabled:'需要在其他设备访问时，再开启临时链接。',starting:'正在获取公网链接，准备好后自动显示。',running:'复制链接，在其他设备输入访问口令登录。',stopping:'正在关闭公网连接…',error:t.error||'连接失败，可以重新开启。'}[t.status]||'';const url=t.status==='running'&&/^https:\/\/[a-z0-9-]+\.trycloudflare\.com$/.test(t.url||'')?t.url:'';$('#tunnel-link-row').hidden=!url;$('#tunnel-url').value=url;if(url)$('#tunnel-open').href=url;else $('#tunnel-open').removeAttribute('href');}
async function setTunnel(enabled){tunnelBusy=true;renderTunnel();try{const result=await api('/api/tunnel/'+(enabled?'start':'stop'),{});state=state||{};state.tunnel=result.tunnel;renderTunnel();}catch(error){notice(error.message,true);}finally{tunnelBusy=false;renderTunnel();await refresh();}}
$('#remote-toggle').addEventListener('click',()=>toggleRemote($('#remote-panel').hidden));
$('#tunnel-start').addEventListener('click',()=>setTunnel(true));$('#tunnel-stop').addEventListener('click',()=>setTunnel(false));
async function copyText(value){
  if(navigator.clipboard?.writeText){await navigator.clipboard.writeText(value);return;}
  const previous=document.activeElement,field=document.createElement('textarea');field.value=value;field.readOnly=true;
  field.style.position='fixed';field.style.left='-9999px';document.body.append(field);field.select();
  try{if(!document.execCommand('copy'))throw Error('复制未成功');}finally{field.remove();previous?.focus({preventScroll:true});}
}
$('#tunnel-copy').addEventListener('click',async()=>{const field=$('#tunnel-url');if(!field.value)return;try{await copyText(field.value);notice('公网链接已复制。');}catch{field.focus();field.select();notice('请复制已选中的链接。');}});
$('#menu-toggle').addEventListener('click',()=>{toggleRemote(false);window.WorkbenchNavigation.toggle();});$('#nav-close').addEventListener('click',()=>window.WorkbenchNavigation.collapse());$('#nav-scrim').addEventListener('click',()=>closeNavigation(true));
$('#refresh').addEventListener('click',()=>refresh(true));document.addEventListener('submit',event=>{if(event.target.id==='scan-config-form'){event.preventDefault();saveScanConfig(event.target);}});$('#close-dialog').addEventListener('click',()=>$('#detail-dialog').close());
for(const id of ['task-search','item-search'])$('#'+id).addEventListener('input',()=>{if(state)({ 'task-search':renderWork,'item-search':renderItems})[id]();});
$('#item-filter').addEventListener('change',()=>{if(state)renderItems();});$('#task-scope').addEventListener('change',async event=>{workScope=event.target.value;if(workScope==='all'){scopedExecutions=null;renderWork();}else await openDefinitionRuns(workScope);});$('#run-filter').addEventListener('change',()=>{if(state)renderInspectionRecords();});
document.addEventListener('keydown',event=>{
  if(event.key!=='Tab'||!document.body.classList.contains('nav-open'))return;
  const nodes=[...$('#navigation').querySelectorAll('a[href],button:not(:disabled),summary')]
    .filter(n=>n.getClientRects().length&&!n.closest('details:not([open]) nav'));
  const first=nodes[0],last=nodes[nodes.length-1];
  if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus();}
  else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus();}
});
document.addEventListener('keydown',event=>{if(event.key==='Escape'){if(!$('#remote-panel').hidden){toggleRemote(false);$('#remote-toggle').focus();}closeNavigation(true);}});
for(const dialog of document.querySelectorAll('dialog'))dialog.addEventListener('click',event=>{if(event.target===dialog){const bounds=dialog.getBoundingClientRect();if(event.clientX<bounds.left||event.clientX>bounds.right||event.clientY<bounds.top||event.clientY>bounds.bottom)dialog.close();}});
document.addEventListener('click',async event=>{
  if(!event.target.closest('.remote-wrapper'))toggleRemote(false);
  const close=event.target.closest('[data-close]');if(close){$('#'+close.dataset.close).close();return;}
  const nav=event.target.closest('.nav[data-view],.section-link[data-view],.brand[data-view],[data-go]');if(nav){if(nav.tagName==='A'&&(event.metaKey||event.ctrlKey||event.shiftKey||event.altKey||event.button!==0))return;event.preventDefault();show(nav.dataset.view||nav.dataset.go);return;}
  const scroll=event.target.closest('[data-scroll]');if(scroll){$('#'+scroll.dataset.scroll)?.scrollIntoView({behavior:'smooth',block:'start'});return;}
  if(event.target.closest('[data-new-task]')){openTask();return;}
  const filter=event.target.closest('[data-task-filter]');if(filter){taskFilter=filter.dataset.taskFilter;try{localStorage.setItem('dafeiyu.task-filter',taskFilter);}catch{}updateTaskControls();if(state)renderWork();return;}
  const tab=event.target.closest('[data-work-tab]');if(tab){workTab=tab.dataset.workTab;workScope='all';scopedExecutions=null;$('#task-search').value='';updateTaskControls();if(state)renderWork();return;}
  if(!state)return;
  const cancel=event.target.closest('[data-cancel-task]');if(cancel){cancel.disabled=true;try{await api('/api/tasks/cancel',{task_id:cancel.dataset.cancelTask});await refresh();taskDetail(cancel.dataset.cancelTask);notice('任务已取消，尚未发送的通知已停止。');}catch(error){notice(error.message,true);cancel.disabled=false;}return;}
  for(const [key,fn] of [['definition',definitionDetail],['execution',executionDetail],['run',runDetail],['task',taskDetail],['item',itemDetail],['reminder',reminderDetail],['notification',notificationDetail]]){const trigger=event.target.closest('[data-'+key+']');if(trigger){if(trigger.disabled)return;trigger.disabled=true;trigger.setAttribute('aria-busy','true');try{await fn(trigger.dataset[key]);}finally{trigger.disabled=false;trigger.removeAttribute('aria-busy');}return;}}
});
function plainResult(value){return String(value||'').replace(/^\s*\[\[AUTO_PAUSE\]\]\s*$/gm,'').replace(/\*\*|`|^#{1,6}\s*/gm,'').trim();}
function batchProgress(t){const start=t.batch_start_round||0,total=Math.max(1,t.max_rounds-start),done=Math.min(total,Math.max(0,t.rounds-start));return {done,total,percent:Math.round(done/total*100),label:`本批次 ${done} / ${total} 轮`};}
function autoBadge(t){if(t.task_kind==='research'){if(t.research_report_id&&t.status==='paused')return badge('paused','已停止交付');if(t.finish_reason==='expired')return badge('expired','已到跟进截止');if(t.finish_reason==='goal_completed')return badge('completed',t.research_deliver_at&&new Date(t.research_deliver_at)>new Date()?'资料已备好·待交付':'资料已备好');if(t.status==='running'&&t.next_at&&new Date(t.next_at)>new Date()&&!['pending','reviewing'].includes(t.judge_state))return badge('scheduled',t.rounds?'等待下次查询':'待开始');}if(t.status==='waiting_user')return badge('paused',t.rounds>=t.max_rounds?'轮次用完·等你决策':'等你回答');if(t.judge_enabled&&t.status==='running'&&['pending','reviewing'].includes(t.judge_state))return badge('running','评判者检查中');if(t.finish_reason==='goal_completed')return badge('completed','目标已完成');if(t.finish_reason==='round_limit')return badge('completed','轮次已用完');if(t.finish_reason==='judge_error')return badge('paused','评判待重试');return badge(t.status,t.status==='completed'?'本批次已结束':t.status==='running'?(t.child_pid?'本轮执行中':t.failures?'等待重试':'准备下一轮'):t.child_pid?'正在停止':'待继续');}
function judgeDeliveryText(q){const s=q.feishu_delivery?.status;return ({sent:'飞书问题卡片已发送',pending:'飞书问题卡片待发送',retry:'飞书问题卡片等待重试',sending:'飞书问题卡片正在发送',unknown:'飞书投递结果待核对，可在这里回答',quiet:'飞书通知已静音，可在这里回答',cancelled:'飞书通知已取消',expired:'飞书通知已过期',not_queued:'飞书问题卡片尚未排队'})[s]||(s?'飞书投递异常，可在这里回答':'');}
function progressExcerpt(t){const text=plainResult(t.last_result);return text?text.replace(/^本轮进展\s*/,'').replace(/\s+/g,' ').slice(0,240):'还没有执行记录。开始后，每轮的实际产物与下一步会保存在这里。';}
function nextStep(t){if(t.task_kind==='research'&&t.research_report_id&&t.status==='paused')return '资料保留，后续交付已停止。';if(t.task_kind==='research'&&t.finish_reason==='goal_completed')return t.research_deliver_at?'已安排 '+dateShort(t.research_deliver_at)+' 交付，可在详情提前查看资料。':'资料已整理，通知状态可在详情查看。';if(t.status==='waiting_user')return '请回复飞书评判者卡片，或打开进展回答待决问题。';if(t.judge_next_prompt)return t.judge_next_prompt.slice(0,160);const text=plainResult(t.last_result),match=text.match(/(?:下一步(?:可执行)?|下一项[^\n]*?任务)[：:\s]*\n?([\s\S]*)/);return match?match[1].replace(/\s+/g,' ').trim().slice(0,160):'下一轮承接原目标和已有进展，确认并执行尚未完成的工作。';}
function renderAuto(){
  const rank=t=>t.status==='waiting_user'?0:t.status==='running'?1:2;
  const rows=[...(state.auto?.tasks||[])].filter(t=>t.task_kind!=='research').sort((a,b)=>rank(a)-rank(b)||String(b.updated_at).localeCompare(String(a.updated_at)));
  paint('#auto-body',rows.length?rows.map(t=>{const progress=batchProgress(t),turns=(state.auto.turns||[]).filter(r=>r.task_id===t.id&&r.round>(t.batch_start_round||0)),failed=turns.filter(r=>r.status==='failed').length,waiting=t.status==='waiting_user',folder=t.cwd.split(/[\\/]/).filter(Boolean).slice(-1)[0]||t.cwd;
    return `<article class="auto-task-card${waiting?' needs-you':''}"><div class="auto-card-head">${autoBadge(t)}<span class="auto-meta" title="${escapeHTML(t.cwd)}">${escapeHTML(modelLabel(t.active_model||t.model))}${t.active_model&&t.active_model!==t.model?'（已降级）':''} · ${escapeHTML(folder)}</span></div><h2>${titleButton('auto-detail',t.id,t.title)}</h2><div class="batch-heading"><span>${progress.label}</span><span>累计 ${t.rounds} 轮</span></div><progress max="${progress.total}" value="${progress.done}" aria-label="本批次已尝试 ${progress.done} 轮，共 ${progress.total} 轮"></progress><div class="next-step${waiting?' is-you':''}"><span>${waiting?'需要你':'下一步'}</span><p>${escapeHTML(nextStep(t))}</p></div>${failed?`<p class="inline-warn">本批次有 ${failed} 轮失败</p>`:''}${t.error?`<p class="inline-error">${escapeHTML(t.error.slice(0,180))}</p>`:''}<details class="auto-progress"><summary>最近一轮进展</summary><p>${escapeHTML(progressExcerpt(t))}</p></details><div class="auto-card-foot">${autoControl(t)}<button class="button secondary compact" data-auto-detail="${escapeHTML(t.id)}">查看进展${icon('arrow')}</button></div></article>`;}).join(''):empty('从一个明确的目标开始','新建 AI 任务，选择本次执行轮数。每轮承接上一轮进展，产物与下一步随时可查。'));
}
function autoControl(t){if(t.task_kind==='research'&&t.research_report_id)return t.research_deliver_at&&new Date(t.research_deliver_at)>new Date()&&t.status!=='paused'?`<button class="button secondary compact" data-auto-action="stop" data-auto-id="${escapeHTML(t.id)}">停止交付</button>`:'';return ['running','waiting_user'].includes(t.status)?`<button class="button secondary compact" data-auto-action="stop" data-auto-id="${escapeHTML(t.id)}">停止</button>`:`<button class="button primary compact" data-auto-batch="${escapeHTML(t.id)}" ${t.child_pid?'disabled':''}>${t.child_pid?'正在停止':'再执行一批'}</button>`;}
let autoDetailRevision=0;
async function autoDetail(id){
  const revision=++autoDetailRevision;
  openDetail('AI 任务进展','<div class="detail-loading" role="status">正在读取任务进展…</div>');
  let data;try{data=await api('/api/auto/'+encodeURIComponent(id));}catch(error){if(revision===autoDetailRevision&&$('#detail-dialog').open&&$('#detail-title').textContent==='AI 任务进展')openDetail('AI 任务进展',paragraph(error.message));return;}
  if(revision!==autoDetailRevision||!$('#detail-dialog').open||$('#detail-title').textContent!=='AI 任务进展')return;
  const t=data.task,turns=data.turns,progress=batchProgress(t);
  let content=autoBadge(t)+`<h3 class="detail-title">${escapeHTML(t.title)}</h3>`+facts([['本批次',progress.label],['累计执行',`${t.rounds} 轮`],['工作目录',t.cwd],['单轮预算',t.budget_usd===0?'不设上限':`${t.budget_usd} USD`]])+`<div class="detail-actions">${autoControl(t)}<button class="button secondary" data-auto-detail="${escapeHTML(id)}">刷新进展</button></div>`;
  if(t.error)content+=section('最近异常',paragraph(t.error)+(t.status==='running'?'<p class="muted">稍后沿用原会话重试，尝试计入本批次轮数。</p>':''));
  if(t.task_kind==='research'){
    content+=section('资料查询安排',facts([['开始时间',date(t.research_start_at)],['交付时间',t.research_deliver_at?date(t.research_deliver_at):'完成后发送'],['跟进截止',date(t.research_deadline)],['下次执行',t.status==='running'&&t.next_at?date(t.next_at):'—']]));
    if(t.research_report_id&&/^[a-f0-9]{32}$/.test(t.research_report_id))content+=`<p><a class="button primary" href="/artifacts/${t.research_report_id}" target="_blank" rel="noopener noreferrer">打开资料报告</a></p>`;
    if((data.research_deliveries||[]).length)content+=section('交付状态',listMarkup(data.research_deliveries,d=>escapeHTML(({web:'网页可查看',feishu:'飞书',desktop:'桌宠'})[d.channel]||d.channel)+' · '+badge(d.status)+(d.status==='pending'?' · '+escapeHTML(date(d.available_at)):'')+(d.error?' · '+escapeHTML(d.error):'')));
  }
  const pending=(data.questions||[]).find(q=>q.id===t.judge_question_id&&q.state==='open');
  if(pending)content+=section('评判者需要你的回答',paragraph(pending.question)+paragraph((pending.options||[]).map((v,i)=>String.fromCharCode(65+i)+'. '+v).join('\n'))+(pending.recommendation?paragraph('建议：'+pending.recommendation):'')+paragraph(judgeDeliveryText(pending))+(t.rounds>=t.max_rounds?paragraph('本批轮次已用完，回答不会自动增加执行轮数。'):'')+`<form data-judge-answer="${escapeHTML(pending.id)}" data-task-id="${escapeHTML(t.id)}"><label>你的选择或补充<textarea name="answer" rows="3" maxlength="4000" required></textarea></label><button class="button primary compact" type="submit">提交回答</button></form>`);
  if((data.reviews||[]).length)content+=section('评判记录与下轮指令',data.reviews.map((r,i)=>`<details class="turn-record" ${i===0?'open':''}><summary><span>${escapeHTML(({continue:'继续推进',ask_user:'向你提问',complete:'确认完成',defer:'延后查询'})[r.decision]||'评判未完成')}</span><span class="sub">${date(r.started_at)}</span></summary>${paragraph(r.summary||r.error||'正在检查')}<p class="sub">${escapeHTML(r.model||t.judge_model||'沿用首选模型')}${r.cost_usd!=null?' · '+escapeHTML(String(r.cost_usd))+' USD':''}</p>${r.resume_at?paragraph('下次查询：'+date(r.resume_at)):''}${r.next_prompt?section('给执行者的指令',paragraph(r.next_prompt)):''}</details>`).join(''));
  content+=section('每轮进展与下一步',turns.length?turns.map((r,i)=>`<details class="turn-record" ${i===0?'open':''}><summary><span>第 ${r.round} 轮</span>${badge(r.status)}<span class="sub">${date(r.started_at)}</span></summary>${r.model?`<p class="turn-model">实际使用：${escapeHTML(r.model)}</p>`:''}${(r.model_attempts||[]).length>1?`<div class="fallback-attempts">${r.model_attempts.map(a=>`<p>${badge(a.status)} ${escapeHTML(a.model)}${a.error?`<span class="sub"> · ${escapeHTML(a.error.slice(0,180))}</span>`:''}</p>`).join('')}</div>`:''}${paragraph(plainResult(r.result||r.error||'本轮正在执行，结束后显示进展与下一步。'))}<button class="button secondary compact" data-record="auto:${escapeHTML(r.id)}">查看执行过程与产物</button></details>`).join(''):empty('等待首轮执行'));
  content+=`<details class="technical"><summary>任务目标与执行要求</summary>${section('原始目标',paragraph(t.prompt))}${section('每轮要求',paragraph(t.continuation))}${facts([['执行引擎','Claude'],['首选模型',t.model],['最近使用',t.active_model||'尚未执行'],['备用顺序',(state.settings.fallback_enabled?state.settings.fallback_models:[]).join(' → ')||'未启用'],['会话 ID',t.session_id],['轮间隔',`${t.interval_seconds} 秒`]])}</details>`;
  content+=technical(t);openDetail(t.task_kind==='research'?'资料查询进展':'AI 任务进展',content);
}
let autoCreatedId=null;
$('#page-new-auto').addEventListener('click',()=>{if(!autoCreatedId)$('#auto-form').elements.budget_usd.value=state?.settings?.budget_usd??3;if(!autoCreatedId)$('#auto-form').elements.judge_model.value=state?.settings?.model||'';$('#auto-dialog').showModal();});
$('#auto-form').addEventListener('submit',async event=>{
  event.preventDefault();const f=event.target.elements;$('#create-auto').disabled=true;
  try{
    if(!autoCreatedId){const body={title:f.title.value.trim(),cwd:f.cwd.value.trim(),prompt:f.prompt.value.trim(),max_rounds:Number(f.max_rounds.value),interval_seconds:Number(f.interval_seconds.value),budget_usd:Number(f.budget_usd.value),judge_enabled:f.judge_enabled.checked,judge_model:f.judge_model.value.trim()||state?.settings?.model,judge_budget_usd:Number(f.judge_budget_usd.value)};if(f.continuation.value.trim())body.continuation=f.continuation.value.trim();if(f.session_id.value.trim())body.session_id=f.session_id.value.trim();autoCreatedId=(await api('/api/auto/create',body)).task.id;}
    await api('/api/auto/start',{task_id:autoCreatedId});autoCreatedId=null;$('#auto-dialog').close();event.target.reset();show('auto');await refresh();notice('本批次已启动，逐轮评判；目标完成或轮次用完后结束。');
  }catch(error){notice(error.message,true);}finally{$('#create-auto').disabled=false;}
});
let batchTaskId=null;
document.addEventListener('click',async event=>{
  const detail=event.target.closest('[data-auto-detail]');if(detail){autoDetail(detail.dataset.autoDetail);return;}
  const batch=event.target.closest('[data-auto-batch]');if(batch){const t=state.auto.tasks.find(t=>t.id===batch.dataset.autoBatch);if(!t)return;batchTaskId=t.id;$('#batch-task-title').textContent=t.title;$('#batch-form').elements.rounds.value=batchProgress(t).total;$('#batch-dialog').showModal();return;}
  const control=event.target.closest('[data-auto-action]');if(control){control.disabled=true;try{await api('/api/auto/stop',{task_id:control.dataset.autoId});await refresh();if($('#detail-dialog').open)autoDetail(control.dataset.autoId);notice('已请求停止，正在结束本轮进程。');}catch(error){notice(error.message,true);}finally{control.disabled=false;}}
});
$('#batch-form').addEventListener('submit',async event=>{event.preventDefault();if($('#start-batch').disabled)return;$('#start-batch').disabled=true;try{await api('/api/auto/start',{task_id:batchTaskId,rounds:Number(event.target.elements.rounds.value)});$('#batch-dialog').close();await refresh();if($('#detail-dialog').open)autoDetail(batchTaskId);notice('新批次已开始，继续沿用原会话。');}catch(error){notice(error.message,true);}finally{$('#start-batch').disabled=false;}});
document.addEventListener('click',async event=>{
  const filter=event.target.closest('[data-item-state]');if(filter){$('#item-filter').value=filter.dataset.itemState;renderItems();return;}
  const history=event.target.closest('[data-definition-runs]');if(history){await openDefinitionRuns(history.dataset.definitionRuns);return;}
  const del=event.target.closest('[data-delete-definition]');if(del){del.disabled=true;if(!await askConfirm(del.dataset.kind==='schedule'?'删除这个定时计划？它生成的未执行任务会一并删除。':'删除这个任务？执行记录会一并删除。','确认删除')){del.disabled=false;return;}try{const schedule=del.dataset.kind==='schedule';await api(schedule?'/api/schedules/delete':'/api/tasks/delete',schedule?{id:del.dataset.deleteDefinition}:{task_id:del.dataset.deleteDefinition});await refresh();$('#detail-dialog').close();notice('已删除。');}catch(error){notice(error.message,true);del.disabled=false;}return;}
  const control=event.target.closest('[data-item-action]');if(!control)return;
  const itemId=control.dataset.itemId,action=control.dataset.itemAction,key=itemId+':'+action;
  if(!itemRequests.has(key))itemRequests.set(key,{item_id:itemId,action,request_key:crypto.randomUUID(),observed_at:new Date().toISOString()});
  document.querySelectorAll('[data-item-action]').forEach(button=>{if(button.dataset.itemId===itemId)button.disabled=true;});
  try{const result=await api('/api/items/progress',itemRequests.get(key));itemRequests.delete(key);await refresh();if($('#detail-dialog').open&&$('#detail-title').textContent==='事项详情')itemDetail(itemId);notice(result.item.is_completed?(result.sync_pending?'已标记完成，正在停止已安排的飞书提醒。':'已标记完成，后续跟进已停止。'):'已恢复跟进，将在后续检查中重新评估。');}catch(error){notice(error.message,true);}finally{document.querySelectorAll('[data-item-action]').forEach(button=>{if(button.dataset.itemId===itemId)button.disabled=false;});}
});
function routeView(url=new URL(location.href)){
  const view=url.pathname==='/files'?'files':url.pathname==='/fish'?'fish':url.searchParams.get('view')||url.searchParams.get('fish')||'overview';
  if(['local-windows','fish','bailong','hakimi'].includes(view))return 'daxiaojie';
  return names[view]?view:view==='execution'?'activity':'overview';
}
let locationRevision=0;
async function openLocation(value,navigate=false){
  const url=value instanceof URL?value:new URL(value,location.origin);if(url.origin!==location.origin)return;
  const revision=++locationRevision,params=url.searchParams;let view=routeView(url);
  if(params.get('view')==='local-windows'&&/^[a-f0-9]{32}$/.test(params.get('window')||'')){
    try{const owner=await api('/api/local-windows/'+params.get('window')+'/owner');if(owner.agent_id==='daxiaojie')view=owner.agent_id;}catch{}
  }
  const execution=params.get('execution')||(params.get('fish')==='execution'&&params.get('id')?'work:'+params.get('id'):null);
  const autoTask=view==='auto'?params.get('task'):null;
  if($('#detail-dialog').open){await new Promise(resolve=>{$('#detail-dialog').addEventListener('close',resolve,{once:true});$('#detail-dialog').close();});}
  if(revision!==locationRevision)return;show(view,false);
  if(navigate&&url.href!==location.href)history.pushState({view},'',url);
  if(execution&&/^(work|auto):[A-Za-z0-9_-]{1,100}$/.test(execution)){
    if(!window.ExecutionRecords)await new Promise(resolve=>document.addEventListener('DOMContentLoaded',resolve,{once:true}));
    if(revision===locationRevision)await window.ExecutionRecords.open(execution);
  }
  if(autoTask&&/^[A-Za-z0-9_-]{1,100}$/.test(autoTask)){
    await refresh();
    if(revision===locationRevision&&state)await autoDetail(autoTask);
  }
}
window.addEventListener('popstate',()=>openLocation(new URL(location.href)));
window.Workbench={show,openLink:url=>openLocation(url,true)};
document.addEventListener('DOMContentLoaded',()=>openLocation(new URL(location.href)));
$('#confirm-ok').addEventListener('click',()=>$('#confirm-dialog').close('ok'));$('#confirm-cancel').addEventListener('click',()=>$('#confirm-dialog').close('cancel'));show(routeView(),false);taskFields();refresh();setInterval(()=>{if(!document.hidden&&['overview','work','auto','items','inspection','runs','settings'].includes(currentView))refresh();},5000);

const judgeAnswerKeys=new Map();
document.addEventListener('submit',async event=>{
 const form=event.target.closest('form[data-judge-answer]');if(!form)return;
 event.preventDefault();const button=form.querySelector('button[type="submit"]');if(button.disabled)return;
 const question_id=form.dataset.judgeAnswer;if(!judgeAnswerKeys.has(question_id))judgeAnswerKeys.set(question_id,crypto.randomUUID());button.disabled=true;
 try{const result=await api('/api/auto/answer',{task_id:form.dataset.taskId,question_id,text:form.elements.answer.value,request_key:judgeAnswerKeys.get(question_id)});notice(result.content?.[0]?.text||'回答已保存');await refresh();await autoDetail(form.dataset.taskId);}catch(error){notice(error.message,true);}finally{button.disabled=false;}
});

// Connection health: claude.exe, model gateway, WSL relay, WSL itself.
async function loadLinkHealth(){const list=$('#link-health-list'),button=$('#link-health-refresh');if(!list)return;button.disabled=true;list.innerHTML='<li class="muted">正在检查…</li>';
 try{const result=await api('/api/links');const marks={ok:'正常',warn:'注意',error:'异常'};
  list.innerHTML=result.checks.map(c=>`<li class="link-health ${c.status}"><span class="link-health-dot" aria-hidden="true"></span><div><b>${escapeHTML(c.name)}</b><span class="link-health-state">${marks[c.status]||c.status}</span><p>${escapeHTML(c.detail)}</p>${c.status!=='ok'&&c.hint?`<small>${escapeHTML(c.hint)}</small>`:''}</div></li>`).join('');}
 catch(error){list.innerHTML=`<li class="link-health error"><span class="link-health-dot" aria-hidden="true"></span><div><b>体检失败</b><p>${escapeHTML(error.message)}</p></div></li>`;}
 finally{button.disabled=false;}}
$('#link-health-refresh')?.addEventListener('click',loadLinkHealth);
document.addEventListener('workbench:view',event=>{if(event.detail.view==='settings')loadLinkHealth();});
if(currentView==='settings')loadLinkHealth();
