'use strict';
(() => {
  const link=document.querySelector('#manager-credits'),overview=document.querySelector('#overview');if(!link||!overview)return;
  const names={cn:'国内版',global:'国际版',unknown:'未分类'};
  let timer=null,request=null,revision=0;
  const active=()=>!overview.hidden&&!document.hidden;
  const format=number=>new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2}).format(number);
  function draw(data){
    const states={loading:'',ready:'',partial:'部分',stale:'上次记录',error:'暂不可用',unconfigured:'未连接'};
    const details=[],spoken=[];
    for(const realm of ['cn','global','unknown']){
      const part=link.querySelector('[data-credit-realm="'+realm+'"]'),value=part.querySelector('strong'),label=part.querySelector('small');
      const item=data.realms?.[realm]||{status:data.status==='ready'?'loading':data.status,balance:null};
      const known=typeof item.balance==='number'&&Number.isFinite(item.balance);
      part.hidden=realm==='unknown'&&!item.accounts&&!item.missing_accounts;
      value.textContent=known?format(item.balance):'—';label.textContent=states[item.status]??'';label.hidden=!label.textContent;part.dataset.status=item.status;
      if(part.hidden)continue;
      const updated=item.updated_at?new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Taipei',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(item.updated_at*1000)):null;
      spoken.push(names[realm]+' '+(known?format(item.balance):'未知')+(states[item.status]?'，'+states[item.status]:''));
      details.push(names[realm]+'：'+(known?format(item.balance):'未知')+' 积分'+(updated?'；余额查询时间：'+updated:'')+(item.accounts?'；'+item.accounts+' 个账号':'')+(states[item.status]?'；'+states[item.status]:''));
    }
    link.title=details.concat(data.error||[],['点击打开 WorkBuddy Manager']).join('\n');
    link.setAttribute('aria-label','WorkBuddy Manager 积分，'+spoken.join('；'));link.dataset.status=data.status;
  }
  async function load(){
    clearTimeout(timer);if(!active()||request)return;
    const ticket=revision;
    request=(async()=>{let delay=60000;try{
      const response=await fetch('/api/manager/credits');if(!response.ok)throw Error('unavailable');
      const data=await response.json();if(ticket!==revision||!active())return;draw(data);
      if(data.refreshing)delay=1500;
    }catch{if(ticket===revision&&active())for(const part of link.querySelectorAll('.manager-credit-part:not([hidden])')){const label=part.querySelector('small');label.hidden=false;label.textContent=part.querySelector('strong').textContent==='—'?'暂不可用':'上次记录';part.dataset.status='stale';}}
    finally{request=null;if(ticket===revision&&active())timer=setTimeout(load,delay);}})();
    await request;
  }
  function sync(){link.hidden=overview.hidden;++revision;clearTimeout(timer);if(active()){if(request)request.finally(()=>{if(active())load();});else load();}}
  document.addEventListener('workbench:view',sync);document.addEventListener('visibilitychange',sync);
  document.querySelector('#refresh')?.addEventListener('click',()=>{if(active())load();});
  sync();
})();
