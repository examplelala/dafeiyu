'use strict';
/* 白龙 / 大小姐：与飞书同源，沿用工作台登录的网页聊天视图。 */
(()=>{
const sections=[...document.querySelectorAll('.agent-view[data-agent]')];
if(!sections.length)return;
const token=document.querySelector('meta[name=reminder-token]').content;

function markdown(content){
  const body=document.createElement('div');body.className='markdown-body';
  if(!window.marked||!window.DOMPurify){body.textContent=content;return body;}
  const fragment=DOMPurify.sanitize(marked.parse(content,{gfm:true,breaks:true}),{
    RETURN_DOM_FRAGMENT:true,ALLOWED_TAGS:['p','br','strong','em','del','s','code','pre','blockquote','ul','ol','li','h1','h2','h3','h4','h5','h6','hr','a','table','thead','tbody','tr','th','td'],
    ALLOWED_ATTR:['href','title','start','align'],ALLOW_DATA_ATTR:false,ALLOW_ARIA_ATTR:false
  });
  fragment.querySelectorAll('a').forEach(link=>{
    try{const url=new URL(link.getAttribute('href'),location.href);if(!['http:','https:','mailto:'].includes(url.protocol))throw Error();link.target='_blank';link.rel='noopener noreferrer';}
    catch{link.removeAttribute('href');}
  });
  fragment.querySelectorAll('table').forEach(table=>{
    const wrap=document.createElement('div');wrap.className='markdown-table';wrap.style.overflowX='auto';
    table.replaceWith(wrap);wrap.append(table);
  });
  body.append(fragment);return body;
}

async function api(path,body){
  const r=await fetch(path,{method:body===undefined?'GET':'POST',headers:{'X-Reminder-Token':token,'Content-Type':'application/json'},...(body!==undefined?{body:JSON.stringify(body)}:{})});
  let data;try{data=await r.json();}catch{throw Error('服务暂时不可用，请稍后重试。');}
  if(!r.ok)throw Error(typeof data.error==='string'?data.error:'操作失败');return data;
}

function el(tag,className,text){const node=document.createElement(tag);if(className)node.className=className;if(text!==undefined)node.textContent=text;return node;}

function avatar(info,className,size){
  const node=el('span',className,info.name.slice(0,1));node.setAttribute('aria-hidden','true');
  if(info.avatar_url){
    const img=document.createElement('img');img.src=info.avatar_url;img.alt='';img.width=size;img.height=size;img.decoding='async';
    img.addEventListener('error',()=>img.remove(),{once:true});node.append(img);
  }
  return node;
}

function buildView(root,info){
  root.innerHTML=
    '<div class="agent-layout chat-layout">'+
      '<section class="agent-conversation chat-conversation">'+
        '<div class="conversation-head">'+
          '<div class="agent-identity">'+
            '<div class="agent-avatar" aria-hidden="true">'+info.name.slice(0,1)+'</div>'+
            '<div><p class="eyebrow">飞书同源</p><h2></h2><p class="agent-connection">正在读取飞书会话…</p></div>'+
          '</div>'+
          '<div class="agent-heading-actions">'+
            '<span class="agent-presence"><i aria-hidden="true"></i><span>连接中</span></span>'+
            '<button type="button" data-open>在飞书中打开</button>'+
          '</div>'+
        '</div>'+
        '<div class="agent-messages-wrap chat-history">'+
          '<div class="agent-messages chat-messages" role="log" aria-label="聊天记录" aria-live="polite" aria-relevant="additions text"></div>'+
          '<button type="button" class="latest-message" data-latest hidden>回到最新 ↓</button>'+
        '</div>'+
        '<div class="agent-error" role="alert" hidden></div>'+
        '<form class="agent-composer chat-composer">'+
          '<label class="sr-only" for="agent-input-'+info.id+'">和'+info.name+'说句话</label>'+
          '<textarea id="agent-input-'+info.id+'" rows="2" maxlength="1800" placeholder="聊点什么，或交给'+info.name+'一件事…（/ 开头是命令，如 /new、/list）" required></textarea>'+
          '<div class="composer-foot"><small data-send-hint>Enter 发送 · Shift + Enter 换行</small><button type="submit" data-send disabled>发送 ↗</button></div>'+
        '</form>'+
        '<p class="agent-note chat-note">消息以你的飞书身份发送，与飞书同步。</p>'+
      '</section>'+
      '<button type="button" class="chat-aside-toggle" data-sessions-toggle aria-expanded="false" aria-controls="agent-sessions-'+info.id+'">会话与切换<span aria-hidden="true">⌄</span></button>'+
      '<aside class="agent-aside" id="agent-sessions-'+info.id+'"><section class="panel">'+
        '<div class="panel-heading"><h2>会话</h2><button type="button" data-new-session>新建会话</button></div>'+
        '<div class="agent-session-list"><p class="empty" style="color:var(--muted);font-size:12px;margin:6px 0">正在读取…</p></div>'+
        '<p class="aside-hint">“设为当前”通过 /switch 切换 cc-connect 的活跃会话；“新建会话”发送 /new。</p>'+
      '</section></aside>'+
    '</div>';
  const $=s=>root.querySelector(s);
  $('h2').textContent=info.name;
  $('.agent-avatar').replaceWith(avatar(info,'agent-avatar',48));
  return {root,$,info,
    title:$('h2'),connection:$('.agent-connection'),presence:$('.agent-presence'),
    messages:$('.agent-messages'),latest:$('[data-latest]'),error:$('.agent-error'),
    form:$('.agent-composer'),input:$('.agent-composer textarea'),send:$('[data-send]'),
    sessions:$('.agent-session-list'),open:$('[data-open]'),newSession:$('[data-new-session]'),
    sessionsToggle:$('[data-sessions-toggle]'),hint:$('[data-send-hint]')};
}

function renderCard(view,card){
  const node=el('div','agent-card');node.dataset.color=card.color||'blue';
  if(card.title){
    const head=el('div','agent-card-head');
    head.append(el('span','agent-card-title',card.title));
    node.append(head);
  }
  if(card.markdown&&card.markdown.trim()){
    const body=el('div','agent-card-body');
    body.append(markdown(card.markdown));
    node.append(body);
  }
  const buttons=(card.buttons||[]).filter(b=>!b.disabled);
  if(buttons.length){
    const row=el('div','agent-card-buttons');
    for(const button of buttons){
      const b=el('button',button.kind==='primary'?'primary':button.kind==='danger'?'danger':'',button.label);
      if(button.replyable)b.addEventListener('click',()=>view.sendCommand(button.label,true));
      else{b.disabled=true;b.title='这个按钮需要在飞书里操作';}
      row.append(b);
    }
    node.append(row);
    if(buttons.some(b=>!b.replyable))node.append(el('p','agent-note','部分操作需在飞书中完成'));
  }
  return node;
}

function renderRow(view,row){
  const user=row.sender==='user';
  const node=el('article','agent-msg'+(user?' user':'')+(row.parent&&!user?' reply':''));
  const who=user?'你':view.info.name;
  if(!user)node.append(avatar(view.info,'agent-message-avatar',34));
  const content=el('div','agent-msg-content');content.append(el('small',null,who+(row.time?' · '+row.time:'')));
  if(row.type==='text')content.append(el('p','agent-text',row.text||''));
  else if(row.type==='card'&&row.card)content.append(renderCard(view,row.card));
  else content.append(el('p','agent-text',row.text||'该消息请在飞书中查看'));
  node.append(content);
  return node;
}

function init(root,info){
  const view=buildView(root,info);
  let busy=false,signature='',sessionKey='',polling=null;
  const draftKey='dafeiyu.agent.'+info.id+'.draft';
  try{view.input.value=(sessionStorage.getItem(draftKey)||'').slice(0,1800);}catch{}
  function updateComposer(){
    view.send.disabled=busy||!view.input.value.trim();
    view.send.setAttribute('aria-busy',String(busy));
    view.send.textContent=busy?'发送中…':'发送 ↗';
    view.input.style.height='auto';view.input.style.height=Math.min(180,Math.max(56,view.input.scrollHeight))+'px';
    view.hint.textContent=matchMedia('(pointer:coarse)').matches?'回车换行 · 点击发送':'Enter 发送 · Shift + Enter 换行';
    try{sessionStorage.setItem(draftKey,view.input.value);}catch{}
  }
  updateComposer();

  view.open.addEventListener('click',()=>{if(view.openUrl)window.open(view.openUrl,'_blank','noopener');});
  view.sessionsToggle.addEventListener('click',()=>{
    const open=view.sessionsToggle.getAttribute('aria-expanded')!=='true';
    view.sessionsToggle.setAttribute('aria-expanded',String(open));root.classList.toggle('aside-expanded',open);
  });
  view.input.addEventListener('input',updateComposer);
  view.input.addEventListener('keydown',e=>{
    if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229&&matchMedia('(pointer:fine)').matches){e.preventDefault();view.form.requestSubmit();}});
  view.latest.addEventListener('click',()=>{view.messages.scrollTo({top:view.messages.scrollHeight,behavior:'smooth'});});
  view.messages.addEventListener('scroll',()=>{view.latest.hidden=view.messages.scrollHeight-view.messages.scrollTop-view.messages.clientHeight<80;},{passive:true});

  function showError(text){view.error.hidden=!text;if(text)view.error.textContent=text;}
  function setPresence(ok,text){
    view.presence.classList.toggle('offline',!ok);
    view.presence.lastElementChild.textContent=text||(ok?'在线':'未连接');}

  function renderSessions(data){
    const key=JSON.stringify(data);
    if(key===sessionKey)return;sessionKey=key;
    view.sessions.replaceChildren();
    if(!data.available||!data.sessions.length){
      view.sessions.append(el('p',null,'暂未发现 cc-connect 会话记录。'));
      return;}
    for(const session of data.sessions){
      const item=el('div','agent-session'+(session.active?' active':''));
      const row=el('div','agent-session-row');
      row.append(el('span','agent-session-name',session.name));
      if(session.active)row.append(el('span','agent-session-meta','当前'));
      item.append(row);
      item.append(el('div','agent-session-meta',(session.updated||'')+(session.messages?' · '+session.messages+' 条':'')));
      const actions=el('div','agent-session-actions');
      if(session.active)actions.append(el('button','current','当前会话'));
      else{
        const switchButton=el('button',null,'设为当前');
        if(!session.agent_session_id){switchButton.disabled=true;switchButton.title='该会话没有可切换的执行会话 ID';}
        else switchButton.addEventListener('click',()=>send('/switch '+session.agent_session_id,true));
        actions.append(switchButton);
      }
      item.append(actions);view.sessions.append(item);
    }
  }

  function renderMessages(rows){
    const key=JSON.stringify(rows);
    if(key===signature)return;signature=key;
    const list=view.messages,nearBottom=list.scrollHeight-list.scrollTop-list.clientHeight<72,top=list.scrollTop;
    list.replaceChildren();
    if(!rows.length)list.append(el('p','empty','这里会显示最近 50 条飞书记录。发一条消息开始对话吧。'));
    else for(const row of rows)list.append(renderRow(view,row));
    list.scrollTop=nearBottom?list.scrollHeight:top;
    view.latest.hidden=list.scrollHeight-list.scrollTop-list.clientHeight<80;
  }

  async function refreshState(){
    const data=await api('/api/agents/'+info.id+'/state');
    view.openUrl=data.open_url;view.info.name=data.name||view.info.name;
    renderSessions(data);
    view.connection.textContent=data.available?'会话与消息与飞书实时同步。':'尚未发现 cc-connect 会话，仍可直接发送消息。';
  }

  async function refreshMessages(){
    const data=await api('/api/agents/'+info.id+'/messages?limit=50');
    renderMessages(data.messages||[]);
  }

  async function refresh(afterSend=false){
    if(busy&&!afterSend)return;
    if(polling){if(!afterSend)return polling;await polling;}
    polling=Promise.all([refreshState(),refreshMessages()])
      .then(()=>{setPresence(true,'在线');showError('');})
      .catch(e=>{setPresence(false,'未连接');view.connection.textContent=e.message;})
      .finally(()=>{polling=null;});
    return polling;
  }

  async function send(text,isCommand){
    if(busy)return;
    if(!isCommand){text=(view.input.value||'').trim();if(!text)return;}
    busy=true;showError('');view.input.disabled=true;updateComposer();
    try{
      await api('/api/agents/'+info.id+'/send',{text});
      if(!isCommand){view.input.value='';updateComposer();}
      await refresh(true);
      if(isCommand)setTimeout(refresh,1200);
    }catch(e){
      showError(e.message);
      if(!isCommand)view.input.value=text;
    }finally{
      busy=false;view.input.disabled=false;updateComposer();
      if(!root.hidden&&!matchMedia('(pointer:coarse)').matches)view.input.focus({preventScroll:true});
    }
  }
  view.form.addEventListener('submit',e=>{e.preventDefault();send(view.input.value.trim());});
  view.newSession.addEventListener('click',()=>send('/new',true));

  document.addEventListener('workbench:view',()=>{if(!root.hidden){updateComposer();refresh();}});
  if(!root.hidden)refresh();
  setInterval(()=>{if(!root.hidden&&!document.hidden)refresh();},6000);
  view.sendCommand=send;
}

async function boot(){
  let data;
  try{data=await api('/api/agents');}
  catch{return;} // 尚未登录或服务未就绪：保持导航隐藏
  const known=new Map(data.agents.map(a=>[a.id,a]));
  document.querySelectorAll('[data-agent-nav]').forEach(button=>{
    const info=known.get(button.dataset.view);button.hidden=!info;
    if(info){const icon=button.querySelector('[data-icon]');if(icon)icon.replaceWith(avatar(info,'agent-nav-avatar',20));}
  });
  for(const root of sections){const info=known.get(root.dataset.agent);if(info)init(root,info);}
}
boot();
})();
