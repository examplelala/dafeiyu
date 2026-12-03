'use strict';
/* 白龙 / 大小姐：与飞书同源，沿用工作台登录的网页聊天视图。 */
(()=>{
const sections=[...document.querySelectorAll('.agent-view[data-agent]')];
if(!sections.length)return;
const token=document.querySelector('meta[name=reminder-token]').content;

function markdown(content,complete=false,visuals=true){
  if(window.ChatMarkdown)return ChatMarkdown.render(content,{complete,visuals});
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
  body.append(fragment);window.ChatArtifacts?.enhance(body);return body;
}

async function api(path,body){
  const r=await fetch(path,{method:body===undefined?'GET':'POST',headers:{'X-Reminder-Token':token,'Content-Type':'application/json'},...(body!==undefined?{body:JSON.stringify(body)}:{})});
  let data;try{data=await r.json();}catch{throw Error('服务暂时不可用，请稍后重试。');}
  if(!r.ok)throw Error(typeof data.error==='string'?data.error:'操作失败');return data;
}

const MAX_IMAGES=4,MAX_IMAGE_BYTES=10*1024*1024;
// Large photos are re-encoded in the browser so uploads stay quick; small or animated images pass through.
async function prepareImage(file){
  if(!/^image\/(png|jpeg|gif|webp|bmp)$/.test(file.type))throw Error('仅支持 PNG、JPEG、GIF、WebP 或 BMP 图片');
  let blob=file;
  if(file.type!=='image/gif'&&file.size>1.5*1024*1024&&window.createImageBitmap){
    try{
      const bitmap=await createImageBitmap(file),scale=Math.min(1,2560/Math.max(bitmap.width,bitmap.height));
      const canvas=document.createElement('canvas');canvas.width=Math.round(bitmap.width*scale);canvas.height=Math.round(bitmap.height*scale);
      canvas.getContext('2d').drawImage(bitmap,0,0,canvas.width,canvas.height);bitmap.close?.();
      const smaller=await new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg',0.88));
      if(smaller&&smaller.size<file.size)blob=smaller;
    }catch{}
  }
  if(blob.size>MAX_IMAGE_BYTES)throw Error('单张图片不能超过 10 MB');
  const data=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]||'');reader.onerror=()=>reject(Error('图片读取失败'));reader.readAsDataURL(blob);});
  return {data,url:URL.createObjectURL(blob)};
}

function el(tag,className,text){const node=document.createElement(tag);if(className)node.className=className;if(text!==undefined)node.textContent=text;return node;}

// A workbench process started before custom-avatar support omits ?v= from the
// avatar URL and still returns the Feishu bot photo. Until the next restart,
// load the bundled image once through the read-only file API and reuse its blob.
const HAKIMI_BUNDLED_SOURCE='/api/files/content?path='+encodeURIComponent('F:\\dafeiyu\\workbench\\static\\hakimi-avatar.png');
let hakimiBundledAvatar=null;
function legacyHakimi(info){return info.id==='hakimi'&&!!info.avatar_url&&!info.avatar_url.includes('?v=');}
function bundledHakimi(info){
  if(!hakimiBundledAvatar)hakimiBundledAvatar=fetch(HAKIMI_BUNDLED_SOURCE).then(response=>{
    if(!response.ok)throw Error('bundled avatar unavailable');
    return response.blob();
  }).then(blob=>URL.createObjectURL(blob)).catch(()=>info.avatar_url);
  return hakimiBundledAvatar;
}

function avatar(info,className,size){
  const node=el('span',className,info.name.slice(0,1));node.setAttribute('aria-hidden','true');
  if(info.avatar_url){
    const img=document.createElement('img');img.alt='';img.width=size;img.height=size;img.decoding='async';
    if(legacyHakimi(info))bundledHakimi(info).then(src=>{img.src=src;});
    else img.src=info.avatar_url;
    img.addEventListener('error',()=>img.remove(),{once:true});node.append(img);
  }
  return node;
}

// Each assistant gets its own role line so switching feels like talking to someone else.
const PERSONA={
  bailong:{role:'Codex · 工程助手',empty:'白龙在这里。交给它一段代码、一个脚本或一次排查吧。'},
  hakimi:{role:'Antigravity · 哈基米',empty:'哈基米在这里。说说要推进什么。'},
  daxiaojie:{role:'Claude Code · 主力助手',empty:'大小姐在这里。说说今天要推进什么。'},
  inbox:{role:'飞书文字 · 不接入 AI',empty:'在这里或飞书私聊中发送文字，两端都能查看和复制。'}
};

