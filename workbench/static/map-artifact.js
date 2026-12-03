'use strict';
(()=>{
const data=JSON.parse(document.getElementById('map-data').textContent),model=data.map,$=id=>document.getElementById(id);
const node=(tag,cls,value)=>{const el=document.createElement(tag);if(cls)el.className=cls;if(value!==undefined)el.textContent=value;return el;};
const hasValue=value=>value!==undefined&&value!==null&&!['','—','-','暂无','未知','未提供','无数据','n/a'].includes(String(value).trim().toLowerCase());
const params=new URLSearchParams(location.search),mediaView=params.get('view');
if(mediaView&&parent!==window)document.body.classList.add('in-parent-modal');
model.days??=[];model.routes??=[];
const positionOnly=model.intent==='position';
if(positionOnly){model.routes=[];model.points.forEach(point=>{point.travel_time='';});}
const reference=model.reference;
model.points.forEach((p,i)=>{p.id||='point-'+(i+1);});
model.routes.forEach((r,i)=>{r.id||='route-'+(i+1);if(model.points.length===2&&!r.origin_id&&!r.destination_id){r.origin_id=model.points[0].id;r.destination_id=model.points[1].id;}});
const scene=model.scene|| (model.days.length?'itinerary':model.routes.length?'route':model.center||model.points.length>1?'explore':'place');
const pointsById=new Map(model.points.map((point,i)=>[point.id,{point,index:i}]));
const labels={place:'地点详情',explore:'周边与地点',route:'出行比较',itinerary:'行程安排'};
const buttons=[],routeButtons=[];
let map=null,markers=[],lines=[],contextOverlays=[],selected=Math.max(0,model.points.findIndex(p=>p.id===model.focus_id));
let activeRoute=0,activeDay=0,group='',panel='',destination='',comparison=false,generation=0,resizeTimer;
if(params.has('point'))selected=Math.max(0,model.points.findIndex(p=>p.id===params.get('point')));
if(params.has('route'))activeRoute=Math.max(0,model.routes.findIndex(r=>r.id===params.get('route')));
if(params.has('day'))activeDay=Math.max(0,model.days.findIndex(d=>d.id===params.get('day')));
let visibleIndices=new Set(model.points.map((_,i)=>i));
if(new URLSearchParams(location.search).get('embedded')==='1')document.body.classList.add('embedded');
document.body.dataset.scene=scene;$('scene-label').textContent=labels[scene];
document.body.dataset.intent=model.intent||'legacy';
$('title').textContent=data.title;document.title=data.title+' · 大肥鱼';$('summary').textContent=data.summary;$('summary').hidden=!data.summary;
$('count').textContent=model.points.length;$('source').textContent=model.source;$('source').title=model.source;
const date=new Date(model.queried_at);$('updated').textContent=Number.isNaN(date.getTime())?'':new Intl.DateTimeFormat('zh-CN',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',timeZone:'Asia/Taipei'}).format(date)+' 查询';
if(model.city){$('city').hidden=false;$('city').textContent=model.city;}
function relationship(point){return point.distance_kind==='straight'&&point.distance?['直线 '+point.distance,point.direction&&'大致在'+point.direction+'方向'].filter(Boolean).join(' · '):'';}
if(reference){
 $('reference-card').hidden=false;$('reference-name').textContent=reference.name;
 const time=reference.observed_at?new Date(reference.observed_at):null;
 const meta=[time&&!Number.isNaN(time.getTime())?'定位于 '+new Intl.DateTimeFormat('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',timeZone:'Asia/Taipei'}).format(time):'',reference.accuracy_m?'定位精度约 '+Math.round(reference.accuracy_m)+' 米':''].filter(Boolean).join(' · ');
 $('reference-meta').textContent=meta;$('reference-meta').hidden=!meta;
 if(!positionOnly)$('reference-distance-note').textContent='地点直线距离以此为参照；路线距离见出行方案';
 $('map-legend').hidden=!positionOnly;$('map-legend').firstElementChild.lastChild.textContent=reference.kind==='user'?'最近定位':'参照位置';
}
if(model.location_note){$('location-note').hidden=false;$('location-note').textContent=model.location_note;}
if(model.location_note&&data.locationUpdate){const link=node('a','location-update-link','更新'+(model.location_device==='computer'?'电脑':'手机')+'位置 ↗');link.href=data.locationUpdate.url;link.target='_blank';link.rel='noopener noreferrer';$('location-note').append(document.createElement('br'),link);}
function routeNotice(extra=''){const notice=[model.route_notice,extra].filter(Boolean).join('\n');$('route-notice').textContent=notice;$('route-notice').hidden=positionOnly||!notice;}
routeNotice();
const routeColors={driving:'#167565',transit:'#397eb7',walking:'#a77530',cycling:'#8065a5'};
function url(point){return 'https://uri.amap.com/marker?'+new URLSearchParams({position:point.location.join(','),name:point.name,src:'dafeiyu',coordinate:'gaode',callnative:'0'});}
function nativeMode(route){const mode=String(route.mode||'').toLowerCase();return {driving:'car',car:'car',transit:'bus',bus:'bus',walking:'walk',walk:'walk',cycling:'ride',bicycling:'ride',ride:'ride'}[mode]||(/公交|地铁/.test(route.name)?'bus':/步行/.test(route.name)?'walk':/骑行/.test(route.name)?'ride':/驾车/.test(route.name)?'car':'');}
function updateAmapLink(){
 const route=panel==='routes'?model.routes[activeRoute]:null,start=pointsById.get(route?.origin_id)?.point,end=pointsById.get(route?.destination_id)?.point;
 let point=model.points[selected];if(panel==='itinerary')point=pointsById.get(model.days[activeDay]?.stops[0]?.point_id)?.point||point;
 let href=url(point),title='在高德中查看 '+point.name;
 const mode=route&&nativeMode(route);if(start&&end&&mode){href='https://uri.amap.com/navigation?'+new URLSearchParams({from:[...start.location,start.name].join(','),to:[...end.location,end.name].join(','),mode,src:'dafeiyu',coordinate:'gaode',callnative:innerWidth<=620||navigator.maxTouchPoints>0?'1':'0'});title='在高德中查看 '+route.name+'路线';}
 for(const id of ['amap-open','large-amap-open']){$(id).href=href;$(id).title=title;}
}
function facts(values){const dl=node('dl','point-facts');for(const [label,value] of values){if(hasValue(value)){dl.append(node('dt','',label),node('dd','',value));}}return dl;}
function role(point){if(positionOnly)return {origin:'参照',destination:'目标',center:'中心'}[point.role]||'';const route=model.routes[activeRoute];if(scene==='route'&&route){if(route.origin_id===point.id)return '起点';if(route.destination_id===point.id)return '终点';}return {origin:'起点',destination:'终点',center:'中心',stop:'途经'}[point.role]|| (scene==='route'&&model.points.length===2?(point===model.points[0]?'起点':'终点'):'');}
function markerLabel(point,index){if(panel==='itinerary'){const position=model.days[activeDay]?.stops.findIndex(stop=>stop.point_id===point.id);if(position>=0)return String(position+1);}return role(point)||String(index+1);}
function detail(index){
 const point=model.points[index],body=$('point-detail-body');body.replaceChildren();
 const badge=role(point);if(badge)body.append(node('span','point-role',badge));body.append(node('h2','point-title',point.name));
 if(point.address)body.append(node('p','point-address',point.address));
 const relative=reference&&relationship(point);
 if(relative){const card=node('div','distance-card');card.append(node('span','distance-caption','距 '+reference.name+' · 直线距离'),node('strong','distance-value',point.distance));if(point.direction)card.append(node('span','distance-direction','大致在'+point.direction+'方向'));body.append(card);}
 if(point.photos?.length){const photos=node('div','point-photos');point.photos.forEach((source,i)=>{const button=node('button','photo-thumb');button.type='button';button.setAttribute('aria-label','放大查看 '+point.name+'的照片');const img=node('img');img.src=source;img.alt=point.name+'的地点照片';img.loading='lazy';img.referrerPolicy='no-referrer';img.addEventListener('error',()=>button.remove(),{once:true});button.append(img);button.addEventListener('click',()=>openPhoto(point,i));photos.append(button);});body.append(photos);}
 body.append(facts([['评分',point.rating],['参考消费',point.cost],['营业时间',point.opening_hours],['联系电话',point.phone],
  [point.distance_kind==='straight'?'直线距离':'距离',relative?'':point.distance],['出行用时',positionOnly?'':point.travel_time],['分类',point.category],['商圈',point.business_area],['城市',point.city],...(point.details||[]).map(row=>[row.label,row.value])]));
 if(point.note)body.append(node('p','point-note',point.note));
 const link=node('a','point-map-link','在高德中查看 ↗');link.href=url(point);link.target='_blank';link.rel='noopener noreferrer';body.append(link);
 $('detail-back').hidden=scene==='place'&&model.points.length===1;
}
function choose(index,pan=true,open=false){
 selected=index;const point=model.points[index];buttons.forEach((button,i)=>button.setAttribute('aria-pressed',String(i===index)));
 markers.forEach((marker,i)=>{const content=marker.getContent();content.classList.toggle('active',i===index);(content.querySelector('.map-pin')||content).classList.toggle('active',i===index);marker.setzIndex(i===index?200:100);});
 $('selected-number').textContent=role(point)||index+1;$('selected-name').textContent=point.name;$('selected-address').textContent=relationship(point)||point.address||point.note||'点击高德查看地点详情';$('selected-link').href=url(point);
 $('selection').hidden=scene==='place'||panel==='routes'||panel==='itinerary';
 if(open){detail(index);showPanel('detail');}
 if(map&&pan){if(positionOnly&&reference)fit();else map.setZoomAndCenter(Math.max(map.getZoom(),14),point.location);}
 updateAmapLink();
}
function ordered(){
 const query=$('search').value.trim().toLocaleLowerCase();const indices=model.points.map((_,i)=>i).filter(i=>{const p=model.points[i];return (!group||p.group===group)&&(!query||[p.name,p.address,p.category,p.note].join(' ').toLocaleLowerCase().includes(query));});
 const number=(p,key)=>{const value=Number.parseFloat(p[key]);return Number.isFinite(value)?value:null;};
 const sort=$('sort').value;
 if(sort==='distance'||sort==='rating')indices.sort((a,b)=>{const x=number(model.points[a],sort==='distance'?'distance_m':'rating'),y=number(model.points[b],sort==='distance'?'distance_m':'rating');return x===null?(y===null?a-b:1):y===null?-1:sort==='rating'?y-x:x-y;});
 if(sort==='name')indices.sort((a,b)=>model.points[a].name.localeCompare(model.points[b].name,'zh-CN'));
 return indices;
}
function pointComparison(indices){
 const fields=[['distance','距离'],['rating','评分'],['cost','参考消费'],['travel_time','用时']].filter(([key])=>indices.some(i=>hasValue(model.points[i][key])));
 const table=node('table','point-comparison-table'),head=node('thead'),tr=node('tr');['地点',...fields.map(([,label])=>label)].forEach(v=>tr.append(node('th','',v)));head.append(tr);table.append(head);const body=node('tbody');
 for(const i of indices){const p=model.points[i],row=node('tr'),name=node('td'),button=node('button','comparison-place',p.name);button.type='button';button.addEventListener('click',()=>choose(i,true,true));name.append(button);row.append(name);fields.forEach(([key])=>row.append(node('td','',p[key]?(key==='distance'&&p.distance_kind==='straight'?'直线 ':'')+p[key]:'—')));body.append(row);}
 table.dataset.columns=fields.length+1;
 table.append(body);$('point-comparison').replaceChildren(table);
}
function filter(){
 const indices=ordered(),visible=new Set(indices);
 buttons.forEach((button,i)=>{button.hidden=!visible.has(i);});indices.forEach(i=>$('places').append(buttons[i]));
 $('visible-count').textContent=indices.length+' / '+model.points.length;$('empty').hidden=!!indices.length;pointComparison(indices);syncMarkers();
}
model.points.forEach((point,index)=>{
 const button=node('button','place');button.type='button';button.setAttribute('aria-pressed','false');button.setAttribute('aria-label','查看 '+point.name);
 button.append(node('span','place-index',role(point)||String(index+1)));const content=node('span','place-text');content.append(node('strong','',point.name));
 if(point.address)content.append(node('span','place-address',point.address));
 const meta=[point.distance&&((point.distance_kind==='straight'?'直线 ':'')+point.distance),point.direction&&point.direction+'方向',point.rating&&'评分 '+point.rating,point.cost&&'参考 '+point.cost].filter(Boolean);
 if(meta.length)content.append(node('span','place-meta',meta.join(' · ')));else if(point.category)content.append(node('span','place-category',point.category.split(';')[0]));
 if(point.note)content.append(node('span','place-note',point.note));button.append(content,node('span','place-arrow','›'));button.addEventListener('click',()=>choose(index,true,true));$('places').append(button);buttons.push(button);
});
const groups=[...new Set(model.points.map(p=>p.group).filter(Boolean))];
if(groups.length>1){$('groups').hidden=false;['',...groups].forEach(value=>{const button=node('button','',value||'全部');button.type='button';button.setAttribute('aria-pressed',String(!value));button.addEventListener('click',()=>{group=value;[...$('groups').children].forEach(b=>b.setAttribute('aria-pressed',String(b===button)));filter();});$('groups').append(button);});}
if(model.center){$('explore-context').hidden=false;$('explore-context').textContent=model.center.name+(model.radius_m?' · 周边 '+(model.radius_m>=1000?model.radius_m/1000+' km':model.radius_m+' m'):'');}
if(model.weather&&(hasValue(model.weather.summary)||(model.weather.details||[]).some(row=>hasValue(row.value)))){$('weather').hidden=false;$('weather-title').textContent=model.weather.title+(hasValue(model.weather.summary)?' · '+model.weather.summary:'');$('weather-body').append(node('p','',model.weather.summary||''),facts((model.weather.details||[]).map(r=>[r.label,r.value])));}
function syncMarkers(){
 visibleIndices=new Set(ordered());
 if(panel==='itinerary'&&model.days[activeDay])visibleIndices=new Set(model.days[activeDay].stops.map(s=>pointsById.get(s.point_id)?.index).filter(i=>i!==undefined));
 if(panel==='routes'){const route=model.routes[activeRoute];if(route?.origin_id&&route?.destination_id)visibleIndices=new Set([pointsById.get(route.origin_id)?.index,pointsById.get(route.destination_id)?.index].filter(i=>i!==undefined));}
 markers.forEach((marker,i)=>{marker.getContent().querySelector('span').textContent=markerLabel(model.points[i],i);visibleIndices.has(i)?marker.show():marker.hide();});
}
function fit(){if(!map)return;const overlays=[...markers.filter((_,i)=>visibleIndices.has(i)),...lines,...((positionOnly||scene==='explore')?contextOverlays:[])];if(overlays.length)map.setFitView(overlays,false,innerWidth<=620?[88,56,88,56]:[72,72,88,72],16);}
function showPanel(name){
 panel=name;for(const [key,id] of Object.entries({places:'place-panel',routes:'route-panel',itinerary:'itinerary-panel',detail:'point-detail'}))$(id).hidden=name!==key;
 for(const key of ['places','routes','itinerary'])$(key+'-tab').setAttribute('aria-pressed',String(name===key||(name==='detail'&&key==='places')));
 $('selection').hidden=name==='routes'||name==='itinerary'||scene==='place';syncMarkers();
 updateAmapLink();
}
function drawRoutes(routes){
 if(!map)return;if(lines.length)map.remove(lines);lines=[];
 for(const route of routes){const pieces=route.path_segments?.length?route.path_segments:[{mode:route.mode,path:route.path}];
  for(const piece of pieces){if(!piece.path?.length)continue;const reference=route.mode==='straight',color=routeColors[piece.mode]||routeColors[route.mode]||'#167565';
   lines.push(new AMap.Polyline({path:piece.path,strokeColor:'#fff',strokeWeight:8,strokeOpacity:.9,lineJoin:'round',zIndex:50}),
    new AMap.Polyline({path:piece.path,strokeColor:reference?'#7a8984':color,strokeWeight:4,strokeOpacity:.95,lineJoin:'round',strokeStyle:reference?'dashed':'solid',showDir:!reference,zIndex:51}));
  }
 }
 if(lines.length)map.add(lines);
}
function showRoute(index){
 activeRoute=index;routeButtons.forEach((button,i)=>button.setAttribute('aria-pressed',String(i===index)));const route=model.routes[index];if(!route)return;
 const start=pointsById.get(route.origin_id)?.point,end=pointsById.get(route.destination_id)?.point;
 $('route-endpoints').textContent=start&&end?start.name+' → '+end.name:'';$('route-endpoints').hidden=!(start&&end);
 $('route-title').textContent=route.name+' · 方案详情';$('route-note').textContent=route.note||'';$('route-note').hidden=!route.note;
 $('route-primary').replaceChildren();
 for(const [key,label] of [['duration','预计用时'],['distance',route.mode==='straight'?'直线距离':'路线距离']]){if(hasValue(route[key])){const value=node('div','route-primary-item');value.dataset.metric=key;value.append(node('span','',label),node('strong','',route[key]));$('route-primary').append(value);}}
 $('route-primary').hidden=!$('route-primary').children.length;
 const metrics=[route.fare&&'费用 '+route.fare,route.walking_distance&&'步行 '+route.walking_distance].filter(Boolean);$('route-metrics').textContent=metrics.join(' · ');$('route-metrics').hidden=!metrics.length;
 $('route-steps').replaceChildren();for(const step of route.steps||[]){const item=node('li','route-step');item.append(node('strong','',step.line||step.mode||'行程'));const stations=[step.from,step.to].filter(Boolean).join(' → ');if(stations)item.append(node('span','step-stations',stations));if(step.instruction)item.append(node('span','step-instruction',step.instruction));const info=[step.distance,step.duration].filter(Boolean).join(' · ');if(info)item.append(node('span','step-metrics',info));$('route-steps').append(item);}
 $('route-steps').hidden=!(route.steps||[]).length;$('route-steps-panel').hidden=!(route.steps||[]).length;$('route-steps-panel').open=false;$('route-steps-title').textContent=(nativeMode(route)==='bus'?'换乘详情':'分段路线')+' · '+(route.steps||[]).length+' 段';$('route-geometry').textContent=route.geometry_status==='partial'?'地图仅显示已有真实轨迹的路段，缺失路段不连线。':route.path?.length||route.path_segments?.some(part=>part.path?.length)?(route.mode==='straight'?'地图显示直线参考距离':'地图显示所选方案路线'):'地图显示地点位置';
 $('selection').hidden=true;drawRoutes([route]);syncMarkers();fit();updateAmapLink();
}
const destinations=[...new Set(model.routes.map(r=>r.destination_id||''))];
if(destinations.length>1){$('destination-filter').hidden=false;destinations.forEach(id=>{const option=node('option','',pointsById.get(id)?.point.name||'未指定目的地');option.value=id;$('destination-select').append(option);});destination=model.routes[activeRoute]?.destination_id||destinations[0];$('destination-select').value=destination;}
function filterRoutes(preferred){
 const available=[];model.routes.forEach((route,i)=>{const show=destinations.length<2||(route.destination_id||'')===destination;routeButtons[i].hidden=!show;if(show)available.push(i);});
 available.forEach((i,rank)=>{routeButtons[i].querySelector('.route-rank').textContent=rank+1;});
 const requested=model.preferred_mode,found=requested&&available.some(i=>model.routes[i].mode===requested),names={transit:'公交',driving:'驾车',walking:'步行',cycling:'骑行'};
 $('route-order').textContent=found?'优先查看'+names[requested]+'，其余按预计用时排序':'按预计用时从短到长，点击查看其他方案';
 routeNotice(requested&&!found&&!model.route_notice?.includes('现有方案')?'当前目的地未取得可展示的'+names[requested]+'方案，已按预计用时展示现有方案。':'');
 showRoute(available.includes(preferred)?preferred:available[0]??0);
}
function routeHeading(route){
 const paths={
  driving:'M5 16V9l2-5h10l2 5v7H5Zm0-7h14M7 16v3m10-3v3M8 12h1m6 0h1',
  transit:'M6 17V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v12H6Zm0-8h12M8 13h1m6 0h1M9 17l-2 4m8-4 2 4',
  walking:'M13 5a2 2 0 1 0 0-4 2 2 0 0 0 0 4Zm-2 3 4 3 4 1M6 12l3-4h3l-2 7-4 6m4-6 4 2 2 5',
  cycling:'M7 16a4 4 0 1 0-8 0 4 4 0 0 0 8 0Zm17 0a4 4 0 1 0-8 0 4 4 0 0 0 8 0ZM4 16l5-9 8 9H4Zm5-9h8l3 9M7 4h4m4 0h3l2 5',
  straight:'M4 18 18 4M4 12v6h6m2-14h6v6'
 };
 const heading=node('strong'),icon=document.createElementNS('http://www.w3.org/2000/svg','svg'),path=document.createElementNS('http://www.w3.org/2000/svg','path');
 icon.setAttribute('viewBox','-2 0 28 24');icon.setAttribute('class','route-mode-icon');icon.setAttribute('aria-hidden','true');path.setAttribute('d',paths[route.mode]||paths.straight);icon.append(path);heading.append(icon,document.createTextNode(route.name));return heading;
}
model.routes.forEach((route,index)=>{const button=node('button','route-option');button.type='button';button.dataset.routeId=route.id;button.dataset.mode=route.mode;button.style.setProperty('--route-color',routeColors[route.mode]||'#167565');const values=node('span','route-values');values.append(routeHeading(route),node('span','',[route.duration||'用时未返回',route.distance].filter(Boolean).join(' · ')));button.append(node('span','route-rank',index+1),values,node('span','route-chevron','›'));button.title=route.note||route.name;button.setAttribute('aria-label',[route.name,route.duration,route.distance].filter(Boolean).join('，'));button.setAttribute('aria-pressed',String(index===0));button.addEventListener('click',()=>showRoute(index));$('routes').append(button);routeButtons.push(button);});
function routesForDay(day){const pairs=new Set(day.stops.slice(0,-1).map((s,i)=>s.point_id+'|'+day.stops[i+1].point_id));return model.routes.filter(r=>r.group===day.id||(!r.group&&pairs.has(r.origin_id+'|'+r.destination_id)));}
function showDay(index){
 activeDay=index;const day=model.days[index];if(!day)return;[...$('day-tabs').children].forEach((button,i)=>button.setAttribute('aria-pressed',String(i===index)));
 $('day-summary').replaceChildren(node('strong','',day.date||day.label));if(day.summary)$('day-summary').append(node('p','',day.summary));
 const totals=[day.distance,day.duration,day.cost].filter(Boolean);if(totals.length)$('day-summary').append(node('p','day-totals',totals.join(' · ')));
 $('day-stops').replaceChildren();day.stops.forEach((stop,i)=>{const record=pointsById.get(stop.point_id);if(!record)return;const item=node('li','day-stop'),button=node('button','stop-button');button.type='button';button.append(node('span','stop-time',stop.time||'第 '+(i+1)+' 站'),node('strong','',record.point.name));if(stop.duration)button.append(node('span','stop-duration',stop.duration));button.addEventListener('click',()=>choose(record.index,true,true));item.append(button);if(stop.note)item.append(node('p','stop-note',stop.note));
  const next=day.stops[i+1];if(next){for(const route of routesForDay(day).filter(r=>r.origin_id===stop.point_id&&r.destination_id===next.point_id)){const leg=node('button','leg-button',[route.name,route.distance,route.duration].filter(Boolean).join(' · ')+' ›');leg.type='button';leg.addEventListener('click',()=>{destination=route.destination_id||'';$('destination-select').value=destination;showPanel('routes');filterRoutes(model.routes.indexOf(route));});item.append(leg);}}
  $('day-stops').append(item);
 });
 if(panel==='itinerary'){syncMarkers();drawRoutes(routesForDay(day));fit();}updateAmapLink();
}
model.days.forEach((day,index)=>{const button=node('button','',day.label);button.type='button';button.setAttribute('aria-pressed',String(index===0));button.addEventListener('click',()=>showDay(index));$('day-tabs').append(button);});
$('panel-tabs').hidden=!model.routes.length&&!model.days.length;$('routes-tab').hidden=!model.routes.length;$('itinerary-tab').hidden=!model.days.length;
$('routes-tab').textContent='出行对比 · '+model.routes.length;
$('explore-controls').hidden=model.points.length<2;
$('compare-toggle').hidden=!model.points.some(point=>['distance','rating','cost','travel_time'].some(key=>hasValue(point[key])));
for(const [value,key] of [['distance','distance_m'],['rating','rating']]){const available=model.points.some(point=>Number.isFinite(Number.parseFloat(point[key])));const option=$('sort').querySelector('option[value="'+value+'"]');option.hidden=!available;option.disabled=!available;}
$('routes-tab').addEventListener('click',()=>{showPanel('routes');filterRoutes(activeRoute);});
$('places-tab').addEventListener('click',()=>{showPanel('places');drawRoutes([]);fit();});
$('itinerary-tab').addEventListener('click',()=>{showPanel('itinerary');showDay(activeDay);});
$('detail-back').addEventListener('click',()=>{if(scene==='itinerary'){showPanel('itinerary');showDay(activeDay);}else showPanel('places');});
$('destination-select').addEventListener('change',()=>{destination=$('destination-select').value;filterRoutes();});
$('compare-toggle').addEventListener('click',()=>{comparison=!comparison;$('compare-toggle').setAttribute('aria-pressed',String(comparison));$('places').hidden=comparison;$('point-comparison').hidden=!comparison;});
$('search').addEventListener('input',filter);$('sort').addEventListener('change',filter);
function unavailable(message){$('map-placeholder').hidden=false;$('map-status').textContent='地图暂时未能展开';$('map-help').textContent=message;$('retry').hidden=false;$('large-map-error').hidden=!$('map-dialog').open;}
async function load(){
 const current=++generation;$('retry').hidden=true;$('map-status').textContent='正在展开地图';if(!data.key){unavailable('地图服务尚未配置。地点信息仍可查看，也可以在高德中打开。');return;}let timer;
 try{
  const sdk=(async()=>{if(!window.AMapLoader)await new Promise((resolve,reject)=>{const script=node('script');script.src='https://webapi.amap.com/loader.js';script.onload=resolve;script.onerror=reject;document.head.append(script);});if(data.jsCode)window._AMapSecurityConfig={securityJsCode:data.jsCode};return window.AMapLoader.load({key:data.key,version:'2.0',plugins:['AMap.Scale']});})();
  const AMap=await Promise.race([sdk,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('地图加载超时')),18000);})]);if(current!==generation)return;
  // The SDK exposes a scroll-sensor implementation alongside its iframe
  // size monitor. Use that native implementation in our opaque-origin
  // exhibit: about:blank child frames cannot share its sandboxed origin.
  // This also keeps SDK cleanup functional without granting same-origin.
  const dom=AMap.DomUtil;
  if(dom&&typeof dom.watchSize2==='function')dom.watchSize=dom.watchSize2;
  if(map){try{map.destroy();}catch(error){if(error.name!=='SecurityError')throw error;}}
  // Some SDK versions throw while clearing an iframe resize listener in an
  // opaque origin. Replace the entire old container even after that cleanup
  // error, so a resize never leaves a half-destroyed map or stale dimensions.
  const surface=node('div');surface.id='map';surface.setAttribute('role','region');surface.setAttribute('aria-label','高德交互地图');$('map').replaceWith(surface);
  // The SDK's iframe-based resize monitor cannot access its child window in
  // an opaque-origin sandbox. Our debounced window handler recreates the map
  // after layout changes without granting the exhibit same-origin access.
  lines=[];contextOverlays=[];map=new AMap.Map('map',{zoom:13,center:model.center?.location||model.points[selected].location,viewMode:'2D',resizeEnable:false,mapStyle:'amap://styles/normal'});map.addControl(new AMap.Scale({position:'LB'}));
  markers=model.points.map((point,index)=>{const pin=node('div','map-pin');pin.append(node('span','',markerLabel(point,index)));let content=pin;if(positionOnly){content=node('div','target-marker');content.append(pin,node('span','target-label',point.name));}const marker=new AMap.Marker({position:point.location,content,offset:new AMap.Pixel(-14,-30),title:point.name});marker.on('click',()=>choose(index,true,true));return marker;});map.add(markers);
  if(reference&&positionOnly){const pin=node('div','reference-marker');pin.append(node('i','reference-dot'),node('span','reference-label',reference.name));contextOverlays.push(new AMap.Marker({position:reference.location,content:pin,title:reference.name,offset:new AMap.Pixel(-9,-9),zIndex:180}));}
  if(model.center){if(!reference||model.center.location.some((n,i)=>Math.abs(n-reference.location[i])>0.00001)){const pin=node('div','center-pin','◎');const marker=new AMap.Marker({position:model.center.location,content:pin,title:model.center.name,offset:new AMap.Pixel(-12,-12)});contextOverlays.push(marker);}if(model.radius_m)contextOverlays.push(new AMap.Circle({center:model.center.location,radius:model.radius_m,strokeColor:'#167565',strokeWeight:1,strokeOpacity:.6,fillColor:'#83bba5',fillOpacity:.12}));}
  if(contextOverlays.length)map.add(contextOverlays);
  $('map-placeholder').hidden=true;$('large-map-error').hidden=true;$('fit').disabled=false;choose(selected,false);filter();
  if(panel==='routes')showRoute(activeRoute);else if(panel==='itinerary')showDay(activeDay);fit();
  map.on('error',()=>{if(current===generation)unavailable('地图服务未能完成加载。地点与出行信息仍可查看。');});
 }catch{if(current===generation)unavailable('请检查网络或地图服务配置。地点与出行信息仍可查看。');}finally{clearTimeout(timer);}
}
function parentExpand(view,extra={}){if(!document.body.classList.contains('embedded')||parent===window||mediaView)return false;parent.postMessage({type:'dafeiyu-artifact-expand',view,point:model.points[selected].id,route:model.routes[activeRoute]?.id,day:model.days[activeDay]?.id,...extra},'*');return true;}
function openMap(){if(parentExpand('map')||$('map-dialog').open)return;$('large-map-title').textContent=data.title;$('map-dialog').showModal();$('large-map-stage').append($('map'));load();}
$('map-expand').addEventListener('click',openMap);$('map-close').addEventListener('click',()=>$('map-dialog').close());$('large-fit').addEventListener('click',fit);
$('map-dialog').addEventListener('close',()=>{document.querySelector('.map-panel').prepend($('map'));load();});
let mapPointer;
document.querySelector('.map-panel').addEventListener('pointerdown',event=>{mapPointer={x:event.clientX,y:event.clientY};});
document.querySelector('.map-panel').addEventListener('pointerup',event=>{if(mediaView||innerWidth>620||!document.body.classList.contains('embedded')||!mapPointer)return;const moved=Math.hypot(event.clientX-mapPointer.x,event.clientY-mapPointer.y);mapPointer=null;if(moved<6&&!event.target.closest('button,a,.map-tools,.selection,.amap-marker,.map-pin,.center-pin'))openMap();});
let photoPoint,photoIndex=0;
function renderPhoto(){const photos=photoPoint.photos;$('photo-large').src=photos[photoIndex];$('photo-large').alt=photoPoint.name+'的照片';$('photo-title').textContent=photoPoint.name;$('photo-count').textContent=photos.length>1?(photoIndex+1)+' / '+photos.length:'';$('photo-prev').hidden=photos.length<2;$('photo-next').hidden=photos.length<2;}
function openPhoto(point,index){if(parentExpand('photo',{point:point.id,photo:index,title:point.name}))return;photoPoint=point;photoIndex=index;renderPhoto();$('photo-dialog').showModal();}
function movePhoto(delta){photoIndex=(photoIndex+delta+photoPoint.photos.length)%photoPoint.photos.length;renderPhoto();}
$('photo-close').addEventListener('click',()=>$('photo-dialog').close());$('photo-prev').addEventListener('click',()=>movePhoto(-1));$('photo-next').addEventListener('click',()=>movePhoto(1));
$('photo-dialog').addEventListener('keydown',event=>{if(event.key==='ArrowLeft'){event.preventDefault();movePhoto(-1);}if(event.key==='ArrowRight'){event.preventDefault();movePhoto(1);}});
$('photo-dialog').addEventListener('close',()=>{if(mediaView==='photo')parent.postMessage({type:'dafeiyu-artifact-close'},'*');});
for(const id of ['photo-dialog','map-dialog'])$(id).addEventListener('click',event=>{if(event.target===$(id))$(id).close();});
$('fit').addEventListener('click',fit);$('retry').addEventListener('click',load);
let viewportWidth=innerWidth;
window.addEventListener('resize',()=>{const changed=Math.abs(innerWidth-viewportWidth)>1;viewportWidth=innerWidth;if(!changed)return;clearTimeout(resizeTimer);resizeTimer=setTimeout(()=>{if(map)load();},400);});
let heightTick;
function reportHeight(){if(!document.body.classList.contains('embedded')||innerWidth>620)return;cancelAnimationFrame(heightTick);heightTick=requestAnimationFrame(()=>parent.postMessage({type:'dafeiyu-artifact-height',height:Math.ceil(document.querySelector('.atlas').getBoundingClientRect().height)},'*'));}
new ResizeObserver(reportHeight).observe(document.querySelector('.atlas'));window.addEventListener('resize',reportHeight);reportHeight();
filter();choose(selected,false);detail(selected);
showPanel(scene==='place'?'detail':scene==='route'&&model.routes.length?'routes':scene==='itinerary'?'itinerary':'places');
if(panel==='routes')filterRoutes(activeRoute);if(panel==='itinerary')showDay(activeDay);
if(mediaView==='map'){document.body.classList.add('map-only');document.body.append(document.querySelector('.map-panel'));}
if(mediaView==='photo'){document.body.classList.add('photo-only');const point=model.points[selected];if(point.photos?.length)openPhoto(point,Math.min(point.photos.length-1,Math.max(0,Number(params.get('photo'))||0)));}else load();
})();
