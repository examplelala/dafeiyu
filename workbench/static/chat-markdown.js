'use strict';
/* Copy the original response, never the rendered exhibit's controls. */
window.ChatActions=(()=>{
 async function copyText(text){
  try{if(navigator.clipboard?.writeText){await navigator.clipboard.writeText(text);return;}}catch{}
  const previous=document.activeElement,selection=window.getSelection(),ranges=[];
  if(selection)for(let i=0;i<selection.rangeCount;i++)ranges.push(selection.getRangeAt(i).cloneRange());
  const field=document.createElement('textarea');field.value=text;field.readOnly=true;field.setAttribute('aria-label','待复制的回复');
  field.style.cssText='position:fixed;left:-9999px;top:0';document.body.append(field);
  try{field.select();field.setSelectionRange(0,text.length);if(!document.execCommand('copy'))throw Error('复制未成功');}
  finally{field.remove();previous?.focus({preventScroll:true});if(selection){selection.removeAllRanges();for(const range of ranges)selection.addRange(range);}}
 }
 function create(text,{question=false}={}){
  if(typeof text!=='string'||!text.trim())return null;
  const actions=document.createElement('span'),button=document.createElement('button');actions.className='chat-message-actions';
  button.type='button';button.className='chat-copy';button.setAttribute('aria-label',question?'复制问题':'复制回复');
  const icon=document.createElementNS('http://www.w3.org/2000/svg','svg'),label=document.createElement('span');
  icon.setAttribute('viewBox','0 0 24 24');icon.setAttribute('aria-hidden','true');icon.setAttribute('focusable','false');label.className='chat-copy-label';
  const copyIcon='<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/>';
  function show(state,text){button.dataset.state=state;label.textContent=text;icon.innerHTML=state==='success'?'<path d="m5 12 4 4L19 6"/>':copyIcon;}
  show('idle','复制');button.append(icon,label);
  const status=document.createElement('span');status.className='chat-copy-status';status.setAttribute('role','status');
  let timer;
  button.addEventListener('click',async()=>{
   clearTimeout(timer);button.disabled=true;status.textContent='';status.classList.remove('chat-copy-error');
   try{await copyText(text);show('success','已复制');status.textContent='已复制到剪贴板';}
   catch{show('error','重试复制');status.classList.add('chat-copy-error');status.textContent='复制未成功，请重试或手动选择正文复制。';}
   finally{button.disabled=false;timer=setTimeout(()=>{show('idle','复制');status.textContent='';status.classList.remove('chat-copy-error');},2400);}
  });
  actions.append(status,button);return actions;
 }
 function attach(container,text,options){
  if(container.classList.contains('agent-card')&&!container.querySelector(':scope>.agent-card-buttons')){
   container=container.querySelector(':scope>.agent-card-body>.markdown-body')||container;
  }
  const actions=create(text,options);if(!actions)return;
  const tail=container.lastElementChild;
  if(container.classList.contains('markdown-body')&&tail?.tagName==='P'&&!tail.querySelector('img,iframe,button')){
   tail.classList.add('chat-copy-tail');actions.classList.add('chat-message-actions-inline');tail.append(actions);
  }else container.append(actions);
 }
 return {create,copyText,attach};
})();

