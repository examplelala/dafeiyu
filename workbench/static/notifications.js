'use strict';
(() => {
  const toggle=document.querySelector('#notifications-toggle'),panel=document.querySelector('#notifications-panel');
  if(!toggle||!panel)return;
  const list=document.querySelector('#notifications-list');
  let revision=0;
  const node=(tag,text)=>{const value=document.createElement(tag);value.textContent=text;return value;};
  function close(focus=false){revision++;panel.hidden=true;toggle.setAttribute('aria-expanded','false');if(focus)toggle.focus();}
  function destination(item){
    const target=item.destination||{};
    if(/^[a-f0-9]{32}$/.test(target.window_id||''))return '/?view=local-windows&window='+target.window_id;
    if(/^(work|auto):[A-Za-z0-9_-]{1,100}$/.test(target.run_id||''))return '/?view=activity&execution='+encodeURIComponent(target.run_id);
    return '';
  }
  async function open(){
    panel.hidden=false;toggle.setAttribute('aria-expanded','true');
    const current=++revision;list.replaceChildren(node('p','正在读取通知…'));
    try{
      const response=await fetch('/api/notifications',{cache:'no-store'});
      if(!response.ok)throw Error(response.status===401?'请重新登录后查看通知。':'通知暂时无法读取，请稍后重试。');
      const data=await response.json();if(current!==revision||panel.hidden)return;
      const items=data.notifications||[];list.replaceChildren();
      if(!items.length)list.append(node('p','暂无通知。'));
      for(const item of items){
        const article=node('article','');article.className='notification-item';
        article.append(node('h3',item.title||'通知'),node('p',item.text||''));
        const labels={sent:'已发送',stored:'可查看',accepted:'已接收',pending:'待发送',retry:'待重试',unknown:'待核对',failed:'发送失败',quiet:'已静默',cancelled:'已取消',expired:'已过期'};
        const channels={feishu:'飞书',desktop:'桌面',web:'网页'};
        const states=(item.deliveries||[]).map(value=>(channels[value.channel]||value.channel)+'：'+(labels[value.status]||value.status)).join(' · ');
        const time=new Date(item.created_at);
        article.append(node('small',(Number.isNaN(time.getTime())?'':time.toLocaleString('zh-CN',{timeZone:'Asia/Taipei',hour12:false}))+(states?'\n'+states:'')));
        const url=destination(item);
        if(url){const button=node('button','查看详情');button.className='button secondary compact';button.type='button';button.addEventListener('click',()=>{close();window.Workbench?.openLink(url);});article.append(button);}
        list.append(article);
      }
    }catch(error){if(current===revision&&!panel.hidden)list.replaceChildren(node('p',error.message));}
  }
  toggle.addEventListener('click',()=>panel.hidden?open():close());
  document.querySelector('#notifications-close').addEventListener('click',()=>close(true));
  document.querySelector('#notifications-history').addEventListener('click',()=>{close();window.Workbench.show('activity');});
  document.addEventListener('pointerdown',event=>{if(!panel.hidden&&!event.target.closest('.notification-wrapper'))close();});
  document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!panel.hidden){event.preventDefault();close(true);}});
  document.addEventListener('workbench:view',()=>close());
})();