function buildView(root,info){
  const persona=PERSONA[info.id]||{role:'飞书同源'};
  root.innerHTML=
    '<div class="agent-layout chat-layout">'+
      '<section class="agent-conversation chat-conversation">'+
        '<div class="conversation-head">'+
          '<div class="agent-identity">'+
            '<div class="agent-avatar" aria-hidden="true">'+info.name.slice(0,1)+'</div>'+
            '<div class="agent-identity-text"><p class="eyebrow"></p><div class="agent-title-row"><h2></h2><span class="agent-session-chip" data-focus-slot hidden></span></div><p class="agent-connection">正在读取飞书会话…</p></div>'+
          '</div>'+
          '<div class="agent-heading-actions">'+
            '<span class="agent-presence"><i aria-hidden="true"></i><span>连接中</span></span>'+
            '<div class="agent-toolbar" role="toolbar" aria-label="'+info.name+'的会话操作" data-focus-slot>'+
              '<button type="button" class="agent-tool agent-stop" data-stop data-tooltip="停止任务" aria-label="停止任务" hidden><i aria-hidden="true"></i><span class="tool-label">停止任务</span></button>'+
              '<button type="button" class="agent-tool focus-only" data-sessions-open data-tooltip="会话" aria-label="会话" aria-expanded="false" aria-controls="agent-sessions-'+info.id+'"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16"/></svg><span class="tool-label">会话</span></button>'+
              '<button type="button" class="agent-tool focus-only" data-new-session-quick data-tooltip="新会话" aria-label="新会话"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg><span class="tool-label">新会话</span></button>'+
              '<button type="button" class="agent-tool agent-open" data-open data-tooltip="在飞书中打开" aria-label="在飞书中打开"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 3h7v7m0-7L10 14M10 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-5"/></svg><span class="tool-label">在飞书中打开</span></button>'+
            '</div>'+
          '</div>'+
        '</div>'+
        '<div class="agent-messages-wrap chat-history">'+
          '<div class="agent-messages chat-messages" role="log" aria-label="聊天记录" aria-live="polite" aria-relevant="additions text"></div>'+
          '<button type="button" class="latest-message" data-latest hidden>回到最新 ↓</button>'+
        '</div>'+
        '<div class="agent-error" role="alert" hidden></div>'+
        '<form class="agent-composer chat-composer">'+
          '<label class="sr-only" for="agent-input-'+info.id+'">和'+info.name+'说句话</label>'+
          '<div class="agent-attachments" data-attachments hidden></div>'+
          '<textarea id="agent-input-'+info.id+'" rows="1" maxlength="1800" placeholder="聊点什么，或交给'+info.name+'一件事…"></textarea>'+
          '<div class="composer-foot"><button type="button" class="agent-attach" data-attach data-tooltip="添加图片（最多 '+MAX_IMAGES+' 张，也可直接粘贴或拖入）" aria-label="添加图片"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="9" cy="10" r="1.6"/><path d="m4 18 5-5 3.5 3.5L16 13l4 4"/></svg></button><input type="file" accept="image/png,image/jpeg,image/gif,image/webp,image/bmp" multiple hidden data-file><small data-send-hint>Enter 发送 · Shift + Enter 换行</small><button type="submit" data-send disabled>发送 ↗</button></div>'+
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
  $('.agent-composer textarea').title='Enter 发送 · Shift + Enter 换行 · / 开头是命令（如 /new、/list）';
  $('h2').textContent=info.name;$('.eyebrow').textContent=persona.role;
  if(info.text_only)$('.agent-avatar').remove();
  else $('.agent-avatar').replaceWith(avatar(info,'agent-avatar',48));
  if(info.text_only){
    root.classList.add('text-inbox-view');
    for(const selector of ['.agent-aside','[data-sessions-toggle]','[data-sessions-open]','[data-new-session-quick]','[data-attach]'])$(selector).hidden=true;
    const input=$('.agent-composer textarea');
    input.maxLength=100000;input.placeholder='输入或粘贴文字，发送到飞书文本箱…';
    input.title='Enter 发送 · Shift + Enter 换行';
    $('label[for="agent-input-'+info.id+'"]').textContent='文本箱文字';
    $('.agent-note').textContent='文字与飞书私聊同步，保留原文，不调用 AI。';
  }
  return {root,$,info,
    title:$('h2'),connection:$('.agent-connection'),presence:$('.agent-presence'),
    messages:$('.agent-messages'),latest:$('[data-latest]'),error:$('.agent-error'),
    form:$('.agent-composer'),input:$('.agent-composer textarea'),send:$('[data-send]'),
    sessions:$('.agent-session-list'),open:$('[data-open]'),newSession:$('[data-new-session]'),
    sessionsToggle:$('[data-sessions-toggle]'),hint:$('[data-send-hint]'),
    sessionsOpen:$('[data-sessions-open]'),newQuick:$('[data-new-session-quick]'),stop:$('[data-stop]'),
    sessionChip:$('.agent-session-chip'),aside:$('.agent-aside'),empty:persona.empty,
    attachments:$('[data-attachments]'),attach:$('[data-attach]'),file:$('[data-file]')};
}