'use strict';
/* Opt-in for 白龙 / 大小姐; 小鱼 keeps its existing renderer. */
window.ChatMarkdown=(()=>{
 const allowed=['p','br','strong','em','del','s','code','pre','blockquote','ul','ol','li','h1','h2','h3','h4','h5','h6','hr','a','table','thead','tbody','tr','th','td','input'];
 function render(content,{className='markdown-body',complete=true,visuals=true}={}){
  const body=document.createElement('div');body.className=className;
  if(!window.marked||!window.DOMPurify){body.textContent=content;return body;}
  const blocks=[],prefix='dfy-'+crypto.randomUUID()+'-',parser=new marked.Marked({gfm:true,breaks:true});
  parser.use({renderer:{code(token){
   const lang=(token.lang||'').trim().split(/\s+/)[0];
   if(!['mermaid','dafeiyu-chart','dafeiyu-artifact'].includes(lang)||!visuals&&lang!=='dafeiyu-artifact')return false;
   const index=blocks.length;blocks.push({kind:lang,text:token.text,raw:token.raw});return '<pre><code>'+prefix+index+'</code></pre>';
  }}});
  const fragment=DOMPurify.sanitize(parser.parse(String(content||'')),{RETURN_DOM_FRAGMENT:true,ALLOWED_TAGS:allowed,ALLOWED_ATTR:['href','title','start','align','type','checked','disabled'],ALLOW_DATA_ATTR:false,ALLOW_ARIA_ATTR:false});
  fragment.querySelectorAll('input').forEach(input=>{if(input.type!=='checkbox')input.remove();else input.disabled=true;});
  fragment.querySelectorAll('a').forEach(a=>{try{const u=new URL(a.getAttribute('href'),location.href);if(!['http:','https:','mailto:'].includes(u.protocol))throw Error();a.target='_blank';a.rel='noopener noreferrer';}catch{a.removeAttribute('href');}});
  fragment.querySelectorAll('table').forEach(t=>{const w=document.createElement('div');w.className='markdown-table';w.style.overflowX='auto';w.tabIndex=0;t.replaceWith(w);w.append(t);});
  for(const code of fragment.querySelectorAll('pre>code')){
   if(!code.textContent.startsWith(prefix))continue;const index=Number(code.textContent.slice(prefix.length)),block=blocks[index];if(!block)continue;
   if(block.kind==='dafeiyu-artifact'){code.textContent=block.text;code.className='language-dafeiyu-artifact';continue;}
   const opening=block.raw.match(/^ {0,3}(`{3,}|~{3,})/),last=block.raw.trimEnd().split('\n').at(-1).trim();
   const closed=opening&&last.length>=opening[1].length&&[...last].every(c=>c===opening[1][0]);
   if(!closed){
    if(complete){code.textContent=block.text;const note=document.createElement('p');note.className='visual-status';note.textContent='绘图代码未完整结束，暂显示源码。';code.parentElement.before(note);}
    else{const wait=document.createElement('p');wait.className='visual-status';wait.textContent='图表生成中…';code.parentElement.replaceWith(wait);}continue;
   }
   const visual=ChatVisuals.create(block.kind==='mermaid'?'diagram':'chart',block.text);visual.dataset.visualSource=block.kind+'\n'+block.text;code.parentElement.replaceWith(visual);
  }
  body.append(fragment);window.ChatArtifacts?.enhance(body);return body;
 }
 const live='.artifact-card[data-artifact-id],.chat-visual[data-visual-source]';
 const key=n=>n.nodeType===1?(n.dataset.artifactId?'artifact:'+n.dataset.artifactId:n.dataset.visualSource?'visual:'+n.dataset.visualSource:n.dataset.event?'event:'+n.dataset.event:n.dataset.turn?'turn:'+n.dataset.turn:''):'';
 function update(oldRoot,newRoot,{attributes=true}={}){
  // Patch ancestors in place: reparenting an iframe would reload its browsing context.
  if(attributes){for(const a of [...oldRoot.attributes])if(!newRoot.hasAttribute(a.name))oldRoot.removeAttribute(a.name);for(const a of newRoot.attributes)oldRoot.setAttribute(a.name,a.value);}
  const old=[...oldRoot.childNodes],used=new Set();let previous=null;
  for(const fresh of [...newRoot.childNodes]){
   const k=key(fresh);let current=k?old.find(n=>!used.has(n)&&key(n)===k):old.find(n=>!used.has(n)&&!key(n)&&n.nodeType===fresh.nodeType&&(n.nodeType!==1||n.tagName===fresh.tagName&&n.className===fresh.className));
   if(current){
    used.add(current);
    if(k&&(fresh.matches?.(live))){window.ChatVisuals?.dispose(fresh);}
    else if(current.nodeType===1&&(current.querySelector(live)||fresh.querySelector(live))){update(current,fresh);}
    else{current.replaceWith(fresh);current=fresh;}
   }else current=fresh;
   const expected=previous?previous.nextSibling:oldRoot.firstChild;
   if(expected!==current){if(oldRoot.moveBefore&&current.isConnected&&oldRoot.isConnected)oldRoot.moveBefore(current,expected);else oldRoot.insertBefore(current,expected);}
   previous=current;
  }
  for(const n of old)if(!used.has(n)&&n.parentNode===oldRoot){window.ChatVisuals?.dispose(n);n.remove();}
  return oldRoot;
 }
 return {render,update};
})();
