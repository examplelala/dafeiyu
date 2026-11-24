'use strict';
// File content goes straight to the browser download manager, never into a Blob.
(() => {
  const root=document.querySelector('#files');if(!root)return;
  const find=selector=>root.querySelector(selector), results=find('#files-results'), status=find('#files-status');
  const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  let initialized=false, current='', listing=null, locations=null, revision=0, job=null, timer=null;
  const visible=()=>!root.hidden;
  const url=(route,values={})=>'/api/files/'+route+'?'+new URLSearchParams(values);
  async function request(path,body){
    const response=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Reminder-Token':document.querySelector('meta[name=reminder-token]').content},body:JSON.stringify(body)});
    let result;try{result=await response.json();}catch{throw Error('暂时无法连接文件服务');}
    if(!response.ok)throw Error(result.error||'文件操作失败');return result;
  }
  function message(text,error=false){status.textContent=text;status.classList.toggle('files-error',error);}
  function busy(on){results.setAttribute('aria-busy',String(on));}
  function size(value){if(value===null)return '文件夹';if(value<1024)return value+' B';const units=['KiB','MiB','GiB','TiB'];let n=value/1024,i=0;while(n>=1024&&i<units.length-1){n/=1024;i++;}return n.toFixed(n<10?1:0)+' '+units[i];}
  function date(value){return new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Taipei',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(value*1000));}
  const locationKinds={
    '求职':{kind:'career',description:'简历 · 面试资料',path:'M8 6V4h8v2M3 7h18v13H3ZM3 11l9 4 9-4M10 13h4v4h-4Z'},
    '中期答辩':{kind:'presentation',description:'汇报 · 考评材料',path:'M3 4h18v12H3ZM12 16v5m-5 0 5-5 5 5M7 12V9m5 3V7m5 5v-2'},
    '论文':{kind:'paper',description:'正文 · 实验结果',path:'M5 3h9l5 5v13H5ZM14 3v6h5M8 13h8M8 17h6'},
    '产出':{kind:'output',description:'生成的文件',path:'M4 14l2-9h12l2 9v6H4Zm0 0h5l1 3h4l1-3h5M9 9h6'}
  };
  const locationIcon=path=>`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>`;
  function locationButtons(items,volume=false){return items.map(item=>{
    const style=volume?{kind:'volume',path:'M3 5h18v14H3ZM3 14h18M16 17h.01M19 17h.01'}:locationKinds[item.name]||{kind:'folder',description:'常用文件夹',path:'M3 7h7l2-3h9v16H3ZM3 7V4h7l2 3'};
    return `<button type="button" class="files-location${volume?' files-volume':''}" data-location-kind="${style.kind}" data-open-path="${escape(item.path)}" title="${escape(item.path)}"><span class="files-location-icon">${locationIcon(style.path)}</span><span class="files-location-copy"><strong>${escape(item.name)}</strong>${style.description?`<small>${style.description}</small>`:''}</span></button>`;
  }).join('');}
  function selectLocation(){
    const normalize=value=>value.replace(/\\/g,'/').replace(/\/$/,'').toLocaleLowerCase();
    const path=normalize(current);
    for(const group of ['#files-shortcuts','#files-volumes']){
      const buttons=[...find(group).querySelectorAll('.files-location')];
      const selected=buttons.filter(button=>{const candidate=normalize(button.dataset.openPath);return path===candidate||path.startsWith(candidate+'/');}).sort((a,b)=>b.dataset.openPath.length-a.dataset.openPath.length)[0];
      for(const button of buttons){const active=Boolean(current)&&button===selected;button.classList.toggle('selected',active);if(active)button.setAttribute('aria-current','location');else button.removeAttribute('aria-current');}
    }
  }
  const fileKinds={
    pdf:{label:'PDF',mark:'PDF',path:'M6 3h9l5 5v13H6ZM15 3v6h5'},
    word:{label:'Word',mark:'W',path:'M6 3h9l5 5v13H6ZM15 3v6h5'},
    slides:{label:'PPT',mark:'P',path:'M3 4h18v13H3ZM12 17v4m-5 0 5-4 5 4'},
    sheet:{label:'表格',mark:'X',path:'M5 3h14v18H5ZM5 9h14M5 15h14M12 3v18'},
    image:{label:'图片',path:'M3 4h18v16H3Zm0 12 5-5 5 5 3-3 5 5M15 8h.01'},
    video:{label:'视频',path:'M3 5h18v14H3Zm7 3v8l6-4Z'},
    audio:{label:'音频',path:'M9 17V5l11-2v12M9 9l11-2M9 17a3 3 0 1 1-3-3h3m11 1a3 3 0 1 1-3-3h3'},
    archive:{label:'压缩包',path:'M5 3h14v18H5ZM10 3v3h3v3h-3v3h3v3M10 16h3v3h-3Z'},
    code:{label:'代码',path:'m8 7-5 5 5 5m8-10 5 5-5 5m-3-13-2 18'},
    text:{label:'文本',path:'M6 3h9l5 5v13H6ZM15 3v6h5M9 13h8M9 17h6'},
    folder:{label:'文件夹',path:'M3 7h7l2-3h9v16H3ZM3 7V4h7l2 3'},
    file:{label:'文件',path:'M6 3h9l5 5v13H6ZM15 3v6h5'}
  };
  function fileIcon(item){const kind=item.directory?'folder':item.kind||'file',style=fileKinds[kind]||fileKinds.file;return `<span class="files-type" data-file-kind="${kind}" title="${escape(item.type_label||style.label)}" aria-hidden="true">${locationIcon(style.path)}${style.mark?`<span class="files-type-mark">${style.mark}</span>`:''}</span>`;}
  const eye=locationIcon('M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Zm13 0a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z');
  function rows(entries,search=false){
    if(!entries.length){results.innerHTML='<div class="files-empty">'+(search?'暂未找到匹配项':'此目录没有可显示的文件')+'</div>';return;}
    results.innerHTML='<div class="files-columns" aria-hidden="true"><span>名称</span><span>大小</span><span>修改时间</span><span></span></div>'+entries.map(item=>{
      const download=url('download',{path:item.path});
      const name=item.directory?`<button type="button" class="files-name" data-open-path="${escape(item.path)}">${escape(item.name)}</button>`:item.preview?`<button type="button" class="files-name" data-preview-path="${escape(item.path)}" data-preview-name="${escape(item.name)}">${escape(item.name)}</button>`:`<a class="files-name" href="${escape(download)}" download>${escape(item.name)}</a>`;
      return `<div class="files-row"><div class="files-title">${fileIcon(item)}<div>${name}${search?`<small>${escape(item.relative||item.path)}</small>`:''}</div></div><span class="files-size">${size(item.size)}</span><time class="files-date">${date(item.modified)}</time><div class="files-action">${item.directory?`<button type="button" class="button secondary" data-open-path="${escape(item.path)}">打开</button>`:`${item.preview?`<button class="button secondary files-preview-button" type="button" data-preview-path="${escape(item.path)}" data-preview-name="${escape(item.name)}" aria-label="预览 ${escape(item.name)}" title="预览">${eye}</button>`:''}<a class="button secondary" href="${escape(download)}" download>下载</a>`}</div></div>`;
    }).join('');
  }
  const dialog=document.createElement('dialog');dialog.id='files-preview-dialog';dialog.setAttribute('aria-labelledby','files-preview-title');
  dialog.innerHTML='<header class="files-preview-head"><div><h2 id="files-preview-title"></h2><p id="files-preview-note" class="muted" role="status"></p></div><a id="files-preview-download" class="button secondary" download>下载原文件</a><button id="files-preview-close" class="icon-button" type="button" aria-label="关闭预览">×</button></header><div id="files-preview-body" class="files-preview-body"></div>';
  document.body.append(dialog);
  let previewRevision=0,previewTimer=null,previewAbort=null;
  function releasePreview(){++previewRevision;clearTimeout(previewTimer);previewTimer=null;previewAbort?.abort();previewAbort=null;const body=dialog.querySelector('#files-preview-body');for(const element of body.querySelectorAll('video,audio')){element.pause();element.removeAttribute('src');element.load();}body.replaceChildren();}
  dialog.querySelector('#files-preview-close').addEventListener('click',()=>dialog.close());
  dialog.addEventListener('close',releasePreview);
  dialog.addEventListener('click',event=>{if(event.target===dialog){const box=dialog.getBoundingClientRect();if(event.clientX<box.left||event.clientX>box.right||event.clientY<box.top||event.clientY>box.bottom)dialog.close();}});
  async function previewFile(path,name){
    releasePreview();const ticket=previewRevision,body=dialog.querySelector('#files-preview-body'),note=dialog.querySelector('#files-preview-note');
    dialog.querySelector('#files-preview-title').textContent=name||'文件预览';dialog.querySelector('#files-preview-download').href=url('download',{path});note.textContent='正在准备预览…';body.setAttribute('aria-busy','true');if(!dialog.open)dialog.showModal();
    await loadPreview(path,ticket);
  }
  async function loadPreview(path,ticket){
    if(ticket!==previewRevision||!dialog.open)return;
    previewTimer=null;
    const body=dialog.querySelector('#files-preview-body'),note=dialog.querySelector('#files-preview-note');
    try{
      previewAbort=new AbortController();
      const response=await fetch(url('preview',{path}),{signal:previewAbort.signal});
      const data=await response.json();if(!response.ok)throw Error(data.error||'暂时无法准备预览');
      if(ticket!==previewRevision||!dialog.open)return;
      if(data.preview==='slides'&&data.rendition?.status!=='ready'){
        note.textContent=data.rendition?.status==='busy'?'其他幻灯片正在准备预览，请稍候…':data.note;
        // Poll only while this exact preview is open; a later response cannot reopen it.
        previewTimer=setTimeout(()=>loadPreview(path,ticket),1000);return;
      }
      note.textContent=(data.note||data.type_label+'预览')+(data.truncated?' 已截取部分内容，完整内容请下载原文件。':'');
      if(data.preview==='pdf'||data.preview==='slides'){
        const frame=document.createElement('iframe');frame.title=data.preview==='slides'?'PPT 预览':'PDF 预览';frame.src='/file-pdf?'+new URLSearchParams({path:data.path,...(data.preview==='slides'?{slides:'1'}:{})});frame.setAttribute('sandbox','allow-scripts allow-same-origin');body.append(frame);
      }else if(data.preview==='image'){
        const image=document.createElement('img');image.alt=data.name;image.src=url('content',{path:data.path});image.addEventListener('error',()=>{if(ticket===previewRevision)note.textContent='图片无法显示，请下载原文件查看。';});body.append(image);
      }else if(data.preview==='media'){
        const media=document.createElement(data.kind==='video'?'video':'audio');media.controls=true;media.preload='metadata';media.src=url('content',{path:data.path});media.addEventListener('error',()=>{if(ticket===previewRevision)note.textContent='浏览器不支持此媒体编码，请下载原文件播放。';});body.append(media);
      }else{const text=document.createElement('pre');text.className='files-preview-text';text.textContent=data.text||'此文档未提取到可预览的文字。';body.append(text);}
    }catch(error){if(ticket===previewRevision&&dialog.open){note.textContent='';const message=document.createElement('p');message.className='files-preview-empty';message.textContent=error.message;body.append(message);}}
    finally{if(ticket===previewRevision)body.setAttribute('aria-busy',String(previewTimer!==null));}
  }
  async function stop(){
    clearTimeout(timer);timer=null;
    const old=job;job=null;find('#files-cancel').hidden=true;
    if(old)try{await request('/api/files/search/'+old+'/cancel',{});}catch{}
  }
  function crumbs(items){find('#files-breadcrumbs').innerHTML='<button type="button" data-files-home>此电脑</button>'+items.map(item=>`<span aria-hidden="true">/</span><button type="button" data-open-path="${escape(item.path)}">${escape(item.name)}</button>`).join('');}
  async function open(path,offset=0){
    const ticket=++revision;await stop();if(ticket!==revision)return;
    busy(true);message('正在读取目录…');find('#files-pagination').hidden=true;find('#files-return').hidden=true;
    // Remove old download links immediately; failed navigation must not leave a
    // previous folder masquerading as the path just entered.
    results.replaceChildren();
    try{
      const data=await request(url('list',{path,offset}));if(ticket!==revision)return;
      listing=data;current=data.path;find('#files-path').value=current;crumbs(data.breadcrumbs);rows(data.entries);
      find('#files-query').disabled=false;find('#files-search').disabled=false;
      selectLocation();
      const page=Math.floor(data.offset/100)+1,totalPages=Math.max(1,Math.ceil(data.total/100));
      find('#files-pagination').hidden=totalPages<=1;find('#files-prev').disabled=data.offset===0;find('#files-next').disabled=data.next_offset===null;
      find('#files-page').textContent=page+' / '+totalPages;
      message(`${data.limited?'部分列出':'共'} ${data.total} 项${data.skipped?'；已跳过 '+data.skipped+' 项受保护或不可读取的内容':''}${data.limited?'；目录过大或读取超时，请直接进入子目录':''}`);
      try{sessionStorage.setItem('dafeiyu.files.path',current);}catch{}
    }catch(error){if(ticket===revision){message(error.message,true);find('#files-path').value=current;}}
    finally{if(ticket===revision)busy(false);}
  }
  async function home(){
    const ticket=++revision;await stop();if(ticket!==revision)return;
    current='';listing=null;find('#files-path').value='';find('#files-query').disabled=true;find('#files-search').disabled=true;
    find('#files-pagination').hidden=true;find('#files-return').hidden=true;crumbs([]);busy(false);
    selectLocation();
    results.innerHTML='<div class="files-home-grid">'+(locations?.volumes||[]).map(item=>`<button class="files-drive" type="button" data-open-path="${escape(item.path)}"><strong>${escape(item.name)}</strong><span>浏览文件</span></button>`).join('')+'</div>';
    message('选择快捷目录或磁盘，也可以粘贴完整目录路径。');
    try{sessionStorage.removeItem('dafeiyu.files.path');}catch{}
  }
  async function load(){
    if(initialized)return;initialized=true;
    try{
      locations=await request('/api/files/locations');
      find('#files-shortcuts').innerHTML=locationButtons(locations.shortcuts)||'<p class="muted">暂无可用快捷目录</p>';
      find('#files-volumes').innerHTML=locationButtons(locations.volumes,true);
      let saved='';try{saved=sessionStorage.getItem('dafeiyu.files.path')||'';}catch{}
      if(saved)await open(saved);else if(locations.shortcuts.length)await open(locations.shortcuts[0].path);else await home();
    }catch(error){initialized=false;message(error.message,true);}
  }
  async function poll(id,ticket){
    if(ticket!==revision||job!==id||!visible())return;
    try{
      const data=await request('/api/files/search/'+id);if(ticket!==revision||job!==id)return;
      rows(data.entries,true);
      const labels={running:'正在搜索',completed:'搜索完成',cancelled:'搜索已停止',limited:'搜索已达上限',failed:'搜索中断'};
      message(`${labels[data.status]}：扫描 ${data.scanned} 项，找到 ${data.entries.length} 项${data.skipped?'；跳过 '+data.skipped+' 项（含缓存目录及不可读取内容）':''}${data.reason?'；'+data.reason:''}`,data.status==='failed');
      if(data.status==='running')timer=setTimeout(()=>poll(id,ticket),600);
      else{job=null;find('#files-cancel').hidden=true;busy(false);}
    }catch(error){if(ticket===revision){job=null;find('#files-cancel').hidden=true;busy(false);message(error.message,true);}}
  }
  find('#files-path-form').addEventListener('submit',event=>{event.preventDefault();const path=find('#files-path').value.trim();if(path)open(path);});
  find('#files-search-form').addEventListener('submit',async event=>{
    event.preventDefault();if(!current)return;
    const ticket=++revision;await stop();if(ticket!==revision)return;
    busy(true);results.replaceChildren();find('#files-pagination').hidden=true;find('#files-return').hidden=false;message('正在启动搜索…');
    try{
      const data=await request('/api/files/search',{path:current,query:find('#files-query').value});
      if(ticket!==revision){request('/api/files/search/'+data.id+'/cancel',{}).catch(()=>{});return;}
      job=data.id;find('#files-cancel').hidden=false;poll(job,ticket);
    }catch(error){if(ticket===revision){busy(false);message(error.message,true);}}
  });
  root.addEventListener('click',event=>{const button=event.target.closest('[data-open-path]');if(button)open(button.dataset.openPath);const file=event.target.closest('[data-preview-path]');if(file)previewFile(file.dataset.previewPath,file.dataset.previewName);if(event.target.closest('[data-files-home]'))home();});
  find('#files-home').addEventListener('click',home);
  find('#files-prev').addEventListener('click',()=>{if(listing)open(current,Math.max(0,listing.offset-100));});
  find('#files-next').addEventListener('click',()=>{if(listing?.next_offset!==null)open(current,listing.next_offset);});
  find('#files-return').addEventListener('click',()=>open(current));
  find('#files-cancel').addEventListener('click',async()=>{await stop();busy(false);message('搜索已停止，保留已找到的结果。');});
  document.addEventListener('workbench:view',event=>{if(event.detail.view==='files')load();else{++revision;stop();busy(false);if(dialog.open)dialog.close();}});
  document.querySelector('#refresh').addEventListener('click',()=>{if(!visible())return;if(!initialized)load();else if(current)open(current,listing?.offset||0);else{initialized=false;load();}});
  addEventListener('pagehide',()=>{clearTimeout(timer);});
  if(visible())load();
})();