function renderCard(view,card,complete=false){
  const node=el('div','agent-card');node.dataset.color=card.color||'blue';
  if(card.title){
    const head=el('div','agent-card-head');
    head.append(el('span','agent-card-title',card.title));
    node.append(head);
  }
  if(card.markdown&&card.markdown.trim()){
    const body=el('div','agent-card-body');
    body.append(markdown(card.markdown,complete));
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

function renderFooter(lines,info){
  if(!Array.isArray(lines)||!lines.length)return null;
  const node=el('p','agent-reply-footer');node.dataset.agentFooter=info.id;
  const rendered=lines.slice();
  let quotaIndex=-1;
  if(info.id==='hakimi'&&window.WorkbenchQuota?.text){
    quotaIndex=Math.max(0,rendered.length-1);
    rendered.splice(quotaIndex,0,window.WorkbenchQuota.text);
    node.title=window.WorkbenchQuota.title||'';
  }
  rendered.forEach((line,index)=>{
    if(index)node.append(document.createElement('br'));
    node.append(el('span','agent-reply-footer-line'+(index===quotaIndex?' agent-reply-footer-quota-line':''),line));
  });
  return node;
}

function renderRow(view,row,{body:customBody,complete=false,copy=true}={}){
  const user=row.sender==='user';
  const node=el('article','agent-msg'+(user?' user':'')+(row.parent&&!user?' reply':''));
  const who=user?'你':view.info.name;
  if(!user&&!view.info.text_only)node.append(avatar(view.info,'agent-message-avatar',34));
  const content=el('div','agent-msg-content');content.append(el('small',null,who+(row.time?' · '+row.time:'')+(row.delivery?' · '+row.delivery:'')));
  let footerTarget=null;
  if(customBody){content.append(customBody);footerTarget=content;}
  else if(row.type==='text'){
    if(row.text||!(row.images||row.previews||[]).length){
      const body=user&&!view.info.text_only?el('p','agent-text',row.text||''):markdown(row.text||'',view.info.text_only||complete,!view.info.text_only);
      body.classList.add('agent-text');content.append(body);footerTarget=body;
    }
  }
  else if(row.type==='card'&&row.card){
    const card=renderCard(view,row.card,complete);content.append(card);
    footerTarget=card.querySelector('.agent-card-body>.markdown-body')||card.querySelector('.agent-card-body')||card;
  }
  else {const body=el('div','agent-text',row.text||'该消息请在飞书中查看');content.append(body);footerTarget=body;}
  const sources=(row.previews||[]).concat((row.images||[]).map(key=>'/api/agents/'+view.info.id+'/images/'+encodeURIComponent(row.id)+'/'+encodeURIComponent(key)));
  if(sources.length){
    const gallery=el('div','agent-images');
    for(const src of sources){
      const link=document.createElement('a');link.href=src;link.target='_blank';link.rel='noopener';
      const img=document.createElement('img');img.src=src;img.alt='图片';img.loading='lazy';img.decoding='async';
      img.addEventListener('error',()=>{link.replaceWith(el('span','agent-image-missing',view.imageMissing||'图片暂时无法显示，可在飞书中查看'));},{once:true});
      link.append(img);gallery.append(link);
    }
    content.append(gallery);
  }
  if(row.footer){const footer=renderFooter(row.footer,view.info);if(footer)(footerTarget||content).append(footer);}
  if(copy&&(!user||view.info.text_only)){
    const text=row.type==='card'&&row.card?[row.card.title,row.card.markdown].filter(Boolean).join('\n\n'):row.text;
    const target=row.footer&&footerTarget?footerTarget:(content.querySelector(':scope>.agent-text,:scope>.agent-card')||content);
    window.ChatActions?.attach(target,text);
    if(view.info.text_only)content.querySelector('.chat-copy')?.setAttribute('aria-label','复制文字');
  }
  node.append(content);
  return node;
}

// Local windows share the phone channel's messages, theme and reply actions.
window.AgentChatMessages={render:renderRow};

function init(root,info){
  const view=buildView(root,info);
  if(info.id==='daxiaojie'&&window.WorkbenchAgents?.features?.local_windows){
    for(const button of [view.sessionsOpen,view.sessionsToggle,view.newQuick]){button.hidden=true;button.classList.add('lw-replaced-control');}
  }
  let busy=false,sessionKey='',polling=null,rows=[],source=null,streamCursor=0,snapshotCursor=-1;
  const changes=new Map(),pending=new Map();
  const draftKey='dafeiyu.agent.'+info.id+'.draft';
  try{view.input.value=(sessionStorage.getItem(draftKey)||'').slice(0,info.text_only?100000:1800);}catch{}
  let attachments=[],preparing=0;
  function renderAttachments(){
    view.attachments.replaceChildren();view.attachments.hidden=!attachments.length&&!preparing;
    attachments.forEach((item,index)=>{
      const chip=el('span','agent-attachment');const img=document.createElement('img');img.src=item.url;img.alt='待发送图片 '+(index+1);
      const remove=el('button',null,'×');remove.type='button';remove.setAttribute('aria-label','移除图片 '+(index+1));
      remove.addEventListener('click',()=>{attachments.splice(index,1);renderAttachments();updateComposer();});
      chip.append(img,remove);view.attachments.append(chip);
    });
    if(preparing)view.attachments.append(el('span','agent-attachment-loading','正在处理图片…'));
    view.attach.disabled=view.pendingSetup||busy||attachments.length+preparing>=MAX_IMAGES;
  }
  async function addFiles(files){
    if(info.text_only){showError('文本箱只发送文字');return false;}
    const images=[...files].filter(file=>file.type.startsWith('image/'));if(!images.length)return false;
    const room=MAX_IMAGES-attachments.length-preparing;
    if(images.length>room)showError('一次最多发送 '+MAX_IMAGES+' 张图片，多余的已忽略。');else showError('');
    const accepted=images.slice(0,Math.max(0,room));preparing+=accepted.length;renderAttachments();updateComposer();
    for(const file of accepted){
      try{attachments.push(await prepareImage(file));}catch(e){showError(e.message);}
      finally{preparing--;renderAttachments();updateComposer();}
    }
    return true;
  }
  view.attach.addEventListener('click',()=>view.file.click());
  view.file.addEventListener('change',()=>{addFiles(view.file.files);view.file.value='';});
  view.input.addEventListener('paste',e=>{if(info.text_only)return;const files=[...(e.clipboardData?.files||[])];if(files.some(f=>f.type.startsWith('image/'))){e.preventDefault();addFiles(files);}});
  view.form.addEventListener('dragover',e=>{if([...(e.dataTransfer?.types||[])].includes('Files')){e.preventDefault();view.form.classList.add('dragging');}});
  view.form.addEventListener('dragleave',e=>{if(!view.form.contains(e.relatedTarget))view.form.classList.remove('dragging');});
  view.form.addEventListener('drop',e=>{view.form.classList.remove('dragging');if(e.dataTransfer?.files?.length){e.preventDefault();addFiles(e.dataTransfer.files);}});
  function updateComposer(){
    view.send.disabled=view.pendingSetup||busy||preparing>0||(!view.input.value.trim()&&!attachments.length);
    view.attach.disabled=view.pendingSetup||busy||attachments.length+preparing>=MAX_IMAGES;
    view.send.setAttribute('aria-busy',String(busy));
    view.send.textContent=busy?'发送中…':'发送 ↗';
    view.input.style.height='auto';const minimum=parseFloat(getComputedStyle(view.input).minHeight)||56;
    view.input.style.height=Math.min(180,Math.max(minimum,view.input.value?view.input.scrollHeight:minimum))+'px';
    view.hint.textContent=(matchMedia('(pointer:coarse)').matches?'回车换行 · 点击发送':'Enter 发送 · Shift + Enter 换行')+(info.text_only?'':' · / 开头是命令');
    try{sessionStorage.setItem(draftKey,view.input.value);}catch{}
  }
  updateComposer();
  // Height is measured against the current width; re-measure when the layout (e.g. full-screen chat) changes it.
  let composerWidth=0;
  new ResizeObserver(()=>{const w=view.input.clientWidth;if(!w||w===composerWidth)return;composerWidth=w;updateComposer();}).observe(view.input);

  view.open.addEventListener('click',()=>{if(view.openUrl)window.open(view.openUrl,'_blank','noopener');});
  function setAside(open){
    root.classList.toggle('aside-expanded',open);
    for(const button of [view.sessionsToggle,view.sessionsOpen])button.setAttribute('aria-expanded',String(open));
  }
  view.sessionsToggle.addEventListener('click',()=>setAside(!root.classList.contains('aside-expanded')));
  view.sessionsOpen.addEventListener('click',()=>setAside(!root.classList.contains('aside-expanded')));
  // In full-screen the session list is a drawer: Esc or a click outside closes it before leaving full-screen.
  // The session list is a drawer in full-screen and on narrow screens.
  const narrow=matchMedia('(max-width:900px)');
  const focused=()=>!root.hidden&&(document.documentElement.classList.contains('chat-focus')||narrow.matches);
  document.addEventListener('keydown',event=>{
    if(event.key!=='Escape'||!focused()||!root.classList.contains('aside-expanded'))return;
    event.stopPropagation();setAside(false);view.sessionsOpen.focus({preventScroll:true});
  },true);
  document.addEventListener('pointerdown',event=>{
    if(!focused()||!root.classList.contains('aside-expanded'))return;
    if(view.aside.contains(event.target)||view.sessionsOpen.contains(event.target))return;
    setAside(false);
  });
  view.input.addEventListener('input',updateComposer);
  view.input.addEventListener('keydown',e=>{
    if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229&&matchMedia('(pointer:fine)').matches){e.preventDefault();view.form.requestSubmit();}});
  view.latest.addEventListener('click',()=>{view.messages.scrollTo({top:view.messages.scrollHeight,behavior:'smooth'});});
  view.messages.addEventListener('scroll',()=>{view.latest.hidden=view.messages.scrollHeight-view.messages.scrollTop-view.messages.clientHeight<80;},{passive:true});

  // A task is running while the newest cc-connect progress card ("CC · 进行中") is still being updated.
  const STALE_MS=20*60*1000;let stopping=0;
  function updatedAt(row){
    if(row.updated_ms)return row.updated_ms;
    const m=/^(\d\d)-(\d\d) (\d\d):(\d\d)$/.exec(row.update_time||row.time||'');
    if(!m)return row.created_ms||0;
    const now=new Date();let at=Date.parse(now.getFullYear()+'-'+m[1]+'-'+m[2]+'T'+m[3]+':'+m[4]+':00+08:00');
    if(at>Date.now()+86400000)at=Date.parse((now.getFullYear()-1)+'-'+m[1]+'-'+m[2]+'T'+m[3]+':'+m[4]+':00+08:00');
    return at||0;
  }
  function runningTask(){
    if(info.text_only)return null;
    for(let i=rows.length-1;i>=0;i--){
      const row=rows[i];
      if(row.sender!=='bot'||row.type!=='card'||!row.card)continue;
      const state=/·\s*(\S+)$/.exec(row.card.title||'');
      if(!state||!/(进行中|已完成|完成|已停止|停止|已取消|取消|失败|出错|中断|超时)$/.test(state[1]))continue;
      return state[1]==='进行中'&&Date.now()-updatedAt(row)<STALE_MS?row:null;
    }
    return null;
  }
  function updateRunState(){
    const task=runningTask();
    if(!task)stopping=0;
    const waiting=stopping&&Date.now()-stopping<20000;
    view.stop.hidden=!task;view.stop.disabled=!!waiting;
    view.stop.querySelector('.tool-label').textContent=waiting?'停止中…':'停止任务';
    view.stop.dataset.tooltip=task?info.name+'正在执行任务（'+(task.card.markdown||'').split(String.fromCharCode(10))[0].slice(0,40)+'），点击发送 /stop':'';
    root.classList.toggle('agent-running',!!task);
    if(task)setPresence(true,'运行中');
    else if(view.presence.lastElementChild.textContent==='运行中')setPresence(true,'在线');
  }

  function showError(text){view.error.hidden=!text;if(text)view.error.textContent=text;}
  function setPresence(ok,text){
    if(ok&&root.classList.contains('agent-running'))text='运行中';
    view.presence.classList.toggle('offline',!ok);
    view.presence.lastElementChild.textContent=text||(ok?'在线':'未连接');}

  function renderSessions(data){
    const key=JSON.stringify(data);
    if(key===sessionKey)return;sessionKey=key;
    view.sessions.replaceChildren();
    const current=(data.sessions||[]).find(session=>session.active);
    view.sessionChip.hidden=!current;
    if(current){const name=current.name||'当前会话';view.sessionChip.textContent=name.length>18?name.slice(0,18)+'…':name;view.sessionChip.title='当前会话：'+name;}
    if(!data.available||!data.sessions.length){
      view.sessions.append(el('p',null,'暂未发现 cc-connect 会话记录。'));
      return;}
    for(const session of data.sessions){
      const item=el('div','agent-session'+(session.active?' active':''));
      const row=el('div','agent-session-row');
      const name=el('span','agent-session-name',session.name);name.title=session.name;
      row.append(name);
      if(session.active)row.append(el('span','agent-session-meta','当前'));
      item.append(row);
      item.append(el('div','agent-session-meta',(session.updated||'')+(session.messages?' · '+session.messages+' 条':'')+' · '+session.id));
      const actions=el('div','agent-session-actions');
      if(session.active)actions.append(el('button','current','当前会话'));
      else{
        const switchButton=el('button',null,'设为当前');
        if(!session.agent_session_id){switchButton.disabled=true;switchButton.title='该会话没有可切换的执行会话 ID';}
        else switchButton.addEventListener('click',()=>{if(focused())setAside(false);send('/switch '+session.agent_session_id,true);});
        actions.append(switchButton);
      }
      const remove=el('button','agent-session-delete','删除');
      remove.type='button';remove.setAttribute('aria-label','删除会话：'+session.name);
      remove.addEventListener('click',()=>deleteSession(session,remove));
      actions.append(remove);
      item.append(actions);view.sessions.append(item);
    }
  }

  async function deleteSession(session,button){
    if(busy)return;
    const detail=session.active?'删除当前会话后会新建一个空会话。':'';
    if(!window.confirm('永久删除“'+session.name+'”及其本地聊天记录？此操作无法撤销。'+detail+'飞书群聊中的消息会保留。'))return;
    busy=true;button.disabled=true;button.textContent='删除中…';updateComposer();showError('');
    try{
      const result=await api('/api/agents/'+info.id+'/sessions/delete',{
        session_id:session.id,agent_session_id:session.agent_session_id||''});
      if(result.deleted!==true)throw Error('删除结果暂未确认，请刷新列表核对');
      await refreshState();
    }catch(e){showError(e.message);await refreshState().catch(()=>{});}
    finally{busy=false;updateComposer();if(button.isConnected){button.disabled=false;button.textContent='删除';}}
  }

  function renderMessages(){
    const list=view.messages,nearBottom=list.scrollHeight-list.scrollTop-list.clientHeight<72,top=list.scrollTop;
    const display=rows.concat([...pending.values()].map(p=>({id:p.id,sender:'user',type:'text',text:p.text,delivery:p.delivery,previews:p.previews})));
    const wanted=new Set(display.map(row=>row.id));
    for(const child of [...list.children])if(!wanted.has(child.dataset.messageId))child.remove();
    const existing=new Map([...list.children].map(node=>[node.dataset.messageId,node]));
    let previous=null;
    for(const row of display){
      const key=JSON.stringify(row);let node=existing.get(row.id);
      if(!node||node.dataset.signature!==key){
        const next=renderRow(view,row);next.dataset.messageId=row.id;next.dataset.signature=key;
        if(node&&window.ChatMarkdown)node=ChatMarkdown.update(node,next);
        else{if(node)node.replaceWith(next);node=next;}
      }
      const expected=previous?previous.nextSibling:list.firstChild;
      if(expected!==node)list.insertBefore(node,expected);
      previous=node;
    }
    if(!display.length)list.append(el('p','empty',(view.empty?view.empty+'\n':'')+'这里会显示最近 50 条飞书记录。'));
    list.scrollTop=nearBottom?list.scrollHeight:top;
    view.latest.hidden=list.scrollHeight-list.scrollTop-list.clientHeight<80;
    updateRunState();
  }

  function reconcile(row,seq){
    if(row.sender!=='user')return;
    for(const [key,draft] of pending){
      if(draft.serverId===row.id||(seq>draft.after&&draft.text===row.text)){
        draft.confirmed=true;pending.delete(key);break;
      }
    }
  }

  function applyChange(payload,seq){
    const id=payload.deleted||payload.message?.id;if(!id)return;
    const old=changes.get(id);if(old&&old.seq>seq)return;
    changes.set(id,{seq,payload});
    const index=rows.findIndex(row=>row.id===id);
    if(payload.deleted){if(index>=0)rows.splice(index,1);}
    else{
      reconcile(payload.message,seq);
      if(index>=0)rows[index]=payload.message;else rows.push(payload.message);
      if(rows.length>50)rows=rows.slice(-50);
    }
    renderMessages();
  }

  function syncStream(){
    if(info.text_only)return;
    const visible=!root.hidden&&!document.hidden;
    if(!visible){if(source)source.close();source=null;return;}
    if(source||!window.EventSource)return;
    source=new EventSource('/api/agents/'+info.id+'/events');
    source.onopen=()=>{setPresence(true,'在线');view.connection.textContent='消息已连接，回复会自动显示。';};
    source.addEventListener('message',event=>{
      try{const seq=Number(event.lastEventId);streamCursor=Math.max(streamCursor,seq);if(seq>snapshotCursor)applyChange(JSON.parse(event.data),seq);}
      catch{view.connection.textContent='消息同步异常，正在重新核对记录…';refreshMessages().catch(()=>{});}
    });
    source.addEventListener('reset',event=>{
      try{
        const data=JSON.parse(event.data);streamCursor=Number(event.lastEventId)||0;changes.clear();
        for(const id of data.deleted||[])applyChange({deleted:id},streamCursor);
        for(const row of data.messages||[])applyChange({message:row},streamCursor);
        refreshMessages().catch(e=>{view.connection.textContent=e.message;});
      }catch{view.connection.textContent='正在重新连接消息…';}
    });
    source.onerror=()=>{setPresence(false,'重连中');view.connection.textContent='消息连接已断开，正在自动重连…';};
  }

  async function refreshState(){
    const data=await api('/api/agents/'+info.id+'/state');
    view.openUrl=data.open_url;view.info.name=data.name||view.info.name;
    view.pendingSetup=data.pending_setup===true;view.open.disabled=view.pendingSetup;view.newSession.disabled=view.pendingSetup;view.newQuick.disabled=view.pendingSetup;
    updateComposer();
    if(view.pendingSetup){view.connection.textContent='飞书入口等待绑定，可先使用独立窗口。';return;}
    if(info.text_only)return;
    renderSessions(data);
    if(!source||source.readyState!==EventSource.OPEN)view.connection.textContent=data.available?'正在连接消息同步…':'尚未发现 cc-connect 会话，仍可直接发送消息。';
  }

  async function refreshMessages(){
    const data=await api('/api/agents/'+info.id+'/messages?limit=50');
    const cursor=Number(data.cursor)||0;
    if(cursor<snapshotCursor)return;
    snapshotCursor=cursor;
    const merged=new Map((data.messages||[]).map(row=>[row.id,row]));
    for(const [id,change] of changes){
      if(change.seq>cursor){if(change.payload.deleted)merged.delete(id);else merged.set(id,change.payload.message);}
      else changes.delete(id);
    }
    rows=[...merged.values()].slice(-50);
    for(const row of rows)reconcile(row,0);
    renderMessages();
    if(info.text_only)view.connection.textContent='文字已同步，每 3 秒自动更新。';
  }

  function quotaReset(value){
    const date=new Date(value);
    if(!value||isNaN(date.getTime())||date.getUTCFullYear()<2000)return '按周刷新';
    return new Intl.DateTimeFormat('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(date);
  }
  function applyQuota(data){
    const groups=data&&data.supported!==false?data.groups||[]:[];
    const group=groups.find(item=>/gemini/i.test(item.name||''))||groups[0]||{};
    const bucket=(group.buckets||[]).find(item=>item.window==='weekly')||(group.buckets||[])[0];
    if(!data||data.supported===false||data.error||!bucket){window.WorkbenchQuota=null;}
    else{
      const pct=Math.max(0,Math.min(100,Math.floor((Number(bucket.remaining)||0)*100)));
      window.WorkbenchQuota={text:'Gemini 周额度剩 '+pct+'%',remaining:pct,reset:bucket.reset_time,title:'重置：'+quotaReset(bucket.reset_time)};
    }
    updateFooters();
  }
  function updateFooters(){
    document.querySelectorAll('[data-agent-footer="hakimi"]').forEach(node=>{
      const existing=node.querySelector('.agent-reply-footer-quota-line');
      if(!window.WorkbenchQuota?.text){
        if(existing){
          const br=existing.previousSibling;
          if(br&&br.nodeName==='BR')br.remove();
          existing.remove();
        }
        node.title='';
        return;
      }
      node.title=window.WorkbenchQuota.title||'';
      if(existing){existing.textContent=window.WorkbenchQuota.text;return;}
      const lines=node.querySelectorAll('.agent-reply-footer-line');
      const path=lines[lines.length-1];
      if(!path)return;
      const quota=el('span','agent-reply-footer-line agent-reply-footer-quota-line',window.WorkbenchQuota.text);
      path.before(document.createElement('br'),quota);
    });
  }
  window.WorkbenchFooter={applyQuota,updateFooters};
  let quotaBusy=false;
  async function refreshQuota(){
    if(quotaBusy)return;
    quotaBusy=true;
    try{applyQuota(await api('/api/agents/'+info.id+'/quota'));}
    catch(e){applyQuota({supported:true,error:e.message});}
    finally{quotaBusy=false;}
  }

  async function refresh(afterSend=false){
    if(info.id==='hakimi')refreshQuota();
    if(busy&&!afterSend)return;
    if(polling){if(!afterSend)return polling;await polling;}
    polling=Promise.all([refreshState(),refreshMessages()])
      .then(()=>{if(!source||source.readyState===EventSource.OPEN)setPresence(true,'在线');})
      .catch(e=>{setPresence(false,'未连接');view.connection.textContent=e.message;})
      .finally(()=>{polling=null;});
    return polling;
  }

  async function send(text,isCommand){
    if(info.text_only&&isCommand)return;
    if(busy)return;
    const images=isCommand?[]:attachments;
    if(!isCommand){
      text=info.text_only?(view.input.value||''):(view.input.value||'').trim();
      if((!text.trim()&&!images.length)||preparing)return;
      if(info.text_only&&new TextEncoder().encode(text).length>120000){showError('文字超过 120 KB，请拆分后发送');return;}
    }
    const draft={id:'pending-'+Date.now()+'-'+Math.random().toString(36).slice(2),text,delivery:images.length?'上传图片中…':'发送中…',after:streamCursor,previews:images.map(item=>item.url)};
    pending.set(draft.id,draft);
    if(!isCommand){view.input.value='';attachments=[];renderAttachments();}
    busy=true;showError('');view.input.disabled=true;updateComposer();renderMessages();
    try{
      const result=await api('/api/agents/'+info.id+'/send',images.length?{text,images:images.map(item=>item.data)}:{text});
      if(images.length)setTimeout(()=>images.forEach(item=>URL.revokeObjectURL(item.url)),60000);
      draft.delivery='已发送';draft.serverId=result.message?.id||result.message_id;
      if(result.message){
        const index=rows.findIndex(row=>row.id===result.message.id);
        if(index<0)rows.push(result.message);
        draft.confirmed=true;pending.delete(draft.id);
        // Keep a successful send visible while the history API catches up.
        changes.set(result.message.id,{seq:streamCursor+1,payload:{message:result.message}});
      }
      refresh(true);
      if(isCommand)setTimeout(()=>refreshState().catch(()=>{}),1200);
    }catch(e){
      if(!draft.confirmed){
        draft.delivery='发送未确认';showError(e.message);
        if(!isCommand){view.input.value=text;if(images.length&&!attachments.length){attachments=images;renderAttachments();}}
      }
    }finally{
      busy=false;view.input.disabled=false;updateComposer();renderMessages();
      if(!root.hidden&&!matchMedia('(pointer:coarse)').matches)view.input.focus({preventScroll:true});
    }
  }

  view.form.addEventListener('submit',e=>{e.preventDefault();send(view.input.value.trim());});
  view.newSession.addEventListener('click',()=>send('/new',true));
  view.newQuick.addEventListener('click',()=>send('/new',true));
  view.stop.addEventListener('click',async()=>{stopping=Date.now();updateRunState();await send('/stop',true);updateRunState();});
  setInterval(updateRunState,30000);

  function visibleRefresh(){syncStream();if(!root.hidden&&!document.hidden){updateComposer();refresh();}}
  document.addEventListener('workbench:view',visibleRefresh);
  document.addEventListener('visibilitychange',visibleRefresh);
  window.addEventListener('pagehide',()=>{if(source)source.close();source=null;});
  window.addEventListener('pageshow',visibleRefresh);
  visibleRefresh();
  // History is for recovery; new replies arrive through the event stream.
  setInterval(()=>{if(!root.hidden&&!document.hidden)refresh();},info.text_only?3000:30000);
  view.sendCommand=send;
}

async function boot(){
  let data;
  try{data=await api('/api/agents');}
  catch{return;} // 尚未登录或服务未就绪：保持导航隐藏
  window.WorkbenchAgents=data;
  document.dispatchEvent(new CustomEvent("workbench:agents",{detail:data}));
  const known=new Map(data.agents.map(a=>[a.id,a]));
  window.WorkbenchNavigation?.setAvailableAgents?.([...known.keys()]);
  if(document.body.dataset.view==='bailong'&&!known.has('bailong'))window.Workbench?.show('daxiaojie');
  document.querySelectorAll('[data-agent-nav]').forEach(button=>{
    const info=known.get(button.dataset.view);button.hidden=!info;
    if(info&&!info.text_only){const icon=button.querySelector('[data-icon]');if(icon)icon.replaceWith(avatar(info,'agent-nav-avatar',20));}
  });
  for(const root of sections){const info=known.get(root.dataset.agent);if(info)init(root,info);}
  window.WorkbenchChatFocus?.refresh();
}
boot();
})();
