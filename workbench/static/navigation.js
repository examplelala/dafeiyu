'use strict';
// Owns only navigation layout and local display preferences, never business state.
(() => {
  const body=document.body, sidebar=document.querySelector('#navigation'), main=document.querySelector('main');
  const toggle=document.querySelector('#menu-toggle'), close=document.querySelector('#nav-close'), handle=document.querySelector('#nav-resize');
  const mobile=matchMedia('(max-width:760px)'), key='dafeiyu.navigation.v1', defaultWidth=224, minimum=184;
  let preferredWidth=defaultWidth, collapsed=false, pointer=null;
  const sections={chat:['fish','bailong','daxiaojie'],items:['items','timeline'],tasks:['work','auto'],records:['codex','claude','activity','runs'],overview:['overview']};
  const lastViews={chat:'fish',items:'items',tasks:'work',records:'codex',overview:'overview'};
  const sectionKey='dafeiyu.navigation.sections.v1';
  let historyView='codex';
  try{
    const saved=JSON.parse(sessionStorage.getItem(sectionKey)||'{}');
    for(const [section,views] of Object.entries(sections))if(views.includes(saved[section]))lastViews[section]=saved[section];
    if(['codex','claude'].includes(saved.history))historyView=saved.history;
  }catch{}
  try {
    const saved=JSON.parse(localStorage.getItem(key)||'null');
    if (Number.isFinite(saved?.width)) preferredWidth=Math.max(minimum,Math.min(360,saved.width));
    collapsed=saved?.collapsed===true;
  } catch {}
  const maximum=()=>Math.max(minimum,Math.min(360,innerWidth-440));
  const width=()=>Math.round(Math.max(minimum,Math.min(maximum(),preferredWidth)));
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
  window.WorkbenchNavigation={mobile,dismiss,open,collapse,sync,toggle:()=>mobile.matches?(body.classList.contains('nav-open')?dismiss(true):open()):(collapsed?open():collapse())};
  apply();
})();
