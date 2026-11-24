'use strict';
/* Application-owned declarative renderers. No model-authored JS/options execute. */
window.ChatVisuals=(()=>{
 const states=new Set();
 let diagramQueue=Promise.resolve(),serial=0,watcher=null;
 const node=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e;};
 const fail=message=>{throw Error(message);};
 function keys(value,allowed,label){if(!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).some(k=>!allowed.includes(k)))fail(label+' 格式错误或包含不支持的字段');}
 function str(value='',max=800){if(typeof value!=='string'||value.length>max)fail('文字格式错误或过长');return value;}
 function validateChart(d){
  keys(d,['version','type','title','description','data_status','unit','x_label','y_label','labels','series','sources','queried_at','horizontal','stacked','area','related_artifact_id','references'],'图表');
  if(new TextEncoder().encode(JSON.stringify(d)).length>128*1024)fail('图表不能超过 128 KB');
  if((d.version??1)!==1||!['bar','line','pie','donut'].includes(d.type))fail('不支持的图表版本或类型');
  const out={version:1,type:d.type};
  for(const [k,n] of [['title',120],['description',800],['unit',40],['x_label',80],['y_label',80],['queried_at',80]])out[k]=str(d[k]??'',n);
  out.data_status=d.data_status??'observed';if(!['observed','derived','example','estimate'].includes(out.data_status))fail('数据状态错误');
  if(!Array.isArray(d.labels)||!d.labels.length||d.labels.length>2000)fail('图表需要 1–2000 个分类标签');
  out.labels=d.labels.map(v=>str(v,120));
  if(!Array.isArray(d.series)||!d.series.length||d.series.length>8||d.labels.length*d.series.length>2000)fail('图表最多 8 组序列、2000 个数值位置');
  out.series=d.series.map(s=>{keys(s,['name','values'],'序列');if(!Array.isArray(s.values)||s.values.length!==d.labels.length)fail('序列数值与标签数量必须一致');if(s.values.some(v=>v!==null&&(typeof v!=='number'||!Number.isFinite(v)||Math.abs(v)>1e15)))fail('数值必须是绝对值不超过 1e15 的有限数字或 null');return {name:str(s.name??'',80),values:s.values.slice()};});
  for(const f of ['horizontal','stacked','area']){if(f in d&&typeof d[f]!=='boolean')fail(f+' 必须为布尔值');out[f]=d[f]??false;}
  if(out.horizontal&&d.type!=='bar'||out.area&&d.type!=='line'||out.stacked&&!(d.type==='bar'||d.type==='line'&&out.area))fail('图表类型与横向/面积/堆叠设置不匹配');
  if(['pie','donut'].includes(d.type)&&(d.series.length!==1||out.series[0].values.some(v=>v!==null&&v<0)||out.series[0].values.reduce((a,v)=>a+(v??0),0)<=0))fail('饼图需要单组非负数值且总和大于零');
  if(!Array.isArray(d.sources??[])||(d.sources??[]).length>12)fail('来源最多 12 条');
  out.sources=(d.sources??[]).map(s=>{keys(s,['label','url'],'来源');const r={label:str(s.label??'',200)};if('url'in s){const url=str(s.url,2000);let u;try{u=new URL(url);}catch{fail('来源链接格式错误');}if(!['http:','https:'].includes(u.protocol)||u.username||u.password||/\s/.test(url))fail('来源链接必须为无凭据的 HTTP/HTTPS 地址');r.url=url;}return r;});
  if('related_artifact_id'in d){if(!/^[a-f0-9]{32}$/.test(d.related_artifact_id))fail('关联展示编号格式错误');out.related_artifact_id=d.related_artifact_id;}
  if('references'in d){if(!Array.isArray(d.references)||d.references.length!==d.labels.length)fail('引用数量必须与标签一致');out.references=d.references.map(r=>{keys(r,['point_id','route_id'],'引用');return Object.fromEntries(Object.entries(r).map(([k,v])=>[k,str(v,100)]));});}
  return out;
 }
 function validateDiagram(value){
  const source=str(value,16000).trim(),lines=source.split('\n').map(s=>s.trim()).filter(s=>s&&!s.startsWith('%%'));
  if(!lines.length||!/^(flowchart|graph|sequenceDiagram|classDiagram|stateDiagram-v2|mindmap)(\s|;|$)/.test(lines[0]))fail('图示支持流程、时序、类、状态及思维导图，不支持配置 frontmatter');
  const checked=source.replace(/(?:<\|?)?[-=.]+(?:\|?>{1,2})?/g,'');
  if(/%%\s*\{|\b(click|href|link|image|icon|classDef|linkStyle|style)\b|https?\s*:|<|>/i.test(checked))fail('图示不支持外部资源、HTML、交互链接、样式或配置指令');
  if(source.split('\n').length>250||(source.match(/;/g)||[]).length>250)fail('图示过大，请拆成几张小图');
  return source;
 }
 function load(kind){
  if(kind==='chart'&&window.echarts)return Promise.resolve(window.echarts);
  if(kind==='diagram'&&window.DafeiyuMermaid)return Promise.resolve(window.DafeiyuMermaid);
  return Promise.reject(Error('绘图库未正确加载，请重新打开展示'));
 }
 function download(data,name){const a=node('a');a.href=data;a.download=name;document.body.append(a);a.click();a.remove();}
 function blobDownload(content,type,name){const url=URL.createObjectURL(new Blob([content],{type}));download(url,name);setTimeout(()=>URL.revokeObjectURL(url),1000);}
 function option(d){
  const pie=['pie','donut'].includes(d.type),names=d.series.map((s,i)=>s.name||'序列 '+(i+1));
  const common={animation:false,color:['#398572','#548aca','#e6ad53','#b77caa','#69a7a1','#c77968','#8b90c2','#9ca856'],textStyle:{fontFamily:'system-ui, sans-serif'},aria:{enabled:true},tooltip:{trigger:pie?'item':'axis',renderMode:'richText',confine:true},legend:{type:'scroll',top:4,data:pie?d.labels:names},series:[]};
  if(pie){common.series=[{type:'pie',name:names[0],radius:d.type==='donut'?['38%','66%']:'66%',center:['50%','56%'],label:{show:d.labels.length<=12,overflow:'truncate',width:100},data:d.labels.flatMap((name,i)=>d.series[0].values[i]===null?[]:[{name,value:d.series[0].values[i]}])}];return common;}
  const category={type:'category',data:d.labels,name:d.x_label,axisLabel:{hideOverlap:true,interval:d.labels.length>12?'auto':0}},value={type:'value',name:d.y_label||d.unit,scale:false};
  common.grid={left:20,right:24,top:64,bottom:58,containLabel:true};common.xAxis=d.horizontal?value:category;common.yAxis=d.horizontal?category:value;
  if(d.labels.length>12)common.dataZoom=[{type:'inside',...(d.horizontal?{yAxisIndex:0}:{xAxisIndex:0})},{type:'slider',...(d.horizontal?{yAxisIndex:0,right:0,width:12}:{xAxisIndex:0,bottom:4,height:16})}];
  common.series=d.series.map((s,i)=>({name:names[i],type:d.type,data:s.values,connectNulls:false,smooth:false,...(d.stacked?{stack:'total'}:{}),...(d.area?{areaStyle:{opacity:.2}}:{}),...(d.type==='bar'?{barMaxWidth:48}:{showSymbol:d.labels.length<=40})}));return common;
 }
 function dataTable(d){
  const wrap=node('div','visual-table-wrap'),table=node('table'),head=node('tr');head.append(node('th','',d.x_label||'分类'));d.series.forEach((s,i)=>head.append(node('th','',(s.name||'序列 '+(i+1))+(d.unit?'（'+d.unit+'）':''))));const thead=node('thead');thead.append(head);table.append(thead);const body=node('tbody');
  d.labels.forEach((label,i)=>{const row=node('tr');row.append(node('th','',label));d.series.forEach(s=>row.append(node('td','',s.values[i]===null?'暂无数据':String(s.values[i]))));body.append(row);});table.append(body);wrap.append(table);return wrap;
 }
 function diagramViewport(stage,svg,actions=null){
  const bounds=svg.viewBox.baseVal,width=bounds.width,height=bounds.height;
  if(!(width>0&&height>0))fail('图示尺寸无效');
  const toolbar=node('div','diagram-tools'),percent=node('output','diagram-percent'),hint=node('p','diagram-hint','点击图后滚轮缩放 · 拖动查看 · 手机双指缩放');
  toolbar.setAttribute('role','toolbar');toolbar.setAttribute('aria-label','图示缩放');
  stage.before(toolbar,hint);stage.classList.add('diagram-viewport');stage.tabIndex=0;
  stage.setAttribute('role','region');stage.setAttribute('aria-label','图示查看区，可用加减键缩放、方向键移动、0 键适应窗口');
  const controller=new AbortController(),signal=controller.signal;
  let scale=1,x=0,y=0,fitting=true,viewWidth=0,viewHeight=0,mouse=null,touch=null;
  const listen=(target,type,handler,options={})=>target.addEventListener(type,handler,{...options,signal});
  const fitScale=()=>Math.min((stage.clientWidth-32)/width,(stage.clientHeight-32)/height,8);
  const minimum=()=>Math.max(.001,Math.min(.1,fitScale()));
  function control(label,text,action){const b=node('button','',text);b.type='button';b.setAttribute('aria-label',label);listen(b,'click',action);toolbar.append(b);return b;}
  const minus=control('缩小图示','−',()=>zoom(scale/1.25)),plus=control('放大图示','+',()=>zoom(scale*1.25));
  toolbar.insertBefore(percent,plus);control('适应窗口','适应窗口',()=>fit());control('恢复原始比例','100%',()=>zoom(1));
  if(actions)toolbar.append(actions);
  function paint(){
   const w=stage.clientWidth,h=stage.clientHeight,sw=width*scale,sh=height*scale;
   x=sw<=w?(w-sw)/2:Math.max(w-sw-16,Math.min(16,x));
   y=sh<=h?(h-sh)/2:Math.max(h-sh-16,Math.min(16,y));
   svg.style.transform='translate('+x+'px,'+y+'px) scale('+scale+')';
   percent.value=Math.round(scale*100)+'%';minus.disabled=scale<=minimum()+.00001;plus.disabled=scale>=8;
   stage.dataset.zoom=String(scale);stage.classList.toggle('diagram-pannable',sw>w||sh>h);
  }
  function zoom(next,cx=stage.clientWidth/2,cy=stage.clientHeight/2){
   next=Math.max(minimum(),Math.min(8,next));const ratio=next/scale;
   x=cx-(cx-x)*ratio;y=cy-(cy-y)*ratio;scale=next;fitting=false;paint();
  }
  function fit(){scale=Math.max(.001,fitScale());x=(stage.clientWidth-width*scale)/2;y=(stage.clientHeight-height*scale)/2;fitting=true;paint();}
  function resize(){
   if(!document.body.classList.contains('visual-expanded'))stage.style.height=Math.min(480,Math.max(180,height*Math.min(1,Math.max(1,stage.clientWidth-32)/width)+32))+'px';
   if(fitting)fit();else{x+=(stage.clientWidth-viewWidth)/2;y+=(stage.clientHeight-viewHeight)/2;paint();}
   viewWidth=stage.clientWidth;viewHeight=stage.clientHeight;
  }
  const local=(clientX,clientY)=>{const r=stage.getBoundingClientRect();return {x:clientX-r.left,y:clientY-r.top};};
  listen(stage,'wheel',e=>{
   // Ordinary scrolling stays with the chat until the viewer is explicitly focused.
   if(!e.ctrlKey&&document.activeElement!==stage)return;
   e.preventDefault();const p=local(e.clientX,e.clientY),delta=e.deltaY*(e.deltaMode===1?16:e.deltaMode===2?stage.clientHeight:1);
   zoom(scale*Math.exp(-Math.max(-300,Math.min(300,delta))*.003),p.x,p.y);
  },{passive:false});
  listen(stage,'pointerdown',e=>{
   if(e.pointerType==='touch'||e.button!==0)return;
   e.preventDefault();stage.focus({preventScroll:true});mouse={id:e.pointerId,x:e.clientX,y:e.clientY};stage.setPointerCapture(e.pointerId);stage.classList.add('diagram-dragging');
  });
  listen(stage,'pointermove',e=>{if(!mouse||e.pointerId!==mouse.id)return;x+=e.clientX-mouse.x;y+=e.clientY-mouse.y;mouse={id:e.pointerId,x:e.clientX,y:e.clientY};fitting=false;paint();});
  const release=()=>{mouse=null;stage.classList.remove('diagram-dragging');};
  listen(stage,'pointerup',release);listen(stage,'pointercancel',release);listen(stage,'lostpointercapture',release);
  function beginTouch(e){
   const points=[...e.touches];if(!points.length){touch=null;return;}
   const two=points.length>=2,first=points[0],second=points[1]||first;
   const center=local((first.clientX+second.clientX)/2,(first.clientY+second.clientY)/2);
   touch={two,scale,x,y,center,distance:Math.hypot(first.clientX-second.clientX,first.clientY-second.clientY),pan:stage.classList.contains('diagram-pannable')};
   if(two)e.preventDefault();
  }
  listen(stage,'touchstart',beginTouch,{passive:false});
  listen(stage,'touchmove',e=>{
   if(!touch)return;const points=[...e.touches],two=points.length>=2;if(two!==touch.two){beginTouch(e);return;}
   if(!two&&!touch.pan)return;
   e.preventDefault();const first=points[0],second=points[1]||first,center=local((first.clientX+second.clientX)/2,(first.clientY+second.clientY)/2);
   scale=two?Math.max(minimum(),Math.min(8,touch.scale*Math.hypot(first.clientX-second.clientX,first.clientY-second.clientY)/Math.max(1,touch.distance))):touch.scale;
   x=center.x-(touch.center.x-touch.x)*scale/touch.scale;y=center.y-(touch.center.y-touch.y)*scale/touch.scale;fitting=false;paint();
  },{passive:false});
  listen(stage,'touchend',beginTouch,{passive:false});listen(stage,'touchcancel',()=>{touch=null;});
  listen(stage,'keydown',e=>{
   if(e.ctrlKey||e.metaKey||e.altKey)return;
   if(['+','=','-','0','1','ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(e.key))e.preventDefault();else return;
   if(e.key==='+'||e.key==='=')zoom(scale*1.25);else if(e.key==='-')zoom(scale/1.25);else if(e.key==='0')fit();else if(e.key==='1')zoom(1);
   else{if(e.key==='ArrowLeft')x+=40;if(e.key==='ArrowRight')x-=40;if(e.key==='ArrowUp')y+=40;if(e.key==='ArrowDown')y-=40;fitting=false;paint();}
  });
  resize();return {resize,dispose:()=>controller.abort()};
 }
 function track(state){states.add(state);if(!watcher){watcher=new MutationObserver(()=>{for(const s of states)if(!s.box.isConnected)s.dispose();});watcher.observe(document.body,{childList:true,subtree:true});}}
 function create(kind,raw,settings={}){
  if(document.body.classList.contains('visual-document'))return createInner(kind,raw,settings);
  const box=node('section','chat-visual visual-embed'),frame=node('iframe','visual-frame'),actions=node('div','visual-frame-actions');
  box.dataset.visualKind=kind;frame.title=settings.title||(kind==='chart'?'数据图表':'流程图示');frame.src='/visual-preview/'+kind+'?embedded=1'+(settings.expanded?'&expanded=1':'');frame.loading='lazy';frame.referrerPolicy='no-referrer';frame.setAttribute('sandbox','allow-scripts allow-downloads');
  const receive=event=>{if(settings.expanded||event.source!==frame.contentWindow||event.data?.type!=='dafeiyu-visual-height'||!Number.isFinite(event.data.height))return;frame.style.height=Math.max(180,Math.min(1400,event.data.height))+'px';};
  window.addEventListener('message',receive);frame.addEventListener('load',()=>frame.contentWindow?.postMessage({type:'dafeiyu-visual-data',kind,raw,title:settings.title||''},'*'));
  const state={box,dispose:()=>{window.removeEventListener('message',receive);states.delete(state);}};track(state);
  if(!settings.expanded){const b=node('button','','展开查看');b.type='button';b.addEventListener('click',()=>{const dialog=node('dialog','visual-dialog'),close=node('button','visual-close','关闭 ✕');close.type='button';close.addEventListener('click',()=>dialog.close());dialog.append(close,create(kind,raw,{...settings,expanded:true}));dialog.addEventListener('close',()=>{dispose(dialog);dialog.remove();});document.body.append(dialog);dialog.showModal();});actions.append(b);box.append(actions);}
  box.append(frame);return box;
 }
 function createInner(kind,raw,settings={}){
  const params=new URLSearchParams(location.search);
  // Registered cards/dialogs and the standalone wrapper already provide a title.
  const parentTitle=params.get('visual')==='1'||!params.has('embedded')&&window.parent!==window;
  if(params.get('expanded')==='1'||!params.has('embedded'))document.body.classList.add('visual-expanded');
  const box=node('section','chat-visual'),head=node('div','visual-head'),title=node('strong','',settings.title||(kind==='chart'?'数据图表':'流程图示')),controls=node('div','visual-actions'),stage=node('div','visual-stage'),status=node('p','visual-status','正在准备图表…'),detail=node('details','visual-details'),summary=node('summary','',kind==='chart'?'查看数据':'查看源码');
  box.dataset.visualKind=kind;box.setAttribute('aria-label',title.textContent);head.append(title,controls);box.append(head,status,stage,detail);detail.append(summary);
  if(parentTitle){title.hidden=true;head.classList.add('visual-head-compact');}
  let value,chart=null,diagram=null,observer=null,rendered=false,disposed=false,svgText='';
  const cleanups=()=>{disposed=true;observer?.disconnect();diagram?.dispose();if(chart){chart.dispose();chart=null;}states.delete(state);};
  const state={box,dispose:cleanups};
  function button(text,action){const b=node('button','',text);b.type='button';b.addEventListener('click',action);controls.append(b);return b;}
  function error(e){status.hidden=false;status.textContent='暂时无法绘图：'+(e.message||'请检查格式');stage.replaceChildren();}
  try{
   if(kind==='chart'){
    value=validateChart(typeof raw==='string'?JSON.parse(raw):raw);title.textContent=value.title||settings.title||'数据图表';detail.append(dataTable(value));
    const notes=[];if(value.description)notes.push(value.description);if(value.unit)notes.push('单位：'+value.unit);notes.push({observed:'已取得数据',derived:'计算结果',example:'示例数据',estimate:'估算数据'}[value.data_status]);if(value.sources.length)notes.push('来源：'+value.sources.map(s=>s.label||s.url).join('、'));else notes.push('来源未注明');if(value.queried_at)notes.push('查询时间：'+value.queried_at);if(['pie','donut'].includes(value.type)&&value.series[0].values.includes(null))notes.push('占比仅基于已知数值');box.insertBefore(node('p','visual-caption',notes.join(' · ')),stage);
    button('下载 PNG',()=>{if(chart)download(chart.getDataURL({type:'png',pixelRatio:2,backgroundColor:'#fff'}),'图表.png');});
    button('下载数据',()=>blobDownload(JSON.stringify(value,null,2),'application/json','图表数据.json'));
   }else{
    value=validateDiagram(raw);const pre=node('pre'),code=node('code','',value);pre.append(code);detail.append(pre);
    button('下载 SVG',()=>{if(svgText)blobDownload(svgText,'image/svg+xml','图示.svg');});
   }
   box.setAttribute('aria-label',title.textContent);
   if(!settings.expanded)button('展开查看',()=>{
    const dialog=node('dialog','visual-dialog'),close=node('button','visual-close','关闭 ✕');close.type='button';close.addEventListener('click',()=>dialog.close());const large=create(kind,value,{title:title.textContent,expanded:true});dialog.append(close,large);dialog.addEventListener('close',()=>{dispose(dialog);dialog.remove();});dialog.addEventListener('click',e=>{if(e.target===dialog)dialog.close();});document.body.append(dialog);dialog.showModal();
   });
   async function render(){
    if(rendered||disposed||!box.isConnected||stage.clientWidth<20)return;rendered=true;status.textContent='正在绘图…';
    try{
     const lib=await load(kind);if(disposed||!box.isConnected)return;
     if(kind==='chart'){chart=lib.init(stage,null,{renderer:'canvas'});chart.setOption(option(value));}
     else{
      const task=async()=>{
       if(disposed||!box.isConnected)return;
       lib.initialize({startOnLoad:false,securityLevel:'strict',maxTextSize:16000,maxEdges:300,htmlLabels:false,flowchart:{htmlLabels:false},theme:'neutral',fontFamily:'system-ui, sans-serif',suppressErrorRendering:true});
       const id='dfy-diagram-'+(++serial),temp=node('div','visual-render-temp');document.body.append(temp);
       try{
        const result=await lib.render(id,value,temp);if(disposed||!box.isConnected)return;
        if(result.svg.length>1024*1024)fail('图示过大，请拆分');
        if(/@import|url\(\s*['"]?(?!#)/i.test(result.svg.replace(/url\(\s*['"]?#[^)]*\)/gi,'')))fail('图示包含不支持的资源引用');
        const fragment=DOMPurify.sanitize(result.svg,{RETURN_DOM_FRAGMENT:true,USE_PROFILES:{svg:true,svgFilters:true},ADD_TAGS:['style'],FORBID_TAGS:['foreignObject','script','a','image','use','animate','animateMotion','animateTransform','set'],FORBID_ATTR:['href','xlink:href','onload','onclick'],ALLOW_DATA_ATTR:false});
        const svg=fragment.querySelector('svg');if(!svg)fail('图示未能生成');
        const bounds=svg.viewBox.baseVal;svg.setAttribute('width',bounds.width);svg.setAttribute('height',bounds.height);svg.style.maxWidth='none';svg.setAttribute('role','img');svg.setAttribute('aria-label',title.textContent);stage.replaceChildren(fragment);svgText=new XMLSerializer().serializeToString(svg);
        diagram=diagramViewport(stage,svg,parentTitle?controls:null);if(parentTitle)head.remove();
       }finally{temp.remove();}
      };
      const job=diagramQueue.then(task);diagramQueue=job.catch(()=>{});await job;
     }
     if(!disposed)status.hidden=true;
    }catch(e){if(!disposed){error(e);rendered=false;const retry=node('button','','重试');retry.type='button';retry.addEventListener('click',()=>render());status.append(retry);}}
   }
   observer=new ResizeObserver(()=>{if(chart)chart.resize();else if(diagram)diagram.resize();else render();});observer.observe(stage);track(state);queueMicrotask(render);
  }catch(e){error(e);const pre=node('pre','',typeof raw==='string'?raw:JSON.stringify(raw,null,2));detail.append(pre);detail.open=true;}
  return box;
 }
 function dispose(root){for(const state of states)if(root===state.box||root.contains(state.box))state.dispose();}
 return {create,dispose,validateChart,validateDiagram,option};
})();
