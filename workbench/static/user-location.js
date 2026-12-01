'use strict';
(()=>{
const mobile=()=>/Android|iPhone|iPad|iPod/i.test(navigator.userAgent)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1);
const kind=mobile()?'phone':'computer';
const quick=document.getElementById('location-update');
const requestedValue=quick?new URLSearchParams(location.search).get('device'):null;
const requested=['phone','computer'].includes(requestedValue)?requestedValue:null;
const mismatch=quick&&requested&&requested!==kind;
let quickStarted=false,updated=false;
const AUTO_REFRESH_MS=2*60*60*1000;
const storage={get(key){try{return localStorage.getItem('dafeiyu.location.'+key);}catch{return null;}},set(key,value){try{localStorage.setItem('dafeiyu.location.'+key,value);}catch{}}};
let identity=storage.get('device');if(!/^[a-f0-9]{32}$/.test(identity||'')){identity=crypto.randomUUID().replaceAll('-','');storage.set('device',identity);}
let current=null,busy=false,lastAttempt=Number(storage.get('lastAttempt'))||0,refreshTimer,frame,loaded,pending,version=0,active=storage.get('active')==='1';
const cards=[];
async function request(path,body){
 const response=await fetch(path,{credentials:'same-origin',method:body===undefined?'GET':'POST',
  headers:body===undefined?{}:{'Content-Type':'application/json','X-Reminder-Token':document.querySelector('meta[name=reminder-token]').content},
  body:body===undefined?undefined:JSON.stringify(body)});
 const data=await response.json();if(!response.ok)throw Error(data.error||'位置同步未完成');
 const own=kind==='computer'?data.computer:data;return own||data;
}
const places=new Map();
let displayError='';
function placeName(fix){
 const key=fix.longitude.toFixed(6)+','+fix.latitude.toFixed(6);
 if(places.has(key))return places.get(key);
 const entry={pending:true,label:''};places.set(key,entry);
 if(places.size>32)places.delete(places.keys().next().value);
 request('/api/location/place',{longitude:fix.longitude,latitude:fix.latitude})
  .then(value=>{entry.label=value.label||'';}).catch(()=>{}).finally(()=>{entry.pending=false;render();});
 return entry;
}
function render(error){
 if(typeof error==='string')displayError=error;
 error=displayError;
 if(quick){
  const result=document.getElementById('location-update-result');result.hidden=!updated||!!error;result.textContent='位置已更新并保存，可以关闭此页，返回原聊天继续查询。';
  document.querySelector('.location-update-intro').textContent=error?'本次更新未完成，可以重试或按下方说明检查定位权限。':updated?'已保存这台设备的最新位置，无需保持此页打开。':'正在尝试获取这台设备的位置并保存，请按浏览器提示允许定位。';
 }
 for(const card of cards){
  const own=current?.enabled&&current.device_id===identity;
  card.querySelector('[data-location-enable]').setAttribute('aria-busy',String(busy));
  card.querySelector('[data-location-enable]').textContent=busy?'更新中…':own?'更新位置':current?.enabled?'改用此设备':'启用定位';
  card.querySelector('[data-location-enable]').disabled=busy;
  card.querySelector('[data-location-disable]').hidden=!current?.enabled;
  card.querySelector('[data-location-disable]').disabled=busy;
  let text=error||(busy?'正在更新位置…':!current?'正在读取位置…':!current.enabled?'尚未启用定位':current.fix?.observed_at&&!current.usable?'位置已过期，请更新':'等待定位');
  let meta='';
  if(current?.usable){
   const fix=current.fix;
   const place=placeName(fix);
   if(!error&&!busy)text=place.label?place.label+'附近':place.pending?'正在查询位置名称…':'已获取位置，暂无法显示地名';
   const time=new Date(fix.observed_at).toLocaleString('zh-CN',{timeZone:'Asia/Taipei',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
   meta=`${kind==='phone'?'手机':'电脑'}定位 · ${time}更新 · 约 ${Math.round(fix.accuracy_m)} 米`;
   const a=document.createElement('a');a.textContent='查看地图 ↗';a.href='https://uri.amap.com/marker?'+new URLSearchParams({position:fix.longitude+','+fix.latitude,name:place.label||'最近同步的位置',coordinate:'gaode',callnative:'0'});a.target='_blank';a.rel='noopener noreferrer';card.querySelector('[data-location-link]').replaceChildren(a);
  }else card.querySelector('[data-location-link]').replaceChildren();
  card.querySelector('[data-location-status]').textContent=text;
  const metaNode=card.querySelector('[data-location-meta]');metaNode.textContent=meta;metaNode.hidden=!meta;
 }
}
function provider(){
 if(!frame){frame=document.createElement('iframe');frame.title='设备定位服务';frame.hidden=true;frame.allow='geolocation';
  loaded=new Promise((resolve,reject)=>{frame.onload=resolve;frame.onerror=()=>reject(Error('定位服务未能加载'));});frame.src='/location-provider';document.body.append(frame);}
 return loaded;
}
async function locate(){
 await provider();
 return new Promise((resolve,reject)=>{const id=crypto.randomUUID(),timer=setTimeout(()=>{pending=null;reject(Error('定位超时，请稍后再试'));},45000);
  pending={id,resolve:value=>{clearTimeout(timer);pending=null;resolve(value);},reject:error=>{clearTimeout(timer);pending=null;reject(error);}};
  frame.contentWindow.postMessage({type:'dafeiyu-location-request',id,device_kind:kind,token:document.querySelector('meta[name=reminder-token]').content},location.origin);
 });
}
window.addEventListener('message',event=>{
 if(event.origin!==location.origin||event.source!==frame?.contentWindow||event.data?.type!=='dafeiyu-location-result'||event.data.id!==pending?.id)return;
 if(event.data.error)pending.reject(Error(event.data.error));else pending.resolve(event.data.fix);
});
async function refresh(){
 const revision=version,latest=await request('/api/location');if(revision!==version)return;current=latest;
 if(current.device_id!==identity||!current.enabled){active=false;storage.set('active','0');}
 render();
}
function scheduleRefresh(){
 clearTimeout(refreshTimer);
 if(quick)return;
 if(!active||document.visibilityState!=='visible')return;
 const delay=Math.max(1000,AUTO_REFRESH_MS-(Date.now()-lastAttempt));
 refreshTimer=setTimeout(()=>update().finally(scheduleRefresh),delay);
}
async function update(explicit=false){
 if(busy||mismatch||document.visibilityState!=='visible')return;
 lastAttempt=Math.max(lastAttempt,Number(storage.get('lastAttempt'))||0);
 if(!explicit&&(!active||Date.now()-lastAttempt<AUTO_REFRESH_MS))return;
 if(explicit){
  version++;
  for(const [key,place] of places)if(!place.pending&&!place.label)places.delete(key);
 }
 busy=true;updated=false;lastAttempt=Date.now();storage.set('lastAttempt',String(lastAttempt));const generation=version;let failure='';render('');
 try{
  if(explicit){storage.set('paused','0');current=await request('/api/location/enable',{device_id:identity,device_kind:kind});active=true;storage.set('active','1');}
  else {await refresh();if(!active)return;}
  const fix=await locate();if(generation!==version||!active)return;
  current=await request('/api/location/report',{...fix,device_id:identity});
  updated=true;
 }catch(error){failure=error.message;}finally{busy=false;render(failure);scheduleRefresh();}
}
async function disable(){
 // Stop pending callbacks before disabling the server-side source.
 version++;updated=false;active=false;storage.set('active','0');storage.set('paused','1');scheduleRefresh();
 try{current=await request('/api/location/disable',{device_kind:kind});render('');}catch(error){render(error.message);}
}
async function maybeStart(){
 if(quick){if(!quickStarted&&!mismatch&&document.visibilityState==='visible'){quickStarted=true;await update(true);}return;}
 if(active){await update();scheduleRefresh();return;}
 if(storage.get('paused')==='1'||!navigator.permissions?.query||document.visibilityState!=='visible')return;
 try{const permission=await navigator.permissions.query({name:'geolocation'});if(permission.state==='granted')await update(true);}catch{}
}
function mount(){
 if(mismatch){
  document.querySelector('.location-update-intro').textContent=requested==='phone'?'这是更新手机位置的链接，请用手机打开此页。当前在电脑上，不会覆盖手机位置。':'这是更新电脑位置的链接，请用电脑浏览器打开此页。当前在手机上，不会覆盖电脑位置。';
  const alternative=document.createElement('a');alternative.href='/location-update?device='+kind;alternative.className='button secondary';alternative.textContent='改为更新'+(kind==='phone'?'手机':'电脑')+'位置';quick.insertBefore(alternative,document.querySelector('.location-update-help'));return;
 }
 for(const id of quick?['location-update']:['work','settings']){const view=document.getElementById(id);if(!view)continue;
  const card=document.createElement('article');card.className='panel phone-location-panel';
  card.innerHTML='<div class="panel-head"><h2>我的位置</h2></div><div class="settings-body"><div class="location-summary"><p data-location-status role="status">正在读取位置…</p><p class="field-hint" data-location-meta hidden></p><p class="field-hint">网页前台每 2 小时刷新，关闭后暂停。</p></div><div class="detail-actions location-actions"><button type="button" class="button primary" data-location-enable>启用定位</button><button type="button" class="button secondary" data-location-disable hidden>停用</button><span data-location-link></span></div></div>';
  if(quick){card.querySelector('.location-summary > .field-hint:last-child').textContent='更新后保存本次定位，无需保持此页打开。';}
  card.querySelector('[data-location-enable]').addEventListener('click',()=>update(true));card.querySelector('[data-location-disable]').addEventListener('click',disable);if(quick)view.insertBefore(card,document.getElementById('location-update-result'));else view.prepend(card);cards.push(card);
 }
 // Normal pages auto-attempt only after a prior grant; the dedicated page is
 // opened deliberately to refresh and can request permission on that visit.
 maybeStart();
 if(['work','settings'].includes(new URL(location.href).searchParams.get('view')))refresh().catch(error=>render(error.message));
 render();
}
document.addEventListener('workbench:view',event=>{if(['work','settings'].includes(event.detail.view))refresh().catch(error=>render(error.message));});
document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible')maybeStart();});
window.addEventListener('pageshow',()=>maybeStart());
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',mount);else mount();
})();
