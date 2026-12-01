'use strict';
(()=>{
const root=document.querySelector('#fish');if(!root)return;
// Chat layouts move header controls ([data-focus-slot]) into the top bar, outside #fish; ids are unique.
const $=s=>root.querySelector(s)||document.querySelector(s),token=document.querySelector('meta[name=reminder-token]').content;
const welcome=$('#fish-messages').innerHTML;
let busy=false,quiet=false,prefs={name:'小鱼',user_name:'你'},memorySummary={count:0,categories:[],recent:[]},messages=[],pending=null,lastHistory='',revision=0,historyWarning=false,polling=null;
const draftKey='dafeiyu:chat-draft';
try{$('#fish-message').value=(sessionStorage.getItem(draftKey)||'').slice(0,2000);}catch{}
function updateComposer(){
  const input=$('#fish-message'),button=$('#fish-send'),counter=$('#fish-character-count');
  input.style.height='auto';const minimum=parseFloat(getComputedStyle(input).minHeight)||56;
  input.style.height=Math.min(180,Math.max(minimum,input.value?input.scrollHeight:minimum))+'px';
  button.disabled=busy||!input.value.trim();button.textContent=busy?'思考中…':'发送 ↗';button.setAttribute('aria-busy',String(busy));
  counter.hidden=input.value.length<1600;counter.textContent=input.value.length+' / 2000';
  try{if(input.value)sessionStorage.setItem(draftKey,input.value);else sessionStorage.removeItem(draftKey);}catch{}
}
function updateLatest(){const list=$('#fish-messages');$('#fish-latest').hidden=list.scrollHeight-list.scrollTop-list.clientHeight<80;}
$('#fish-message').addEventListener('input',updateComposer);
$('#fish-messages').addEventListener('scroll',updateLatest,{passive:true});
$('#fish-latest').addEventListener('click',()=>{const list=$('#fish-messages');list.scrollTo({top:list.scrollHeight,behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'instant':'smooth'});});
$('#fish-aside-toggle').addEventListener('click',()=>{const button=$('#fish-aside-toggle'),open=button.getAttribute('aria-expanded')!=='true';button.setAttribute('aria-expanded',String(open));root.classList.toggle('aside-expanded',open);});
const touchInput=matchMedia('(pointer:coarse)'),compactInput=matchMedia('(max-width:760px)');
const touchComposer=()=>touchInput.matches||(navigator.maxTouchPoints>0&&compactInput.matches);
function updateHint(){$('#fish-send-hint').textContent=touchComposer()?'回车换行 · 点击发送':'Enter 发送 · Shift + Enter 换行';}
updateHint();touchInput.addEventListener('change',updateHint);compactInput.addEventListener('change',updateHint);updateComposer();
let composerWidth=0;new ResizeObserver(()=>{const w=$('#fish-message').clientWidth;if(!w||w===composerWidth)return;composerWidth=w;updateComposer();}).observe($('#fish-message'));
function renderMemorySummary(){
  const list=$('#fish-memory-list'),empty=$('#fish-memory-empty'),count=$('#fish-memory-count');
  if(!list)return;list.replaceChildren();
  const rows=memorySummary.recent||[];
  count.textContent=memorySummary.count?`共 ${memorySummary.count} 条${memorySummary.count>rows.length?` · 显示最近 ${rows.length} 条`:''}`:'';
  empty.hidden=!!rows.length;
  for(const row of rows){
    const li=document.createElement('li'),tag=document.createElement('span'),title=document.createElement('span'),source=document.createElement('small');
    tag.className='memory-tag';tag.textContent=row.category_label||'其他';
    title.className='memory-title';title.textContent=row.title||'';
    source.className='memory-source';source.textContent=[row.source,row.updated_at].filter(Boolean).join(' · ');
    li.append(tag,title,source);list.append(li);
  }
}
async function api(path,body){
  const r=await fetch('/api/fish/'+path,{method:body===undefined?'GET':'POST',headers:{'X-Reminder-Token':token,'Content-Type':'application/json'},...(body!==undefined?{body:JSON.stringify(body)}:{})});
  let data;try{data=await r.json();}catch{throw Error('服务暂时不可用，请稍后重试。');}if(!r.ok||data.ok===false)throw Error(typeof data.error==='string'?data.error:data.message||'小鱼暂时没能完成这一步');return data;
}
function error(text,original=''){
  const box=$('#fish-error');box.replaceChildren();box.hidden=!text;if(!text)return;
  const copy=document.createElement('span');copy.textContent=text;box.append(copy);
  if(original){
    const details=document.createElement('details'),summary=document.createElement('summary'),saved=document.createElement('p'),restore=document.createElement('button');
    summary.textContent='查看刚才发送的内容';saved.textContent=original;restore.type='button';restore.textContent='放回输入框';
    restore.addEventListener('click',()=>{
      const input=$('#fish-message'),next=input.value?input.value+'\n\n'+original:original;
      if(input.value===original){input.focus();return;}
      if(next.length>input.maxLength){restore.textContent='输入框空间不足，请从上方复制';return;}
      input.value=next;updateComposer();input.focus();
    });
    details.append(summary,saved,restore);box.append(details);
  }
}
function markdown(content){
  const body=document.createElement('div');body.className='message-body markdown-body';
  if(!window.marked||!window.DOMPurify){body.textContent=content;return body;}
  const fragment=DOMPurify.sanitize(marked.parse(content,{gfm:true,breaks:true}),{
    RETURN_DOM_FRAGMENT:true,ALLOWED_TAGS:['p','br','strong','em','del','s','code','pre','blockquote','ul','ol','li','h1','h2','h3','h4','h5','h6','hr','a','table','thead','tbody','tr','th','td','input'],
    ALLOWED_ATTR:['href','title','start','align','type','checked','disabled'],ALLOW_DATA_ATTR:false,ALLOW_ARIA_ATTR:false
  });
  // Generated replies cannot load remote media or activate arbitrary controls.
  fragment.querySelectorAll('input').forEach(input=>{if(input.type!=='checkbox')input.remove();else input.disabled=true;});
  fragment.querySelectorAll('a').forEach(link=>{
    try{const url=new URL(link.getAttribute('href'),location.href);if(!['http:','https:','mailto:'].includes(url.protocol))throw Error();link.target='_blank';link.rel='noopener noreferrer';}
    catch{link.removeAttribute('href');}
  });
  fragment.querySelectorAll('table').forEach(table=>{const wrap=document.createElement('div');wrap.className='markdown-table';wrap.tabIndex=0;wrap.setAttribute('role','region');wrap.setAttribute('aria-label','回复中的表格');table.replaceWith(wrap);wrap.append(table);});
  body.append(fragment);window.ChatArtifacts?.enhance(body);return body;
}
function message(row,extra=''){
  const node=document.createElement('article'),user=row.role==='user';node.className='message '+(user?'user':'assistant')+(extra?' '+extra:'');
  if(!user){const avatar=document.createElement('img');avatar.className='message-avatar';avatar.src='/brand.png';avatar.alt=prefs.name+'头像';avatar.width=34;avatar.height=34;node.append(avatar);}
  const content=document.createElement('div');content.className='message-content';
  const label=document.createElement('small');label.textContent=user?prefs.user_name:prefs.name;
  let body;if(user||extra==='pending'){body=document.createElement('div');body.className='message-body';body.textContent=row.content;}else body=markdown(row.content);
  content.append(label,body);
  if(!user&&extra!=='pending')window.ChatActions?.attach(body,row.content);
  node.append(content);return node;
}
function renderHistory(forceScroll=false){
  const key=JSON.stringify([messages,pending,prefs.name,prefs.user_name]);if(key===lastHistory)return;lastHistory=key;
  const list=$('#fish-messages'),nearBottom=list.scrollHeight-list.scrollTop-list.clientHeight<72,top=list.scrollTop;
  list.replaceChildren();for(const row of messages)list.append(message(row));
  if(pending){list.append(message({role:'user',content:pending.text},pending.failed?'failed':''));
    if(!pending.failed)list.append(message({role:'assistant',content:'正在想怎么回答你…'},'pending'));
  }
  if(!messages.length&&!pending)list.innerHTML=welcome;
  list.setAttribute('aria-busy',String(busy));list.scrollTop=forceScroll||nearBottom?list.scrollHeight:top;updateLatest();
}
async function history(){
  if(busy)return;const stamp=revision;
  try{const data=await api('history');if(busy||stamp!==revision)return;const rows=data.messages||[];if(pending?.failed&&rows.slice(pending.baseLength).some(row=>row.role==='user'&&row.content===pending.text))pending=null;messages=rows;if(historyWarning){error('');historyWarning=false;}renderHistory();}
  catch(e){if(!busy)$('#fish-connection').textContent=e.message;}
}
async function refresh(){
  try{
    const data=await api('state');prefs=data.memory||prefs;memorySummary=data.memory_summary||memorySummary;renderMemorySummary();window.FishName=prefs.name;$('.conversation-title').textContent=prefs.name;
    if(!busy)$('#fish-connection').textContent=data.pet?.ready?'桌面和这里，共用同一份聊天记忆。':'小鱼暂时不在，请点击桌面“小鱼”快捷方式。';
    quiet=!!data.preferences?.muted_until&&Date.parse(data.preferences?.muted_until)>Date.now();$('#fish-quiet').textContent=quiet?'恢复桌面播报':'开启安静模式';
    const presence=$('#fish-presence');presence.replaceChildren();const dot=document.createElement('i');dot.setAttribute('aria-hidden','true');presence.append(dot,document.createTextNode(data.pet?.ready?'在线':'暂未连接'));presence.classList.toggle('offline',!data.pet?.ready);
  }catch(e){if(!busy)$('#fish-connection').textContent=e.message;$('#fish-presence').textContent='未连接';$('#fish-presence').classList.add('offline');}
}
$('#fish-chat-form').addEventListener('submit',async e=>{
  e.preventDefault();if(busy)return;
  const input=$('#fish-message'),text=input.value.trim();if(!text)return;
  busy=true;revision++;const baseLength=messages.length;pending={text};input.value='';historyWarning=false;error('');renderHistory(true);
  updateComposer();$('#fish-connection').textContent='我在认真听，稍等我一下…';input.focus();
  try{
    await api('chat',{text});
    // Native chat persists the turn before returning; keep it visible on read failure.
    messages.push({role:'user',content:text});pending=null;
    try{messages=(await api('history')).messages||messages;}
    catch{historyWarning=true;error('消息已发送，回复记录暂时未能加载，稍后会自动刷新。');}
  }catch(e){
    pending={text,failed:true,baseLength};if(!input.value)input.value=text;
    error('暂时未能确认发送结果：'+e.message+'。请先查看聊天记录，再决定是否重发。',text);
    // Timeouts can persist a turn: reconcile without automatically resending it.
    try{const rows=(await api('history')).messages||[];if(rows.slice(messages.length).some(row=>row.role==='user'&&row.content===text)){messages=rows;pending=null;}}catch{}
  }finally{
    busy=false;revision++;updateComposer();renderHistory();await refresh();
  }
});
$('#fish-message').addEventListener('keydown',e=>{if(e.key==='Enter'&&!touchComposer()&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();$('#fish-chat-form').requestSubmit();}});
$('#fish-memory-open').addEventListener('click',()=>{const form=$('#fish-memory-form').elements;for(const k of ['name','user_name'])if(form[k])form[k].value=prefs[k]||'';form.entry_text.value='';$('#fish-memory-status').textContent='';renderMemorySummary();$('#fish-memory-dialog').showModal();});
$('#fish-memory-close').addEventListener('click',()=>$('#fish-memory-dialog').close());
$('#fish-memory-form').addEventListener('submit',async e=>{e.preventDefault();const form=e.target.elements,entryText=form.entry_text.value.trim();$('#fish-memory-save').disabled=true;try{const payload={name:form.name.value.trim(),user_name:form.user_name.value.trim()};if(entryText)payload.entry_text=entryText;const saved=await api('memory',payload);prefs=saved.memory||prefs;memorySummary=saved.memory_summary||memorySummary;renderMemorySummary();if(entryText)form.entry_text.value='';$('#fish-memory-status').textContent=entryText?(saved.added?'记住啦，之后聊天时我会带上这些。':'这件事已经在记忆里了。'):'称呼已经保存。';await refresh();await history();}catch(e){$('#fish-memory-status').textContent=e.message;}finally{$('#fish-memory-save').disabled=false;}});
$('#fish-quiet').addEventListener('click',async()=>{const button=$('#fish-quiet');if(button.disabled)return;button.disabled=true;try{await api('quiet',{quiet:!quiet});await refresh();}catch(e){error(e.message);}finally{button.disabled=false;}});
for(const action of ['hide','show'])$('#fish-'+action).addEventListener('click',async()=>{try{await api(action,{});await refresh();}catch(e){error(e.message);}});
$('#fish-exit-open').addEventListener('click',()=>$('#fish-exit-dialog').showModal());$('#fish-exit-cancel').addEventListener('click',()=>$('#fish-exit-dialog').close());
$('#fish-exit-confirm').addEventListener('click',async()=>{try{await api('exit',{});$('#fish-exit-dialog').close();$('#fish-connection').textContent='小鱼先休息啦，工作台和定时任务继续运行。';}catch(e){error(e.message);}});
function visibleRefresh(){if(root.hidden||document.hidden||busy||polling)return;updateComposer();polling=Promise.all([refresh(),history()]).then(()=>renderHistory()).finally(()=>{polling=null;});}
document.addEventListener('workbench:view',visibleRefresh);
visibleRefresh();setInterval(visibleRefresh,6000);
})();
