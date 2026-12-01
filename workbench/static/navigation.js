'use strict';
// Owns only navigation layout and local display preferences, never business state.
(() => {
  const body=document.body, sidebar=document.querySelector('#navigation'), main=document.querySelector('main');
  const toggle=document.querySelector('#menu-toggle'), close=document.querySelector('#nav-close'), handle=document.querySelector('#nav-resize');
  const mobile=matchMedia('(max-width:760px)'), key='dafeiyu.navigation.v1', defaultWidth=224, minimum=184;
  let preferredWidth=defaultWidth, collapsed=false, pointer=null;
  const sections={chat:['fish','bailong','daxiaojie','hakimi','inbox'],items:['items','timeline','inspection'],tasks:['work','auto'],records:['codex','claude','activity','runs'],overview:['overview']};
  const lastViews={chat:'fish',items:'items',tasks:'work',records:'codex',overview:'overview'};
  const sectionKey='dafeiyu.navigation.sections.v1';
  let historyView='codex';
  try{
    const saved=JSON.parse(sessionStorage.getItem(sectionKey)||'{}');
    if(saved.chat==='local-windows')saved.chat='daxiaojie';
    for(const [section,views] of Object.entries(sections))if(views.includes(saved[section]))lastViews[section]=saved[section];
    if(['codex','claude'].includes(saved.history))historyView=saved.history;
  }catch{}
  try {
    const saved=JSON.parse(localStorage.getItem(key)||'null');
    if (Number.isFinite(saved?.width)) preferredWidth=Math.max(minimum,Math.min(360,saved.width));
    collapsed=saved?.collapsed===true;
  } catch {}
  const chatNavigation=document.querySelector('#section-navigation'),chatConnector=document.createElement('span');
  chatConnector.className='chat-avatar-connector';chatConnector.hidden=true;chatConnector.setAttribute('aria-hidden','true');chatNavigation.append(chatConnector);
  let connectorFrame=null;
  function queueChatConnector(){if(connectorFrame!==null)return;connectorFrame=requestAnimationFrame(()=>{connectorFrame=null;positionChatConnector();});}
  function positionChatConnector(){
    const view=body.dataset.view,root=document.getElementById(view),tab=chatNavigation.querySelector('[data-section-nav=chat] .section-link[aria-current=page]');
    const frame=root&&[...root.querySelectorAll('.chat-conversation')].find(node=>node.getBoundingClientRect().width>0);
    if(!['fish','daxiaojie','hakimi','inbox'].includes(view)||!tab||!frame||document.documentElement.classList.contains('chat-focus')){chatConnector.hidden=true;return;}
    const nav=chatNavigation.getBoundingClientRect(),avatar=tab.getBoundingClientRect(),panel=frame.getBoundingClientRect(),height=panel.top-avatar.bottom;
    if(height<0){chatConnector.hidden=true;return;}
    chatConnector.dataset.agent=view;chatConnector.style.left=(avatar.left+avatar.width/2-nav.left-1)+'px';chatConnector.style.top=(avatar.bottom-nav.top)+'px';chatConnector.style.height=(height+1)+'px';chatConnector.hidden=false;
  }
  const maximum=()=>Math.max(minimum,Math.min(360,innerWidth-440));
  const width=()=>Math.round(Math.max(minimum,Math.min(maximum(),preferredWidth)));
  function syncChatColumns(){
    const style=getComputedStyle(main),available=main.clientWidth-parseFloat(style.paddingLeft)-parseFloat(style.paddingRight);
    const wide=available>=780;
    if(body.classList.contains('chat-side-rails')!==wide){body.classList.toggle('chat-side-rails',wide);document.dispatchEvent(new CustomEvent('workbench:chat-layout'));}
    queueChatConnector();
  }
  function save(){try{localStorage.setItem(key,JSON.stringify({width:preferredWidth,collapsed}));}catch{}}
  function sync(view){
    const section=Object.keys(sections).find(key=>sections[key].includes(view));
    if(section)lastViews[section]=view;
    if(['codex','claude'].includes(view))historyView=view;
    try{sessionStorage.setItem(sectionKey,JSON.stringify({...lastViews,history:historyView}));}catch{}
    sidebar.querySelectorAll('.nav').forEach(node=>{
      if(node.dataset.section)node.dataset.view=lastViews[node.dataset.section];
      const active=node.dataset.section?node.dataset.section===section:node.dataset.view===view;
      node.classList.toggle('active',active);
      if(active)node.setAttribute('aria-current','page');else node.removeAttribute('aria-current');
    });
    const navigation=document.querySelector('#section-navigation');navigation.hidden=!section||section==='overview';
    navigation.querySelectorAll('[data-section-nav]').forEach(node=>node.hidden=node.dataset.sectionNav!==section);
    navigation.querySelector('[data-history-nav]').dataset.view=historyView;
    navigation.querySelectorAll('.section-link').forEach(node=>{
      const active=node.dataset.view===view||(node.hasAttribute('data-history-nav')&&['codex','claude'].includes(view));
      if(active)node.setAttribute('aria-current','page');else node.removeAttribute('aria-current');
    });
    document.querySelector('#history-source-label').hidden=!['codex','claude'].includes(view);
    window.WorkbenchChatFocus?.sync(section==='chat');
    document.querySelector('#history-source').value=historyView;
    const tools=document.querySelector('#nav-tools');
    tools.classList.toggle('active',view==='settings');if(view==='settings')tools.open=true;
  }
  document.querySelector('#history-source').addEventListener('change',event=>window.Workbench.show(event.target.value));
  function apply(){
    body.style.setProperty('--sidebar-width',width()+'px');
    body.classList.toggle('nav-collapsed',collapsed);
    const shown=mobile.matches?body.classList.contains('nav-open'):!collapsed;
    sidebar.inert=!shown;main.inert=mobile.matches&&shown;
    toggle.setAttribute('aria-expanded',String(shown));
    toggle.setAttribute('aria-label',shown?(mobile.matches?'关闭导航':'收起导航'):'打开导航');
    toggle.title=toggle.getAttribute('aria-label');
    close.setAttribute('aria-label',mobile.matches?'关闭导航':'收起导航');close.title=close.getAttribute('aria-label');
    handle.setAttribute('aria-valuemin',String(minimum));handle.setAttribute('aria-valuemax',String(maximum()));
    handle.setAttribute('aria-valuenow',String(width()));handle.setAttribute('aria-valuetext',width()+' 像素');
    handle.tabIndex=!mobile.matches&&!collapsed?0:-1;
    syncChatColumns();
  }
  function dismiss(restoreFocus=false){
    const wasOpen=body.classList.contains('nav-open');body.classList.remove('nav-open');apply();
    if(wasOpen&&restoreFocus)toggle.focus({preventScroll:true});
  }
  function open(){
    if(mobile.matches){body.classList.add('nav-open');apply();(sidebar.querySelector('.nav.active')||sidebar.querySelector('.brand')).focus();}
    else {collapsed=false;save();apply();}
  }
  function collapse(){
    if(mobile.matches){dismiss(true);return;}
    collapsed=true;save();apply();toggle.focus({preventScroll:true});
  }
  function stopDrag(event){
    if(pointer===null||event&&event.pointerId!==pointer)return;
    const id=pointer;pointer=null;body.classList.remove('nav-resizing');
    if(handle.hasPointerCapture(id))handle.releasePointerCapture(id);
    save();
  }
  handle.addEventListener('pointerdown',event=>{
    if(mobile.matches||collapsed||event.button!==0||!event.isPrimary)return;
    event.preventDefault();pointer=event.pointerId;handle.setPointerCapture(pointer);body.classList.add('nav-resizing');handle.focus({preventScroll:true});
  });
  handle.addEventListener('pointermove',event=>{
    if(event.pointerId!==pointer)return;
    preferredWidth=Math.max(minimum,Math.min(maximum(),event.clientX));apply();
  });
  for(const name of ['pointerup','pointercancel','lostpointercapture'])handle.addEventListener(name,stopDrag);
  handle.addEventListener('dblclick',()=>{preferredWidth=defaultWidth;save();apply();});
  handle.addEventListener('keydown',event=>{
    const values={ArrowLeft:width()-16,ArrowRight:width()+16,Home:minimum,End:maximum()};
    if(!(event.key in values))return;
    event.preventDefault();preferredWidth=Math.max(minimum,Math.min(maximum(),values[event.key]));save();apply();
  });
  mobile.addEventListener('change',()=>{stopDrag();dismiss();});
  window.addEventListener('resize',apply);window.addEventListener('blur',()=>stopDrag());
  window.addEventListener('storage',event=>{
    if(event.key!==key)return;
    try{const saved=JSON.parse(event.newValue||'null');preferredWidth=Number.isFinite(saved?.width)?Math.max(minimum,Math.min(360,saved.width)):defaultWidth;collapsed=saved?.collapsed===true;apply();}catch{}
  });
  // Full-screen chat: only the conversation plus the 小鱼/白龙/大小姐 switcher stay visible.
  const focusKey='dafeiyu.chat-focus.v1', focusButton=document.querySelector('#chat-focus-toggle');
  const focusSlot=document.querySelector('#chat-focus-slot'), slotHomes=new Map();
  // Native title timing is controlled by the browser; use one unclipped, fast hint instead.
  const hint=document.createElement('div');hint.id='chat-control-tooltip';hint.className='chat-control-tooltip';
  hint.setAttribute('role','tooltip');hint.hidden=true;body.append(hint);
  let hintAnchor=null,hintTimer=null;
  function hideHint(){
    clearTimeout(hintTimer);hintTimer=null;hint.hidden=true;
    if(hintAnchor){
      const descriptions=(hintAnchor.getAttribute('aria-describedby')||'').split(/\s+/).filter(id=>id&&id!==hint.id);
      if(descriptions.length)hintAnchor.setAttribute('aria-describedby',descriptions.join(' '));else hintAnchor.removeAttribute('aria-describedby');
    }
    hintAnchor=null;
  }
  function showHint(anchor,delay){
    if(anchor===hintAnchor)return;
    hideHint();if(!anchor.dataset.tooltip)return;hintAnchor=anchor;
    hintTimer=setTimeout(()=>{
      if(!anchor.isConnected||!anchor.getClientRects().length){hideHint();return;}
      hint.textContent=anchor.dataset.tooltip;hint.hidden=false;
      hint.style.left='8px';hint.style.top='8px';
      const r=anchor.getBoundingClientRect(),box=hint.getBoundingClientRect(),gap=8;
      const left=Math.max(gap,Math.min(innerWidth-box.width-gap,r.left+(r.width-box.width)/2));
      const top=r.bottom+gap+box.height<=innerHeight-gap?r.bottom+gap:Math.max(gap,r.top-box.height-gap);
      hint.style.left=left+'px';hint.style.top=top+'px';
      const descriptions=new Set((anchor.getAttribute('aria-describedby')||'').split(/\s+/).filter(Boolean));
      descriptions.add(hint.id);anchor.setAttribute('aria-describedby',[...descriptions].join(' '));
    },delay);
  }
  document.addEventListener('pointerover',event=>{
    if(event.pointerType==='touch')return;
    const anchor=event.target.closest('[data-tooltip]');if(anchor)showHint(anchor,100);
  });
  document.addEventListener('pointerout',event=>{
    if(hintAnchor&&hintAnchor.contains(event.target)&&!hintAnchor.contains(event.relatedTarget))hideHint();
  });
  document.addEventListener('focusin',event=>{
    const anchor=event.target.closest('[data-tooltip]');if(anchor?.matches(':focus-visible'))showHint(anchor,0);
  });
  document.addEventListener('focusout',event=>{if(event.target===hintAnchor)hideHint();});
  document.addEventListener('pointerdown',hideHint);
  document.addEventListener('keydown',event=>{if(event.key==='Escape')hideHint();});
  document.addEventListener('scroll',hideHint,true);window.addEventListener('resize',hideHint);window.addEventListener('blur',hideHint);
  // The compact chat header keeps the same controls in normal and full-screen layouts.
  function fillSlot(on){
    for(const [node,home] of slotHomes){if(home.parentNode)home.replaceWith(node);}
    slotHomes.clear();
    if(!on)return;
    for(const node of document.querySelectorAll('.view:not([hidden]) [data-focus-slot]')){
      if(node.parentElement?.closest('[hidden]'))continue;
      const home=document.createComment('focus-slot');node.before(home);slotHomes.set(node,home);focusSlot.append(node);
    }
  }
  let focusWanted=false, inChat=false;
  try{focusWanted=localStorage.getItem(focusKey)==='1';}catch{}
  function applyFocus(){
    hideHint();
    const on=focusWanted&&inChat;
    const logs=[...document.querySelectorAll('.view:not([hidden]) .chat-messages')].filter(log=>!log.closest('[hidden]'));
    const pinned=logs.filter(log=>log.scrollHeight-log.scrollTop-log.clientHeight<48);
    document.documentElement.classList.toggle('chat-focus',on);
    document.documentElement.classList.toggle('chat-compact',inChat);fillSlot(inChat);
    focusButton.hidden=!inChat;focusButton.setAttribute('aria-pressed',String(on));
    const focusLabel=on?'退出全屏':'进入全屏';
    focusButton.querySelector('[data-chat-focus-label]').textContent=focusLabel;
    focusButton.setAttribute('aria-label',focusLabel);focusButton.dataset.tooltip=on?focusLabel+'（Esc）':focusLabel;
    requestAnimationFrame(()=>pinned.forEach(log=>{log.scrollTop=log.scrollHeight;}));
  }
  function setFocus(value){
    focusWanted=value;try{localStorage.setItem(focusKey,value?'1':'0');}catch{}
    applyFocus();
  }
  focusButton.addEventListener('click',()=>setFocus(!(focusWanted&&inChat)));
  document.addEventListener('keydown',event=>{
    if(event.key!=='Escape'||event.isComposing||!document.documentElement.classList.contains('chat-focus'))return;
    if(document.querySelector('dialog[open]'))return;
    setFocus(false);focusButton.focus({preventScroll:true});
  });
  window.WorkbenchChatFocus={sync:chat=>{inChat=chat;applyFocus();},set:setFocus,refresh:applyFocus};
  window.WorkbenchNavigation={setAvailableAgents:ids=>{if(['bailong','daxiaojie','hakimi','inbox'].includes(lastViews.chat)&&!ids.includes(lastViews.chat)){lastViews.chat=ids.includes('daxiaojie')?'daxiaojie':'fish';const link=sidebar.querySelector('.nav[data-section=chat]');if(link)link.dataset.view=lastViews.chat;}},setLocalWindowsEnabled:enabled=>{if(!enabled&&lastViews.chat==='local-windows'){lastViews.chat='daxiaojie';const link=sidebar.querySelector('.nav[data-section=chat]');if(link)link.dataset.view='daxiaojie';}},mobile,dismiss,open,collapse,sync,toggle:()=>mobile.matches?(body.classList.contains('nav-open')?dismiss(true):open()):(collapsed?open():collapse())};
  apply();
  new ResizeObserver(syncChatColumns).observe(main);
  new ResizeObserver(queueChatConnector).observe(chatNavigation);
  document.addEventListener('workbench:view',queueChatConnector);
  document.addEventListener('workbench:agents',queueChatConnector);
  new MutationObserver(queueChatConnector).observe(document.documentElement,{attributes:true,attributeFilter:['class']});
})();
