/* Inspection-only source management. Raw source content is rendered as text. */
(() => {
  'use strict';
  const root=document.querySelector('#input-sources');
  if(!root)return;
  const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const token=document.querySelector('meta[name=reminder-token]').content;
  const collectionNames={items:'我的事项',reminders:'已安排提醒',progress:'用户进展',conversations:'大肥鱼对话',executions:'AI 与查询任务结果',memory:'小鱼记忆'};
  const groups={local:'本地文件',external:'外部网络',internal:'内部数据'};
  const defaultExcludes=['**/.git/**','**/node_modules/**','**/input-secrets/**','**/public-access/**'];
  const states={ready:'已绑定',unbound:'待连接',disabled:'已停用',expired:'已到期',not_started:'尚未生效'};
  let state=null,loading=false,dialog=null;
  const $=s=>document.querySelector(s);
  async function request(path,body){
    const response=await fetch('/api/inspection/'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Reminder-Token':token},body:JSON.stringify(body)});
    const result=await response.json();if(!response.ok)throw Error(result.error||'操作未完成');return result;
  }
  function message(text,bad=false){
    if(typeof notice==='function')notice(text,bad);
    else root.insertAdjacentHTML('afterbegin',`<p role="status">${esc(text)}</p>`);
  }
  function time(value){if(!value)return '—';return new Date(value).toLocaleString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'});}
  function summary(source){
    const s=source.spec,b=source.binding||{},r=s.resource;
    const location=b.path||r.url||r.query||r.spreadsheet_token||r.app_token||r.document_id||(collectionNames[r.collection]||r.collection)||state.connections.find(c=>c.id===b.connection_id)?.name||'请连接本机位置或账号';
    const range=s.selection.mode==='window'?`回看 ${s.selection.lookback_hours} 小时`:'读取当前状态';
    const life=s.lifecycle.mode==='until'?`至 ${time(s.lifecycle.until)}`:'长期使用';
    return `${location} · ${range} · ${life}`;
  }
  function render(){
    root.innerHTML=Object.entries(groups).map(([category,title])=>{
      const sources=state.sources.filter(s=>s.category===category);
      return `<section class="input-group"><div class="input-group-title"><h3>${title}</h3><span class="muted">${sources.length} 个来源</span></div><div class="input-cards">${sources.map(source=>{
        const receipt=source.last_read,issue=receipt&&(!receipt.ok||!receipt.coverage_complete),status=source.state==='ready'&&receipt&&!receipt.ok?'读取失败':source.state==='ready'&&issue?'读取有限制':states[source.state];
        return `<article class="input-card"><div class="input-card-head"><b>${esc(source.spec.name)}</b><span class="badge ${source.state==='unbound'||(receipt&&!receipt.ok)?'warn':''}">${esc(status)}</span></div><p class="input-location">${esc(summary(source))}</p><p class="muted">${source.spec.purpose==='reference'?'核对与参考':'发现线索'}${source.mandatory?' · 系统必需状态':''}${receipt?' · 上次 '+esc(time(receipt.captured_at)):''}</p>${receipt?.error?`<p class="input-error">${esc(receipt.error)}</p>`:''}${receipt?.warnings?.length?`<p class="muted">${esc(receipt.warnings.join('；'))}</p>`:''}<div class="input-card-actions"><button class="button secondary compact" data-input-action="preview" data-id="${esc(source.id)}">查看内容</button>${source.mandatory?'':`<button class="button secondary compact" data-input-action="edit" data-id="${esc(source.id)}">${source.state==='unbound'?'重新连接':'编辑'}</button><button class="text-button" data-input-action="toggle" data-id="${esc(source.id)}">${source.spec.enabled?'停用':'启用'}</button><button class="text-button" data-input-action="archive" data-id="${esc(source.id)}">移除</button>`}</div></article>`;
      }).join('')||'<p class="muted">尚未添加来源。</p>'}</div></section>`;
    }).join('');
  }
  async function load(){
    if(loading)return;loading=true;
    try{state=await request('sources');render();}catch(e){root.innerHTML=`<p class="input-error">${esc(e.message)}</p><button class="button secondary" id="input-retry">重新读取</button>`;}finally{loading=false;}
  }
  function open(title,content){
    if(dialog){dialog.close();dialog.remove();}
    dialog=document.createElement('dialog');dialog.className='drawer input-dialog';
    dialog.innerHTML=`<div class="drawer-head"><h2>${esc(title)}</h2><button class="icon-button" type="button" data-input-close aria-label="关闭">×</button></div>${content}`;
    document.body.append(dialog);dialog.querySelector('[data-input-close]').onclick=()=>dialog.close();
    const current=dialog;
    current.addEventListener('close',()=>{current.remove();if(dialog===current)dialog=null;});
    dialog.showModal();return dialog;
  }
  function sourceForm(source){
    const initial=source?.spec||{},bind=source?.binding||{},selection=initial.selection||{},life=initial.lifecycle||{};
    const d=open(source?'编辑资料来源':'添加资料来源',`<form id="input-source-form" class="drawer-form"><div class="drawer-body form-stack"><p class="muted">选定位置后先预览，确认读取内容和范围。仅本次读取不会加入定期检查。</p><label>来源类型<select name="connector">${state.connectors.map(c=>`<option value="${esc(c.id)}" ${c.id===initial.connector?'selected':''}>${groups[c.category]} · ${esc(c.label)}</option>`).join('')}</select></label><label>来源名称<input name="name" maxlength="120" required value="${esc(initial.name||'')}"></label><div id="input-binding-fields" class="form-stack"></div><div id="input-resource-fields" class="form-stack"></div><label id="input-parser-field">内容格式<select name="parser"></select></label><div class="form-grid"><label>使用目的<select name="purpose"><option value="evidence" ${initial.purpose==='evidence'?'selected':''}>发现新事项与进展</option><option value="reference" ${initial.purpose==='reference'?'selected':''}>提供背景与核对状态</option></select></label><label>使用期限<select name="lifetime"><option value="persistent">长期使用</option><option value="until" ${life.mode==='until'?'selected':''}>指定结束日期</option><option value="once">仅本次读取</option></select></label></div><label id="input-until-label" hidden>结束时刻（UTC+8）<input name="until" type="datetime-local" value="${esc(life.until?life.until.slice(0,16):'')}"></label><div class="form-grid"><label>读取范围<select name="mode"></select></label><label id="input-hours-label">回看小时数<input name="hours" type="number" min="1" max="720" value="${selection.lookback_hours||48}"></label></div><details><summary>高级筛选</summary><div class="form-stack"><label>开始时刻（UTC+8，可留空）<input name="valid_from" type="datetime-local" value="${esc(life.from?life.from.slice(0,16):'')}"></label><label>正文包含（可选）<input name="contains" maxlength="300" value="${esc(selection.contains||'')}"></label><div id="input-field-options"><label>字段筛选（每行“字段=值”，多个候选值用逗号分隔）<textarea name="filters" rows="3">${esc((selection.filters||[]).map(x=>x.field+(x.op==='ne'?'!=':'=')+(Array.isArray(x.value)?x.value.join(','):x.value)).join('\n'))}</textarea></label></div><div id="input-file-options"><label class="checkbox-label"><input name="recursive" type="checkbox" ${selection.recursive!==false?'checked':''}>包含子文件夹</label><label>包含文件规则（每行一条，可留空）<textarea name="include" rows="2">${esc((selection.include||[]).join('\n'))}</textarea></label><label>排除规则（每行一条）<textarea name="exclude" rows="2">${esc((selection.exclude||defaultExcludes).join('\n'))}</textarea></label></div></div></details><p class="field-hint">聊天按消息时间，邮件按收件时间，普通文件的时间窗口按文件修改时间。知识库与记忆通常选择当前状态并用作参考。</p><div id="input-form-state" role="status"></div><div id="input-preview-output"></div></div><div class="drawer-foot"><button type="button" class="button secondary" id="input-preview-button">预览内容</button><button type="submit" class="button primary" id="input-save-button">保存来源</button></div></form>`);
    const form=d.querySelector('form'),f=form.elements;
    const descriptor=()=>state.connectors.find(c=>c.id===f.connector.value);
    function fields(){
      const c=descriptor(),same=c.id===initial.connector,r=same?initial.resource||{}:{};
      d.querySelector('#input-resource-fields').innerHTML=c.fields.map(field=>`<label>${esc(field.label)}${field.type==='select'?`<select data-resource="${esc(field.key)}">${field.choices.map(v=>`<option ${v===(r[field.key]??field.default)?'selected':''}>${esc(field.key==='collection'?collectionNames[v]||v:v)}</option>`).join('')}</select>`:`<input data-resource="${esc(field.key)}" type="${field.type==='number'?'number':'text'}" ${field.required?'required':''} value="${esc(r[field.key]??field.default)}">`}</label>`).join('');
      let binding='';
      if(c.id==='local.files')binding=`<label>文件或文件夹绝对路径<input name="path" required maxlength="4000" value="${esc(same?bind.path||'':'')}" placeholder="当前工作台服务能访问的位置"></label>`;
      else if(c.connection){
        const connections=state.connections.filter(x=>x.kind===c.connection);
        binding=`<label>本机账号或服务连接<select name="connection_id" required><option value="">请选择连接</option>${connections.map(x=>`<option value="${esc(x.id)}" ${same&&bind.connection_id===x.id?'selected':''}>${esc(x.name)}</option>`).join('')}</select></label><p class="field-hint">${connections.length?'换电脑后重新选择本机连接。':'请先关闭此窗口，通过“管理连接”添加账号或服务。'}</p>`;
      }
      d.querySelector('#input-binding-fields').innerHTML=binding;
      f.parser.innerHTML=c.parsers.map(p=>`<option value="${esc(p)}" ${same&&initial.parser===p?'selected':''}>${esc(state.parser_names[p]||p)}</option>`).join('');
      d.querySelector('#input-parser-field').hidden=c.parsers.length===1;
      f.mode.innerHTML=c.modes.map(mode=>`<option value="${mode}" ${same&&selection.mode===mode?'selected':''}>${mode==='window'?'最近一段时间':'当前内容 / 当前状态'}</option>`).join('');
      d.querySelector('#input-file-options').hidden=c.id!=='local.files';
      d.querySelector('#input-field-options').hidden=!['feishu.sheets','feishu.bitable','feishu.tasks','feishu.calendar','dafeiyu.records'].includes(c.id);
      conditions();
    }
    function conditions(){
      if(['codex','claude','fish'].includes(f.parser.value))f.mode.value='window';
      d.querySelector('#input-hours-label').hidden=f.mode.value!=='window';
      d.querySelector('#input-until-label').hidden=f.lifetime.value!=='until';
      f.until.required=f.lifetime.value==='until';
      d.querySelector('#input-save-button').textContent=f.lifetime.value==='once'?'仅本次读取':'保存来源';
    }
    function body(){
      const resource={};d.querySelectorAll('[data-resource]').forEach(n=>resource[n.dataset.resource]=n.type==='number'?Number(n.value):n.value.trim());
      const binding=f.path?{path:f.path.value.trim()}:f.connection_id?{connection_id:f.connection_id.value}:{};
      const spec={name:f.name.value.trim(),connector:f.connector.value,parser:f.parser.value,resource,purpose:f.purpose.value,enabled:initial.enabled!==false,
        selection:{mode:f.mode.value,lookback_hours:Number(f.hours.value),contains:f.contains.value,...(f.connector.value==='local.files'?{recursive:f.recursive.checked,include:f.include.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean),exclude:f.exclude.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean)}:{})},
        lifecycle:f.lifetime.value==='until'?{mode:'until',until:f.until.value+':00+08:00'}:{mode:'persistent'}};
      if(!d.querySelector('#input-field-options').hidden && f.filters.value.trim()) {
        spec.selection.filters=f.filters.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean).map(line=>{
          const match=line.match(/^(.+?)(!=|=)(.*)$/);if(!match)throw Error('字段筛选请填写为“字段=值”');
          const values=match[3].split(/[,，]/).map(x=>x.trim());
          return {field:match[1].trim(),op:match[2]==='!='?'ne':values.length>1?'in':'eq',value:match[2]==='!='||values.length===1?match[3].trim():values};
        });
      }
      if(f.valid_from.value)spec.lifecycle.from=f.valid_from.value+':00+08:00';
      return {spec,binding};
    }
    async function preview(){
      if(!form.reportValidity())return;
      const button=d.querySelector('#input-preview-button'),status=d.querySelector('#input-form-state');
      button.disabled=true;
      try{const values=body();await previewInto(d.querySelector('#input-preview-output'),{draft:values.spec,binding:values.binding},status);}catch(e){status.textContent=e.message;status.className='input-error';}finally{button.disabled=false;}
    }
    f.connector.onchange=fields;f.parser.onchange=conditions;f.mode.onchange=conditions;f.lifetime.onchange=conditions;
    d.querySelector('#input-preview-button').onclick=preview;
    form.onsubmit=async event=>{
      event.preventDefault();if(f.lifetime.value==='once'){await preview();return;}
      const button=d.querySelector('#input-save-button'),status=d.querySelector('#input-form-state');button.disabled=true;
      try{await request(source?`sources/${source.id}/update`:'sources',{...body(),request_key:crypto.randomUUID(),...(source?{expected_revision:source.revision}:{})});d.close();await load();message('来源已保存，下一轮检查生效。');}
      catch(e){status.textContent=e.message;status.className='input-error';}finally{button.disabled=false;}
    };
    fields();
  }
  async function previewInto(target,body,status){
    status.className='';status.textContent='正在读取，预览不会更新事项或发送通知…';
    target.replaceChildren();
    const accepted=await request('previews',{...body,request_key:crypto.randomUUID(),limit:50});
    for(let i=0;i<300;i++){
      const op=await request('operations/'+accepted.operation_id);
      if(op.status==='failed')throw Error(op.error||'读取未完成');
      if(op.status==='succeeded'){
        const {records,receipt}=op.result;
        status.textContent=`读取 ${receipt.rows_read??receipt.records_read} 条原始记录，展示 ${records.length} 份材料${receipt.coverage_complete?'':' · 部分内容或时间范围存在限制'}`;
        const warnings=document.createElement('p');warnings.className='input-error';warnings.textContent=(receipt.warnings||[]).join('；');target.append(warnings);
        if(!records.length){const p=document.createElement('p');p.textContent='来源已读取，当前筛选范围内没有符合条件的内容。';target.append(p);}
        for(const record of records){
          const item=document.createElement('article');item.className='input-preview-record';
          const title=document.createElement('b');title.textContent=record.locator;
          const meta=document.createElement('p');meta.className='muted';meta.textContent=`${record.fields?.row_count!==undefined?'状态快照，含 '+record.fields.row_count+' 条记录':record.kind} · ${record.actor} · 原始时间 ${time(record.event_at)} · 修改时间 ${time(record.updated_at)}${record.truncated?' · 已截短':''}`;
          const pre=document.createElement('pre');pre.textContent=record.text;item.append(title,meta,pre);target.append(item);
        }
        return;
      }
      await new Promise(resolve=>setTimeout(resolve,500));
    }
    throw Error('读取仍在进行，请稍后重新查看。');
  }
  function connectionForm(connection){
    const d=open('本机连接',`<form class="drawer-form"><div class="drawer-body form-stack"><p class="muted">账号授权保留在本机，不包含在来源配置导出中。</p><label>连接类型<select name="kind"><option value="imap">邮箱</option><option value="feishu">飞书</option><option value="search">网页搜索</option></select></label><label>连接名称<input name="name" required maxlength="120" value="${esc(connection?.name||'')}"></label><div id="input-connection-fields" class="form-stack"></div><div id="input-connection-state" role="status"></div></div><div class="drawer-foot"><button type="submit" class="button primary">保存连接</button></div></form>`);
    const form=d.querySelector('form'),f=form.elements;
    f.kind.value=connection?.kind||'imap';f.kind.disabled=!!connection;
    const connectionId=connection?.id||crypto.randomUUID().replaceAll('-','');
    function fields(){
      const c=connection?.kind===f.kind.value?connection.config:{};
      d.querySelector('#input-connection-fields').innerHTML=f.kind.value==='imap'?`<label>提供方预设<select name="provider"><option value="">自定义</option><option value="163">网易 163</option><option value="qq">QQ 邮箱</option></select></label><div class="form-grid"><label>IMAP 服务器<input name="host" required value="${esc(c.host||'')}"></label><label>SSL 端口<input name="port" type="number" min="1" max="65535" value="${c.port||993}" required></label></div><label>邮箱账号<input name="username" required value="${esc(c.username||'')}"></label><label>授权码<input name="password" type="password" autocomplete="new-password" ${connection?'':'required'}><small>启用 IMAP 后取得的授权码；编辑时留空保留本机已有凭据。</small></label><label>连接运行环境<select name="transport"><option value="local">工作台所在系统</option><option value="wsl" ${c.transport==='wsl'?'selected':''}>WSL</option></select></label>`:f.kind.value==='feishu'?`<p class="field-hint">表格、任务、日历复用本机 lark-cli 登录；文档和多维表格使用已连接的飞书 MCP。更换账号后请重新测试来源。</p><label>飞书 MCP 地址（可选）<input name="endpoint" value="${esc(c.endpoint||'')}" placeholder="留空使用本机已配置地址"></label>`:`<label>本机搜索组件绝对路径（可选）<input name="module_path" value="${esc(c.module_path||'')}" placeholder="留空使用本机搜索配置"></label>`;
      if(f.provider)f.provider.onchange=()=>{if(f.provider.value)f.host.value=f.provider.value==='qq'?'imap.qq.com':'imap.163.com';};
    }
    f.kind.onchange=fields;fields();
    form.onsubmit=async event=>{event.preventDefault();const status=d.querySelector('#input-connection-state');
      let config=f.kind.value==='imap'?{host:f.host.value.trim(),port:Number(f.port.value),username:f.username.value.trim(),transport:f.transport.value}:f.kind.value==='feishu'?{endpoint:f.endpoint.value.trim()}:{module_path:f.module_path.value.trim()};
      try{form.querySelector('[type=submit]').disabled=true;await request('connections',{id:connectionId,kind:f.kind.value,name:f.name.value.trim(),config,...(f.password?.value?{password:f.password.value}:{})});d.close();await load();message('连接已保存，请添加或重新绑定来源，并预览验证。');}
      catch(e){status.textContent=e.message;status.className='input-error';}finally{form.querySelector('[type=submit]').disabled=false;}
    };
  }
  function connections(){
    const d=open('管理本机连接',`<div class="drawer-body form-stack"><p class="muted">连接保存账号和服务访问方式；一个连接可以供多个资料来源使用。</p>${state.connections.map(c=>`<div class="input-connection-row"><span><b>${esc(c.name)}</b><small>${esc(c.kind)}</small></span><button class="button secondary compact" data-edit-connection="${esc(c.id)}">编辑</button></div>`).join('')||'<p>还没有本机连接。</p>'}<button class="button primary" id="input-new-connection">添加连接</button></div>`);
    d.querySelector('#input-new-connection').onclick=()=>connectionForm();
    d.querySelectorAll('[data-edit-connection]').forEach(b=>b.onclick=()=>connectionForm(state.connections.find(c=>c.id===b.dataset.editConnection)));
  }
  root.addEventListener('click',async event=>{
    if(event.target.id==='input-retry'){await load();return;}
    const button=event.target.closest('[data-input-action]');if(!button)return;
    const source=state.sources.find(s=>s.id===button.dataset.id);if(!source)return;
    if(button.dataset.inputAction==='edit'){sourceForm(source);return;}
    if(button.dataset.inputAction==='preview'){
      const d=open(source.spec.name+' · 内容预览','<div class="drawer-body"><p id="input-preview-status" role="status"></p><div id="input-preview-output"></div></div>');
      try{await previewInto(d.querySelector('#input-preview-output'),{source_id:source.id,source_revision:source.revision},d.querySelector('#input-preview-status'));}catch(e){d.querySelector('#input-preview-status').textContent=e.message;}
      return;
    }
    button.disabled=true;
    try{
      if(button.dataset.inputAction==='toggle')await request(`sources/${source.id}/update`,{spec:{...source.spec,enabled:!source.spec.enabled},expected_revision:source.revision,request_key:crypto.randomUUID()});
      else if(button.dataset.inputAction==='archive')await request(`sources/${source.id}/archive`,{expected_revision:source.revision,request_key:crypto.randomUUID()});
      await load();
    }catch(e){message(e.message,true);}finally{button.disabled=false;}
  });
  $('#input-add').onclick=async()=>{if(!state)await load();if(state)sourceForm();};
  $('#input-connections').onclick=async()=>{if(!state)await load();if(state)connections();};
  $('#input-export').onclick=async()=>{try{const profile=await request('export'),link=document.createElement('a'),url=URL.createObjectURL(new Blob([JSON.stringify(profile,null,2)],{type:'application/json'}));link.href=url;link.download='dafeiyu-inputs.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(e){message(e.message,true);}};
  $('#input-import').onclick=()=>{const input=document.createElement('input');input.type='file';input.accept='.json,application/json';input.onchange=async()=>{try{const file=input.files[0];if(!file)return;if(file.size>500000)throw Error('配置文件超过 500KB');const profile=JSON.parse(await file.text());const result=await request('import',{profile,request_key:crypto.randomUUID()});await load();message(result.message);}catch(e){message(e.message,true);}};input.click();};
  document.addEventListener('workbench:view',event=>{if(event.detail?.view==='inspection')load();});
  if(!$('#inspection').hidden)load();
})();
