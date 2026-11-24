'use strict';
/* Only registered, authenticated exhibits are embedded. Markdown keeps its
   existing HTML sanitizer; arbitrary iframe/script tags remain disallowed. */
window.ChatArtifacts=(()=>{
 const cache=new Map(),pattern=/^\/artifacts\/([a-f0-9]{32})\/?$/;
 window.addEventListener('message',event=>{
  const data=event.data;if(!data||!['dafeiyu-artifact-height','dafeiyu-artifact-expand','dafeiyu-artifact-close','dafeiyu-visual-height'].includes(data.type))return;
  const frame=[...document.querySelectorAll('.artifact-frame')].find(item=>item.contentWindow===event.source);if(!frame)return;
  const box=frame.closest('.artifact-card');
  if(data.type==='dafeiyu-visual-height'){if(box&&['diagram','chart'].includes(box.dataset.kind)&&Number.isFinite(data.height))frame.style.height=Math.max(180,Math.min(1400,data.height))+'px';return;}
  if(data.type==='dafeiyu-artifact-height'){if(box&&innerWidth<=620&&Number.isFinite(data.height))frame.style.height=Math.max(300,Math.min(1600,data.height))+'px';return;}
  if(data.type==='dafeiyu-artifact-close'){frame.closest('.artifact-dialog')?.close();return;}
  if(!box||box.dataset.kind!=='map'||!['map','photo'].includes(data.view))return;
  const view={view:data.view};for(const key of ['point','route','day'])if(typeof data[key]==='string'&&data[key].length<=100)view[key]=data[key];
  if(Number.isInteger(data.photo)&&data.photo>=0&&data.photo<6)view.photo=String(data.photo);
  const title=data.view==='photo'&&typeof data.title==='string'&&data.title.length<=120?data.title:box.getAttribute('aria-label');
  expand(box.dataset.artifactId,title,view);
 });
 window.addEventListener('resize',()=>{if(innerWidth>620)document.querySelectorAll('.artifact-card .artifact-frame').forEach(frame=>frame.style.removeProperty('height'));});
 function element(tag,cls,text){const node=document.createElement(tag);if(cls)node.className=cls;if(text!==undefined)node.textContent=text;return node;}
 function frame(id,title,view={}){const node=element('iframe','artifact-frame');node.title=title;node.src='/artifacts/'+id+'/content?'+new URLSearchParams({embedded:'1',...view});node.loading='lazy';node.referrerPolicy='no-referrer';node.setAttribute('sandbox','allow-scripts allow-popups allow-popups-to-escape-sandbox'+(view.visual?' allow-downloads':''));return node;}
 function metadata(id){
  if(!cache.has(id))cache.set(id,fetch('/api/chat-artifacts/'+id).then(async response=>{if(!response.ok)throw Error('展示暂时无法读取，请确认内容仍保存在工作台。');return response.json();}).catch(error=>{cache.delete(id);throw error;}));
  return cache.get(id);
 }
 function expand(id,title,view){
  const dialog=element('dialog','artifact-dialog'),header=element('div','artifact-dialog-head');
  header.append(element('strong','',title));const close=element('button','','关闭 ✕');close.type='button';close.addEventListener('click',()=>dialog.close());
  header.append(close);dialog.append(header,frame(id,title,{...view,...(view.visual?{expanded:'1'}:{})}));dialog.addEventListener('close',()=>dialog.remove());dialog.addEventListener('click',event=>{if(event.target===dialog)dialog.close();});
  document.body.append(dialog);dialog.showModal();
 }
 function card(id,label){
  const box=element('section','artifact-card');box.dataset.artifactId=id;box.setAttribute('aria-label',label||'交互展示');
  const header=element('div','artifact-card-head'),heading=element('div','artifact-card-heading');
  heading.append(element('span','artifact-kicker','交互展示'));const title=element('strong','',label||'正在读取展示…');heading.append(title);header.append(heading);
  const controls=element('div','artifact-card-actions'),open=element('a','','新窗口 ↗'),large=element('button','','展开查看');
  open.href='/artifacts/'+id;open.target='_blank';open.rel='noopener noreferrer';large.type='button';large.disabled=true;large.addEventListener('click',()=>expand(id,title.textContent,['diagram','chart'].includes(box.dataset.kind)?{visual:'1'}:{}));
  controls.append(large,open);header.append(controls);const status=element('p','artifact-status','正在读取交互内容…');status.setAttribute('role','status');box.append(header,status);
  async function load(){
   status.replaceChildren(document.createTextNode('正在读取交互内容…'));
   try{const item=await metadata(id);if(!box.isConnected)return;title.textContent=item.title;box.dataset.kind=item.kind;box.setAttribute('aria-label',item.title);large.disabled=false;status.remove();box.append(frame(id,item.title,{...(['diagram','chart'].includes(item.kind)?{visual:'1'}:{})}));}
   catch(error){status.textContent=error.message;const retry=element('button','','重试');retry.type='button';retry.addEventListener('click',load);status.append(retry);}
  }
  load();return box;
 }
 function enhance(root){
  if(!root)return;const embedded=new Set([...root.querySelectorAll('[data-artifact-id]')].map(n=>n.dataset.artifactId));
  for(const link of [...root.querySelectorAll('a[href]')]){
   let match;try{match=new URL(link.getAttribute('href'),location.href).pathname.match(pattern);}catch{continue;}
   if(!match||link.closest('.artifact-card'))continue;
   const id=match[1];if(embedded.has(id))continue;embedded.add(id);
   const exhibit=card(id,link.textContent),parent=link.parentElement;
   if(parent?.tagName==='P'&&parent.textContent.trim()===link.textContent.trim()&&parent.children.length===1)parent.replaceWith(exhibit);else link.replaceWith(exhibit);
  }
  // A fenced reference also survives transports that strip relative URLs.
  for(const code of [...root.querySelectorAll('pre>code.language-dafeiyu-artifact')]){
   const id=code.textContent.trim();if(!/^[a-f0-9]{32}$/.test(id))continue;
   if(embedded.has(id)){code.parentElement.remove();continue;}embedded.add(id);code.parentElement.replaceWith(card(id,''));
  }
 }
 return {enhance};
})();
