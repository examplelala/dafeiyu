'use strict';
(()=>{
const config=JSON.parse(document.getElementById('location-config').textContent);
let loading,geolocation;
function limit(promise,ms,message){return new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error(message)),ms);promise.then(value=>{clearTimeout(timer);resolve(value);},error=>{clearTimeout(timer);reject(error);});});}
function sdk(){
 if(!loading)loading=limit((async()=>{
  if(!config.key)throw Error('高德坐标服务尚未配置');
  if(config.jsCode)window._AMapSecurityConfig={securityJsCode:config.jsCode};
  if(!window.AMapLoader)await new Promise((resolve,reject)=>{
   const script=document.createElement('script');script.src='https://webapi.amap.com/loader.js';
   script.onload=resolve;script.onerror=()=>reject(Error('高德坐标服务暂时无法连接'));document.head.append(script);
  });
  const AMap=await AMapLoader.load({key:config.key,version:'2.0',plugins:['AMap.Geolocation']});
  geolocation=new AMap.Geolocation({enableHighAccuracy:true,timeout:10000,maximumAge:0,convert:true,needAddress:false});
  return AMap;
 })(),15000,'高德坐标服务连接超时').catch(error=>{loading=null;throw error;});
 return loading;
}
function nativePosition(){
 return new Promise((resolve,reject)=>{
  if(!navigator.geolocation)return reject({code:2,message:'浏览器不支持定位'});
  navigator.geolocation.getCurrentPosition(resolve,reject,{enableHighAccuracy:true,timeout:10000,maximumAge:0});
 });
}
function acceptable(accuracy){return typeof accuracy==='number'&&Number.isFinite(accuracy)&&accuracy>0&&accuracy<=1000;}
async function convert(coords,token){
 const response=await fetch('/api/location/convert',{method:'POST',credentials:'same-origin',
  headers:{'Content-Type':'application/json','X-Reminder-Token':token},
  body:JSON.stringify({longitude:coords.longitude,latitude:coords.latitude})});
 const result=await response.json();
 if(!response.ok)throw Error(result.error||'浏览器已取得位置，但坐标转换未完成');
 if(result.coordinate_system!=='GCJ-02'||!Number.isFinite(result.longitude)||!Number.isFinite(result.latitude)||Math.abs(result.longitude)>180||Math.abs(result.latitude)>90)throw Error('高德未返回有效的转换坐标');
 return {latitude:result.latitude,longitude:result.longitude,accuracy_m:coords.accuracy};
}
function fallback(){
 return new Promise((resolve,reject)=>geolocation.getCurrentPosition((status,result)=>{
  if(status!=='complete')return reject(Error(result?.info==='PERMISSION_DENIED'?'定位权限被拒绝，请检查浏览器及系统的位置设置':'定位未成功，可能是定位服务不可达或超时；网站已允许也不保证能取得位置'));
  if(!acceptable(result.accuracy)||result.location_type==='ipcity')return reject(Error('目前只能定位到大致区域，精度不足以查询附近门店'));
  if(result.isConverted===false||result.isConverted===0)return reject(Error('定位坐标尚未转换，请稍后重新定位'));
  resolve({latitude:result.position.getLat(),longitude:result.position.getLng(),accuracy_m:result.accuracy});
 }));
}
window.addEventListener('message',async event=>{
 if(event.source!==parent||event.origin!==location.origin||event.data?.type!=='dafeiyu-location-request')return;
 const id=event.data.id,kind=event.data.device_kind==='computer'?'computer':'phone';
 const reply=value=>parent.postMessage({type:'dafeiyu-location-result',id,...value},location.origin);
 try{
  let native;
  try{native=await nativePosition();}catch(error){if(error.code===1)throw Error('请在浏览器和系统设置中允许精确定位');}
  let fix;
  if(native&&acceptable(native.coords.accuracy))fix=await limit(convert(native.coords,event.data.token),15000,'浏览器已取得位置，但坐标转换超时');
  else {await sdk();fix=await fallback();}
  reply({fix:{...fix,observed_at:new Date().toISOString(),coordinate_system:'GCJ-02',source:'amap-'+kind}});
 }catch(error){reply({error:error.message||'定位服务暂时不可用'});}
});
})();
