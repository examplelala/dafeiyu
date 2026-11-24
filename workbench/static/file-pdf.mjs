import * as pdfjs from '/vendor/pdfjs-6.5.438/pdf.min.mjs';

pdfjs.GlobalWorkerOptions.workerSrc='/vendor/pdfjs-6.5.438/pdf.worker.min.mjs';
const $=selector=>document.querySelector(selector),status=$('#pdf-status'),viewport=$('#pdf-viewport');
const params=new URL(location.href).searchParams,path=params.get('path'),slides=params.get('slides')==='1';
const MAX_CANVASES=8,MAX_PIXELS=4000000;
let pdfDocument=null,loading=null,pageNumber=1,zoom=1,closed=false,painting=false,frame=0,resizeTimer;
const pages=[];
let wanted=new Set();

function controls(){
  for(const button of document.querySelectorAll('.pdf-toolbar button,input'))button.disabled=!pdfDocument;
  $('#pdf-prev').disabled=!pdfDocument||pageNumber<=1;
  $('#pdf-next').disabled=!pdfDocument||pageNumber>=pdfDocument.numPages;
}
function updateStatus(){
  if(!pdfDocument)return;
  const entry=pages[pageNumber-1];
  $('#pdf-page').value=pageNumber;
  $('#pdf-count').textContent='/ '+pages.length;
  status.textContent='第 '+pageNumber+' / '+pages.length+' 页 · '+Math.round(zoom*100)+'%'+
    (entry.state==='error'?' · 此页无法显示，可下载原文件查看。':entry.state!=='ready'?' · 正在显示…':'');
  controls();
}
// Binary search keeps scrolling inexpensive even in documents with many pages.
function indexAt(y){
  let low=0,high=pages.length-1;
  while(low<high){const mid=(low+high+1)>>1;if(pages[mid].node.offsetTop<=y)low=mid;else high=mid-1;}
  return low;
}
function anchor(){
  const index=indexAt(viewport.scrollTop+8),node=pages[index].node;
  return {index,fraction:(viewport.scrollTop-node.offsetTop)/Math.max(1,node.offsetHeight),left:viewport.scrollLeft};
}
function restore(saved){
  const node=pages[saved.index].node;
  viewport.scrollTop=node.offsetTop+saved.fraction*node.offsetHeight;
  viewport.scrollLeft=saved.left;
}
function dimensions(entry){
  const style=getComputedStyle(viewport),available=Math.max(100,viewport.clientWidth-parseFloat(style.paddingLeft)-parseFloat(style.paddingRight));
  entry.width=available*zoom;entry.height=entry.width*entry.originalHeight/entry.originalWidth;
  entry.node.style.width=entry.width+'px';entry.node.style.height=entry.height+'px';
}
function release(entry){
  ++entry.revision;
  const task=entry.task,canvas=entry.canvas;
  task?.cancel();entry.task=null;entry.canvas=null;entry.state='idle';
  entry.node.removeAttribute('data-rendered');entry.node.setAttribute('aria-busy','true');
  if(canvas){
    canvas.remove();
    // A cancelled render must settle before its backing store is discarded.
    if(task)task.promise.catch(()=>{}).finally(()=>{canvas.width=canvas.height=0;});
    else canvas.width=canvas.height=0;
  }
}
function layout(){
  if(!pdfDocument||closed)return;
  const saved=anchor();
  for(const entry of pages){release(entry);dimensions(entry);}
  restore(saved);schedule();
}
function schedule(){if(!frame&&!closed)frame=requestAnimationFrame(refresh);}
function refresh(){
  frame=0;if(!pdfDocument||closed)return;
  const top=viewport.scrollTop,bottom=top+viewport.clientHeight;
  let first=indexAt(top+8),last=indexAt(Math.max(top,bottom-8));
  if(pages[first].node.offsetTop+pages[first].height<top&&first<pages.length-1)first++;
  let current=first,largest=0;
  for(let index=first;index<=last;index++){
    const node=pages[index].node,overlap=Math.max(0,Math.min(bottom,node.offsetTop+pages[index].height)-Math.max(top,node.offsetTop));
    if(overlap>largest){largest=overlap;current=index;}
  }
  // Keep an explicitly selected page while it is fully visible. On a phone,
  // several landscape slides can fit at once and the last slide cannot align
  // with the top of the viewport because scrolling is clamped at the bottom.
  const selected=pages[pageNumber-1];
  if(selected.node.offsetTop>=top-1&&selected.node.offsetTop+selected.height<=bottom+1)current=pageNumber-1;
  pageNumber=current+1;
  const candidates=[];
  for(let i=Math.max(0,first-1);i<=Math.min(pages.length-1,last+1);i++)candidates.push(i);
  // Visible pages win over prefetch; the backing stores have a fixed upper bound.
  candidates.sort((a,b)=>Number(a<first||a>last)-Number(b<first||b>last)||Math.abs(a-first)-Math.abs(b-first));
  wanted=new Set(candidates.slice(0,MAX_CANVASES));
  for(const entry of pages)if(!wanted.has(entry.index)&&(entry.canvas||entry.state==='loading'))release(entry);
  updateStatus();pump();
}
async function paint(entry){
  const revision=entry.revision;
  entry.state='loading';let page;
  try{
    page=await pdfDocument.getPage(entry.index+1);
    if(closed||revision!==entry.revision||!wanted.has(entry.index))return;
    const original=page.getViewport({scale:1});
    if(entry.originalWidth!==original.width||entry.originalHeight!==original.height){
      const saved=anchor();entry.originalWidth=original.width;entry.originalHeight=original.height;
      dimensions(entry);restore(saved);schedule();
    }
    const view=page.getViewport({scale:entry.width/original.width});
    const ratio=Math.min(devicePixelRatio||1,2,Math.sqrt(MAX_PIXELS/(view.width*view.height)));
    const canvas=document.createElement('canvas');canvas.setAttribute('aria-label','第 '+(entry.index+1)+' 页');
    canvas.width=Math.max(1,Math.floor(view.width*ratio));canvas.height=Math.max(1,Math.floor(view.height*ratio));
    canvas.style.width=view.width+'px';canvas.style.height=view.height+'px';entry.canvas=canvas;entry.node.append(canvas);
    const task=page.render({canvasContext:canvas.getContext('2d'),viewport:view,transform:ratio===1?null:[ratio,0,0,ratio,0,0]});
    entry.task=task;await task.promise;
    if(closed||revision!==entry.revision)return;
    entry.task=null;entry.state='ready';entry.node.dataset.rendered='true';entry.node.setAttribute('aria-busy','false');
  }catch(error){
    if(!closed&&revision===entry.revision&&error.name!=='RenderingCancelledException'){
      entry.task=null;entry.state='error';entry.node.setAttribute('aria-busy','false');
      entry.node.querySelector('.pdf-placeholder').textContent='第 '+(entry.index+1)+' 页暂时无法显示，请下载原文件查看。';
    }
  }finally{page?.cleanup();if(!closed)updateStatus();}
}
async function pump(){
  if(painting||closed)return;painting=true;
  try{
    let next;
    while(!closed&&(next=[...wanted].map(index=>pages[index]).find(entry=>entry.state==='idle')))await paint(next);
  }finally{painting=false;}
}
function go(number){
  if(!pdfDocument)return;
  pageNumber=Math.max(1,Math.min(pages.length,Math.round(number)||1));
  viewport.scrollTop=pages[pageNumber-1].node.offsetTop-parseFloat(getComputedStyle(viewport).paddingTop);
  updateStatus();schedule();
}
$('#pdf-prev').addEventListener('click',()=>go(pageNumber-1));
$('#pdf-next').addEventListener('click',()=>go(pageNumber+1));
$('#pdf-page').addEventListener('change',event=>go(Number(event.target.value)));
$('#pdf-minus').addEventListener('click',()=>{zoom=Math.max(.5,zoom-.25);layout();});
$('#pdf-plus').addEventListener('click',()=>{zoom=Math.min(3,zoom+.25);layout();});
$('#pdf-fit').addEventListener('click',()=>{zoom=1;layout();});
viewport.addEventListener('scroll',schedule,{passive:true});
addEventListener('resize',()=>{clearTimeout(resizeTimer);resizeTimer=setTimeout(layout,150);});
addEventListener('pagehide',()=>{
  closed=true;clearTimeout(resizeTimer);cancelAnimationFrame(frame);
  for(const entry of pages)release(entry);wanted.clear();loading?.destroy();
});
try{
  if(!path)throw Error('missing path');
  loading=pdfjs.getDocument({url:(slides?'/api/files/slides/content?':'/api/files/content?')+new URLSearchParams({path}),
    disableAutoFetch:true,disableStream:true,rangeChunkSize:256*1024,
    cMapUrl:'/vendor/pdfjs-6.5.438/cmaps/',cMapPacked:true,standardFontDataUrl:'/vendor/pdfjs-6.5.438/standard_fonts/',
    isEvalSupported:false,useWasm:false});
  loading.onPassword=()=>{status.textContent='此文档已加密，请下载后输入密码打开。';loading.destroy();};
  loading.onProgress=data=>{if(!pdfDocument&&data.total)status.textContent='正在加载预览… '+Math.min(100,Math.round(data.loaded/data.total*100))+'%';};
  const loaded=await loading.promise,first=await loaded.getPage(1),original=first.getViewport({scale:1});
  if(!closed){
    pdfDocument=loaded;
    const fragment=document.createDocumentFragment();
    for(let index=0;index<pdfDocument.numPages;index++){
      const node=document.createElement('section');node.className='pdf-page';node.dataset.page=String(index+1);node.setAttribute('aria-label','第 '+(index+1)+' 页');
      const placeholder=document.createElement('span');placeholder.className='pdf-placeholder';placeholder.textContent='第 '+(index+1)+' 页';node.append(placeholder);fragment.append(node);
      const entry={index,node,originalWidth:original.width,originalHeight:original.height,revision:0,state:'idle',canvas:null,task:null};
      pages.push(entry);dimensions(entry);
    }
    viewport.append(fragment);$('#pdf-page').max=pages.length;first.cleanup();refresh();
  }
}catch{if(!closed&&!status.textContent.includes('已加密'))status.textContent='文档暂时无法预览，请下载原文件查看。';}
