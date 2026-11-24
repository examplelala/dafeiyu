'use strict';
// Reading is the default; provenance and execution evidence are available on demand.
(() => {
  const environmentNames = {wsl:'WSL',windows:'Windows',local:'其他本地环境'};
  const sourceNames = {ready:'已接入',missing:'暂不可访问',partial:'部分可读',error:'读取失败'};
  const validTime = value => value && !Number.isNaN(new Date(value).getTime());
  const labelTime = value => validTime(value) ? new Intl.DateTimeFormat('zh-CN', {
    timeZone:'Asia/Taipei',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false
  }).format(new Date(value)) : '时间未记录';
  const dayKey = value => validTime(value) ? new Intl.DateTimeFormat('en-CA', {
    timeZone:'Asia/Taipei',year:'numeric',month:'2-digit',day:'2-digit'
  }).format(new Date(value)) : '';
  const tag = (text, extra='') => `<span class="history-tag ${extra}">${escapeHTML(text)}</span>`;
  const excerpt = (text, length=100) => String(text || '').replace(/```[\s\S]*?```/g,'〔代码〕').replace(/[#*`>]/g,'').replace(/\s+/g,' ').trim().slice(0,length);
  async function get(url, signal) {
    const response = await fetch(url,{signal});
    let body;
    try { body = await response.json(); } catch { throw Error('服务暂时无法读取，请稍后重试。'); }
    if (!response.ok) throw Error(body.error || '读取失败');
    return body;
  }
  function formatted(text,visuals=false) {
    if(window.ChatMarkdown)return ChatMarkdown.render(text,{className:'history-message-body markdown-body',complete:true,visuals});
    const body = document.createElement('div'); body.className = 'history-message-body markdown-body';
    if (!window.marked || !window.DOMPurify) { body.textContent = text; return body; }
    body.append(DOMPurify.sanitize(marked.parse(text,{gfm:true,breaks:true}),{
      RETURN_DOM_FRAGMENT:true,
      ALLOWED_TAGS:['p','br','strong','em','del','code','pre','blockquote','ul','ol','li','h1','h2','h3','h4','h5','h6','hr','a','table','thead','tbody','tr','th','td'],
      ALLOWED_ATTR:['href','title','start'],ALLOW_DATA_ATTR:false,ALLOW_ARIA_ATTR:false
    }));
    body.querySelectorAll('a').forEach(link => {
      try {
        const url = new URL(link.getAttribute('href'), location.href);
        if (!['http:','https:'].includes(url.protocol)) throw Error();
        link.target = '_blank'; link.rel = 'noopener noreferrer';
      } catch { link.removeAttribute('href'); }
    });
    window.ChatArtifacts?.enhance(body);
    return body;
  }

  for (const root of document.querySelectorAll('[data-history-module]')) {
    const module = root.dataset.historyModule, name = module === 'codex' ? 'Codex' : 'Claude';
    const $ = selector => root.querySelector(selector);
    root.innerHTML = `
      <section class="panel history-panel" aria-label="${name} 聊天记录">
        <form class="history-toolbar" role="search">
          <div class="history-search-row">
            <label class="history-search">${icon('search')}<input name="q" type="search" maxlength="200" aria-label="搜索 ${name} 对话" placeholder="搜索对话…" autocomplete="off"></label>
            <button class="history-filter-toggle" type="button" aria-expanded="false" aria-controls="history-filters-${module}">${icon('settings')}<span>筛选</span></button>
            <button class="history-refresh" type="button" aria-label="刷新记录" title="刷新记录">${icon('refresh')}</button>
          </div>
          <div class="history-filters" id="history-filters-${module}" hidden>
            <label>环境<select name="environment" aria-label="运行环境"><option value="all">全部环境</option></select></label>
            <label>角色<select name="actor" aria-label="对话角色"><option value="all">全部角色</option></select></label>
            <label>项目<select name="project" aria-label="所属项目"><option value="all">全部项目</option></select></label>
            <button class="text-button history-clear" type="button">清除筛选</button>
          </div>
        </form>
        <div class="history-utility"><span class="history-status" role="status" aria-live="polite">正在读取…</span>
          <details class="history-sources"><summary>记录来源</summary><div class="history-source-list"></div></details>
        </div>
        <div class="history-layout">
          <aside class="history-session-pane" aria-label="${name} 会话列表">
            <div class="history-session-count"></div><div class="history-session-list"></div>
            <nav class="history-pagination" aria-label="会话分页"><span class="history-page-range"></span><div>
              <button class="history-page-prev" type="button">上一页</button><span class="history-page-number" aria-live="polite"></span><button class="history-page-next" type="button">下一页</button>
            </div></nav>
          </aside>
          <section class="history-reader" aria-label="会话正文"><div class="history-reader-empty"><span aria-hidden="true">↗</span><b>打开一段对话</b><p>从会话列表开始，接着上次的讨论往下读。</p></div></section>
        </div>
      </section>`;
    let data = null, sessions = [], selected = '', detail = null, revision = 0, detailRevision = 0;
    let listController = null, detailController = null, timer = null, olderOffset = 0, loading = false, transcript = [];
    let selectedCount = null;
    let pageIndex = 0, pageSize = 5, resizeTimer = null;
    const expandedBodies = new Set(), openProcesses = new Set(), openTools = new Set();
    const form = $('.history-toolbar'), fields = form.elements, endpoint = '/api/history/' + module + '/sessions';
    function options(select, values, first, labels={}) {
      const current = select.value;
      const markup = `<option value="all">${first}</option>` + values.map(v => `<option value="${escapeHTML(v)}">${escapeHTML(labels[v] || v)}</option>`).join('');
      if (select.innerHTML !== markup) { select.innerHTML = markup; select.value = values.includes(current) ? current : 'all'; }
    }
    function filterState() {
      const count = [fields.environment,fields.actor,fields.project].filter(field => field.value !== 'all').length;
      $('.history-filter-toggle span').textContent = count ? `筛选 · ${count}` : '筛选';
      $('.history-filter-toggle').classList.toggle('has-filters',count > 0);
    }
    function renderList() {
      $('.history-session-count').innerHTML = `<span>最近会话</span><b>${data.total}</b>`;
      const today = dayKey(new Date());
      $('.history-session-list').innerHTML = sessions.length ? sessions.map(row => {
        const time = validTime(row.updated_at) ? dayKey(row.updated_at) === today ? new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Taipei',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(row.updated_at)) : labelTime(row.updated_at) : '';
        const preview = excerpt(row.snippet || row.preview);
        return `<button type="button" class="history-session ${row.id === selected ? 'selected' : ''}" data-session="${row.id}" aria-pressed="${row.id === selected}">
          <span class="history-session-top"><span class="history-session-title" title="${escapeHTML(row.title)}">${escapeHTML(row.title)}</span><time>${escapeHTML(time)}</time></span>
          <span class="history-snippet">${escapeHTML(preview)}</span>
          <span class="history-session-meta"><span>${escapeHTML(row.actors.join(' / '))}</span><span class="history-session-project" title="${escapeHTML(row.cwd)}">${escapeHTML(row.project)}</span><span class="history-session-environment">${escapeHTML(row.environments.map(v=>environmentNames[v] || v).join(' / '))}</span></span>
        </button>`;
      }).join('') : `<div class="history-list-empty">${data.indexing ? '正在整理会话…' : fields.q.value || fields.environment.value !== 'all' || fields.actor.value !== 'all' || fields.project.value !== 'all' ? '没有匹配的对话，换个词或清除筛选试试。' : '暂未找到会话，可在“记录来源”查看接入情况。'}</div>`;
      $('.history-page-range').textContent = data.total ? `${pageIndex*pageSize+1}–${pageIndex*pageSize+sessions.length} / ${data.total} 条 · 每页 ${pageSize} 条` : '共 0 条';
      $('.history-page-number').textContent = `${pageIndex+1} / ${Math.max(1,Math.ceil(data.total/pageSize))}`;
      fitVisibleRows();
      pagingState();
    }
    function capacity() {
      const list = $('.history-session-list');
      if (!list.clientHeight) return pageSize;
      const rowHeight = parseFloat(getComputedStyle(list).getPropertyValue('--history-row-height')) || 124;
      return Math.max(1,Math.min(100,Math.floor(list.clientHeight/rowHeight)));
    }
    function fitVisibleRows() {
      if (root.hidden || root.classList.contains('history-reading')) return;
      const count = capacity();
      // A resize can precede the replacement response; keep whole rows visible meanwhile.
      $('.history-session-list').querySelectorAll('.history-session').forEach((row,index)=>row.hidden=index>=count);
    }
    function pagingState() {
      $('.history-page-prev').disabled = loading || !data || pageIndex === 0;
      $('.history-page-next').disabled = loading || !data || (pageIndex+1)*pageSize >= data.total;
    }
    function renderStatus() {
      const status = $('.history-status');
      status.textContent = data.error || (data.indexing ? '正在整理新记录…' : '更新于 ' + labelTime(data.updated_at));
      status.classList.toggle('history-status-error',Boolean(data.error));
      $('.history-source-list').innerHTML = `<p>${escapeHTML(data.coverage_note)}</p>` + data.sources.map(source => `
        <div class="history-source"><div>${tag(environmentNames[source.environment] || source.environment,'environment')}<b>${escapeHTML(source.label)}</b><span class="${source.state === 'ready' ? '' : 'history-source-issue'}">${escapeHTML(sourceNames[source.state] || source.state)} · ${source.files} 个文件</span></div>
        <code>${escapeHTML(source.path)}</code>${source.message ? `<p>${escapeHTML(source.message)}</p>` : ''}</div>`).join('');
    }
    async function load(force=false, targetPage=null) {
      const size = capacity(), requestedPage = targetPage ?? Math.floor(pageIndex*pageSize/size);
      listController?.abort(); listController = new AbortController(); const request = ++revision;
      loading = true; $('.history-refresh').disabled = true; pagingState();
      const params = new URLSearchParams({q:fields.q.value.trim(),environment:fields.environment.value,actor:fields.actor.value,project:fields.project.value,limit:String(size),offset:String(requestedPage*size)});
      if (force) params.set('refresh','1');
      try {
        const result = await get(endpoint + '?' + params,listController.signal);
        if (request !== revision) return;
        data = result;
        pageSize = size;
        const lastPage = Math.max(0,Math.ceil(data.total/pageSize)-1);
        if (requestedPage > lastPage) return load(false,lastPage);
        pageIndex = requestedPage; sessions = result.sessions;
        const environments = [...new Set([...data.sources.map(source=>source.environment),...sessions.flatMap(row=>row.environments)])].sort();
        options(fields.environment,environments,'全部环境',environmentNames);
        options(fields.actor,data.actors,'全部角色'); options(fields.project,data.projects,'全部项目');
        renderStatus(); renderList(); filterState();
        $('.history-session-list').scrollTop = 0;
        const url = new URL(location.href), wanted = url.searchParams.get('conversation');
        const reading = url.searchParams.get('view') === module && Boolean(wanted);
        root.classList.toggle('history-reading',reading);
        if (reading && wanted !== selected) await open(wanted,false);
        else if (selected && detail) {
          const current = sessions.find(row=>row.id === selected);
          const update = $('.history-new-messages');
          if (update && current && selectedCount !== null && current.message_count !== selectedCount) update.hidden = false;
        }
      } catch (error) {
        if (request !== revision || error.name === 'AbortError') return;
        $('.history-status').textContent = '读取失败，点击刷新重试';
        $('.history-status').title = error.message;
        $('.history-status').classList.add('history-status-error');
      } finally {
        if (request === revision) { loading = false; $('.history-refresh').disabled = false; pagingState(); }
      }
    }
    function rememberToggle(node, set, key) {
      node.open = set.has(key);
      node.addEventListener('toggle',()=>node.open ? set.add(key) : set.delete(key));
    }
    function messageNode(row, isQuestion=false) {
      const article = document.createElement('article'); article.className = 'history-message ' + row.role;
      article.dataset.event = row.event_id;
      const head = document.createElement('div'); head.className = 'history-message-head';
      const who = document.createElement('b'), when = document.createElement('time');
      who.textContent = isQuestion ? '你' : detail.actors.join(' / ');
      when.textContent = labelTime(row.at);
      head.append(who,when); article.append(head);
      let body;
      if (!isQuestion) body = formatted(row.text,!detail.actors.includes('小鱼'));
      else {body = document.createElement('div');body.className = 'history-message-body';body.textContent = row.text;}
      const long = row.text.length > (isQuestion ? 550 : 2400) || row.text.split('\n').length > (isQuestion ? 12 : 40);
      if (long) {
        const wrapper = document.createElement('div'), expand = document.createElement('button');
        wrapper.className = 'history-body-clip'; wrapper.append(body); article.append(wrapper);
        expand.type = 'button'; expand.className = 'history-expand';
        const key = row.event_id;
        function apply() {
          const expanded = expandedBodies.has(key); wrapper.classList.toggle('expanded',expanded);
          expand.textContent = expanded ? '收起' : isQuestion ? '展开完整问题' : '展开完整回复';
          expand.setAttribute('aria-expanded',String(expanded));
        }
        expand.addEventListener('click',()=>{expandedBodies.has(key) ? expandedBodies.delete(key) : expandedBodies.add(key);apply();});
        apply(); article.append(expand);
      } else article.append(body);
      const actions=window.ChatActions?.create(row.text,{question:isQuestion});if(actions)article.append(actions);
      return article;
    }
    function toolNode(row) {
      const article = document.createElement('article'); article.className = 'history-message tool'; article.dataset.event = row.event_id;
      const details = document.createElement('details'), summary = document.createElement('summary'), pre = document.createElement('pre');
      details.className = 'history-tool'; summary.textContent = (row.kind === 'tool_call' ? '调用 · ' : '结果 · ') + (row.name || '工具');
      pre.textContent = row.text; details.append(summary,pre); rememberToggle(details,openTools,row.event_id); article.append(details); return article;
    }
    function turns() {
      const result = [];
      for (const row of transcript) {
        if (!result.length || row.role === 'user' && row.kind === 'text') result.push({question:null,rows:[]});
        const turn = result[result.length-1];
        if (row.role === 'user' && row.kind === 'text') turn.question = row;
        else turn.rows.push(row);
      }
      return result;
    }
    function renderTranscript(preserve=false) {
      const list = $('.history-transcript'), oldTop = list.scrollTop, oldHeight = list.scrollHeight;
      const top = list.getBoundingClientRect().top;
      const anchor = preserve ? [...list.querySelectorAll('[data-event]')].find(node=>node.getClientRects().length && node.getBoundingClientRect().bottom > top+10) : null;
      const anchorId = anchor?.dataset.event, anchorTop = anchor?.getBoundingClientRect().top;
      const fragment = document.createDocumentFragment(), groups = turns();
      for (const turn of groups) {
        const section = document.createElement('section'); section.className = 'history-turn';
        section.dataset.turn = turn.question?.event_id || turn.rows[0]?.event_id || '';
        if (turn.question) section.append(messageNode(turn.question,true));
        else {const continuation=document.createElement('p');continuation.className='history-continuation';continuation.textContent='前文接续';section.append(continuation);}
        const answers = turn.rows.filter(row=>row.kind==='text' && row.role==='assistant');
        const answer = answers[answers.length-1];
        const process = turn.rows.filter(row=>row!==answer);
        if (process.length) {
          const details = document.createElement('details'), summary = document.createElement('summary'), content=document.createElement('div');
          details.className = 'history-process'; content.className = 'history-process-content';
          const calls = process.filter(row=>row.kind==='tool_call').length;
          const toolRows = process.filter(row=>row.kind!=='text').length;
          const notes = process.filter(row=>row.kind==='text').length;
          summary.textContent = '处理过程' + (toolRows ? ` · ${calls || toolRows} ${calls ? '次工具调用' : '条工具记录'}` : '') + (notes ? ` · ${notes} 段进展` : '');
          for (const row of process) content.append(row.kind === 'text' ? messageNode(row) : toolNode(row));
          details.append(summary,content); rememberToggle(details,openProcesses,answer?.event_id || turn.question?.event_id || process[0].event_id); section.append(details);
        }
        if (answer) section.append(messageNode(answer));
        else if (turn.question) {const note=document.createElement('p');note.className='history-no-answer';note.textContent='这段记录中还没有回复正文。';section.append(note);}
        fragment.append(section);
      }
      if(window.ChatMarkdown){const next=document.createElement('div');next.append(fragment);ChatMarkdown.update(list,next,{attributes:false});}
      else list.replaceChildren(fragment);
      $('.history-turn-count').textContent = `已显示 ${groups.length} 轮对话`;
      if (preserve) {
        const same = [...list.querySelectorAll('[data-event]')].find(node=>node.dataset.event === anchorId);
        list.scrollTop = same ? oldTop + same.getBoundingClientRect().top - anchorTop : oldTop + list.scrollHeight-oldHeight;
      } else latest();
    }
    function latest() {
      const list = $('.history-transcript'), last = list?.lastElementChild;
      if (last) list.scrollTop += last.getBoundingClientRect().top-list.getBoundingClientRect().top-24;
    }
    function back() {
      root.classList.remove('history-reading');
      if (history.state?.historyConversation === selected) history.back();
      else {const url=new URL(location.href);url.searchParams.delete('conversation');history.replaceState({view:module},'',url);}
      $('.history-session.selected')?.focus({preventScroll:true});
    }
    async function open(id, navigate=true) {
      detailController?.abort(); detailController = new AbortController(); const request = ++detailRevision;
      selected = id; root.classList.add('history-reading'); if (data) renderList();
      if (navigate) {const url=new URL(location.href);url.searchParams.set('view',module);url.searchParams.set('conversation',id);history.pushState({view:module,historyConversation:id},'',url);}
      $('.history-reader').innerHTML = '<div class="history-reader-empty" role="status"><span>正在打开对话…</span><button class="history-back" type="button">← 会话列表</button></div>';
      try {
        const result=await get(endpoint+'/'+encodeURIComponent(id),detailController.signal);
        if (request!==detailRevision) return;
        detail=result;olderOffset=result.older_offset;transcript=result.messages;
        selectedCount=sessions.find(row=>row.id===id)?.message_count ?? null;
        expandedBodies.clear();openProcesses.clear();openTools.clear();
        $('.history-reader').innerHTML = `<header class="history-reader-head"><button class="history-back" type="button">← 会话列表</button>
          <h2>${escapeHTML(result.title)}</h2><div class="history-reader-meta"><div class="history-reader-tags">${result.actors.map(v=>tag(v)).join('')}${tag(result.project,'project')}${result.environments.map(v=>tag(environmentNames[v] || v,'environment')).join('')}</div>
          <details class="history-provenance"><summary>来源详情</summary><div><p>${escapeHTML(result.cwd || '项目路径未记录')}${result.model ? '<br>'+escapeHTML(result.model) : ''}</p>${result.locations.map(v=>`<p>${escapeHTML(environmentNames[v.environment] || v.environment)} · ${escapeHTML(v.label)}<br><code>${escapeHTML(v.path)}</code></p>`).join('')}</div></details></div></header>
          <button class="history-older text-button" type="button" ${result.has_older ? '' : 'hidden'}>↑ 查看更早的对话</button>
          <div class="history-transcript" tabindex="0" aria-label="聊天正文"></div>
          <footer class="history-reader-foot"><span class="history-turn-count"></span><button class="history-new-messages text-button" type="button" hidden>有更新 · 查看最新</button><button class="history-latest text-button" type="button">最近一轮 ↓</button></footer>`;
        renderTranscript();$('.history-older').addEventListener('click',older);$('.history-back').addEventListener('click',back);
        $('.history-latest').addEventListener('click',latest);$('.history-new-messages').addEventListener('click',()=>open(selected,false));
      } catch (error) {
        if (request===detailRevision && error.name!=='AbortError') $('.history-reader').innerHTML=`<div class="history-reader-empty error">${escapeHTML(error.message)}<button class="button secondary history-retry" type="button">重新读取</button><button class="history-back" type="button">← 会话列表</button></div>`;
      }
    }
    async function older() {
      const id=selected,request=detailRevision,button=$('.history-older');button.disabled=true;button.textContent='正在读取…';
      try {
        const result=await get(endpoint+'/'+id+'?offset='+olderOffset);
        if (request!==detailRevision) return;
        const existing=new Set(transcript.map(row=>row.event_id));
        transcript=[...result.messages.filter(row=>!existing.has(row.event_id)),...transcript];
        olderOffset=result.older_offset;renderTranscript(true);button.hidden=!result.has_older;
      } catch (error) {if (request===detailRevision) button.textContent='读取失败，点击重试';}
      finally {button.disabled=false;if (button.textContent==='正在读取…') button.textContent='↑ 查看更早的对话';}
    }
    $('.history-filter-toggle').addEventListener('click',()=>{
      const panel=$('.history-filters'),button=$('.history-filter-toggle');panel.hidden=!panel.hidden;button.setAttribute('aria-expanded',String(!panel.hidden));
    });
    $('.history-clear').addEventListener('click',()=>{for(const field of [fields.environment,fields.actor,fields.project]) field.value='all';load(false,0);});
    form.addEventListener('submit',event=>{event.preventDefault();clearTimeout(timer);load(false,0);});
    fields.q.addEventListener('input',()=>{clearTimeout(timer);timer=setTimeout(()=>load(false,0),300);});
    for(const field of [fields.environment,fields.actor,fields.project]) field.addEventListener('change',()=>load(false,0));
    $('.history-refresh').addEventListener('click',()=>load(true));
    $('.history-page-prev').addEventListener('click',()=>load(false,pageIndex-1));
    $('.history-page-next').addEventListener('click',()=>load(false,pageIndex+1));
    new ResizeObserver(()=>{
      clearTimeout(resizeTimer);
      fitVisibleRows();
      if (!root.hidden && !root.classList.contains('history-reading') && capacity() !== pageSize) resizeTimer=setTimeout(()=>load(),120);
    }).observe($('.history-session-list'));
    root.addEventListener('click',event=>{
      const row=event.target.closest('[data-session]');if(row) open(row.dataset.session);
      if(event.target.closest('.history-retry')) open(selected,false);
      if(event.target.closest('.history-reader-empty .history-back')) back();
    });
    document.addEventListener('workbench:view',event=>{if(event.detail.view===module) load();});
    setInterval(()=>{if(!root.hidden && !document.hidden && !loading && data?.indexing) load();},2000);
    setInterval(()=>{if(!root.hidden && !document.hidden && !loading && !data?.indexing) load();},30000);
    if(currentView===module && !root.hidden) load();
  }
})();
