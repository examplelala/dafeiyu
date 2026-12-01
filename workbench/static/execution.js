'use strict';
// The execution screen consumes one read contract for both existing runtimes.
(() => {
  let active = null, revision = 0, listRevision = 0, listBusy = false, detailBusy = false, searchTimer, lastMarkup = null;
  const text = value => typeof value === 'string' ? value : JSON.stringify(value, null, 2);
  const seconds = value => {
    if (value == null) return '未记录';
    if (value < 60) return `${value} 秒`;
    const total = Math.round(value), hours = Math.floor(total / 3600);
    const minutes = Math.floor(total % 3600 / 60);
    return hours ? `${hours} 小时 ${minutes} 分` : `${minutes} 分 ${total % 60} 秒`;
  };
  const stateBadge = row => badge(row.outcome_status || row.status, row.outcome_label || (row.status === 'incomplete' ? '缺少结束记录' : null));
  const payload = (label, value, key) => value == null || value === '' ? '' : `<details class="evidence-data" data-evidence="${escapeHTML(key)}"><summary>${escapeHTML(label)}</summary><pre>${escapeHTML(text(value))}</pre></details>`;

  // An attempt that is "waiting for retry" and its retry are one execution in the list;
  // every attempt stays readable in the task's own detail.
  function foldRetries(records) {
    const latest = new Map(), rows = [];let folded = 0;
    for (const record of records) {
      const key = record.kind + ':' + record.task_id;
      if (record.kind === 'work' && record.status === 'retry' && latest.has(key)) { latest.get(key).retries++; folded++; continue; }
      const row = {...record, retries: 0};
      if (record.kind === 'work') latest.set(key, row);
      rows.push(row);
    }
    return {rows, folded};
  }

  async function refreshList(manual=false) {
    const request = ++listRevision;
    listBusy = true;if(manual===true){$('#activity-refresh').disabled=true;$('#activity-refresh').textContent='刷新中…';}
    const params = new URLSearchParams({kind: $('#activity-kind').value, status: $('#activity-status').value, q: $('#activity-search').value});
    try {
      const data = await api('/api/activity?' + params);
      if (request !== listRevision) return;
      const {rows} = foldRetries(data.records);
      $('#activity-count').textContent = data.total > data.records.length ? `最近 ${data.records.length} 次 / 共 ${data.total} 次 · 可筛选缩小范围` : `${data.total} 次执行`;
      paint('#activity-body', rows.length ? rows.map(r => `<tr><td>${titleButton('record', r.id, r.title)}<p class="sub activity-summary">${r.retries ? `<span class="retry-note">重试 ${r.retries} 次</span>` : ''}${escapeHTML(r.error || r.summary || '等待执行结果')}</p></td><td data-label="执行方式">${escapeHTML(r.backend)} ${r.round ? `<span class="sub">第 ${r.round} 轮</span>` : ''}</td><td data-label="开始时间" class="numeric-date">${date(r.started_at)}${r.start_delay_seconds >= 60 ? `<p class="sub">较计划晚 ${seconds(r.start_delay_seconds)}</p>` : ''}</td><td data-label="用时">${r.status === 'running' ? '执行中' : seconds(r.duration_seconds)}</td><td data-label="状态">${stateBadge(r)}</td><td class="action-cell">${rowButton('record', r.id, '查看执行过程')}</td></tr>`).join('') : emptyRow(6, '暂无匹配的执行记录', '任务开始执行后，会在这里留下记录。'));
    } catch (error) {
      if (request === listRevision) { $('#activity-count').textContent = '读取失败'; paint('#activity-body', emptyRow(6, error.message, '请点击刷新重试。')); }
    } finally { if (request === listRevision){listBusy = false;$('#activity-refresh').disabled=false;$('#activity-refresh').textContent='刷新';} }
  }

  function detailMarkup(r) {
    let html = `<div class="execution-heading">${stateBadge(r)}<span class="badge">${escapeHTML(r.backend)}</span></div><h3 class="detail-title">${escapeHTML(r.title)}</h3>`;
    html += facts([...(r.requested_for ? [['计划时间', date(r.requested_for)]] : []), ...(r.start_delay_seconds >= 60 ? [['开始延迟', seconds(r.start_delay_seconds)]] : []), ['开始时间', date(r.started_at)], ['结束时间', r.finished_at ? date(r.finished_at) : r.status === 'running' ? '执行中' : '未记录'], ['实际用时', seconds(r.duration_seconds)], ['触发方式', r.trigger], ...(r.cwd ? [['工作目录', r.cwd]] : []), ['实际模型', r.model || '未记录'], ['费用', r.cost_usd == null ? '未记录' : `${r.cost_usd} USD`]]);
    html += section('本次目标', paragraph(r.goal));
    html += `<div class="detail-actions">${r.definition_id ? `<button class="button secondary compact" data-definition="${escapeHTML(r.definition_id)}">查看所属任务</button>` : `<button class="button secondary compact" data-auto-detail="${escapeHTML(r.task_id)}">查看 AI 任务</button>`}<button class="button secondary compact" data-record-copy="${escapeHTML(r.id)}">复制链接</button></div>`;
    if (r.can_stop) html += `<button class="button danger compact" data-record-stop="${escapeHTML(r.id)}">${r.kind === 'auto' ? '停止该 AI 任务' : '取消该任务'}</button>`;
    html += `<p class="execution-note">${escapeHTML(r.outcome_note)}</p>`;
    html += section('执行过程', `<p class="muted">${r.coverage === 'summary' ? '旧记录只有执行摘要，没有完整步骤。' : r.coverage === 'cli_log' ? '由原始工具日志还原；历史日志未提供步骤时间。' : '按真实事件展示；未收到结束事件的步骤会明确标记。'}</p><ol class="execution-timeline">${r.steps.map((s, i) => `<li class="execution-step ${escapeHTML(s.status)}"><span class="step-index">${i + 1}</span><div class="step-content"><div class="step-heading"><b>${escapeHTML(s.title)}</b>${stateBadge(s)}</div><p class="sub">${s.started_at ? date(s.started_at) : '时间未记录'}${s.duration_seconds != null ? ' · ' + seconds(s.duration_seconds) : ''}</p>${s.note ? paragraph(s.note) : ''}${s.data.error ? `<p class="step-error">${escapeHTML(s.data.error)}</p>` : ''}${s.data.url ? webLink(s.data.url, '查看来源') : ''}${payload('输入参数', s.data.input, s.id + ':input')}${payload('工具输出', s.data.output, s.id + ':output')}${payload('事件详情', Object.fromEntries(Object.entries(s.data).filter(([k]) => !['input', 'output', 'error', 'url'].includes(k))), s.id + ':meta')}</div></li>`).join('')}</ol>`);
    const result = r.result;
    html += section('执行结果', typeof result === 'object' && result ? paragraph(result.summary || result.text || '已保存结构化结果，可展开查看。') + payload('完整结果', result, 'result') : paragraph(result || '尚无结果'));
    if (r.error) html += section('异常原因', paragraph(r.error));
    if (result?.legacy_run_id) html += `<button class="button secondary compact" data-run="${escapeHTML(result.legacy_run_id)}">查看事项检查结果</button>`;
    html += section('产物', r.artifacts.length ? `<ul class="execution-artifacts">${r.artifacts.map(a => `<li><b>${escapeHTML(a.name)}</b><span>${escapeHTML(a.path)}</span><small>${escapeHTML(a.evidence)}</small>${a.available && a.size_bytes <= 2097152 ? `<a class="button secondary compact" href="${escapeHTML(a.url)}" download>下载当前文件</a>` : `<span class="muted">${a.available ? '文件超过 2 MB，请在任务目录打开' : '文件当前不存在'}</span>`}</li>`).join('')}</ul>` : paragraph('没有记录到可展示的文件产物。'));
    if (r.messages?.length) {
      html += section('发言与渠道投递', r.messages.map(m => `<article class="execution-delivery"><b>${escapeHTML(m.title)}</b>${paragraph(m.text)}<div class="delivery-grid">${m.deliveries.map(d => `<div class="delivery-card"><div class="step-heading"><b>${escapeHTML({feishu:'飞书',desktop:'桌面',web:'网页'}[d.channel] || d.channel)}</b>${badge(d.status,{accepted:'已提交展示',stored:'已保存，可查看',quiet:'本次静默',expired:'已失效'}[d.status])}</div>${facts([['实际尝试',d.attempts+' 次'],['平台回执',d.receipt || '未取得'],['更新时间',date(d.updated_at)]])}${d.error ? paragraph(d.error) : ''}${payload('投递尝试记录',d.history,d.id+':attempts')}</div>`).join('')}</div></article>`).join(''));
    } else {
    html += section('结果通知', r.notifications.length ? r.notifications.map(n => `<article class="execution-delivery"><div class="step-heading"><b>飞书</b>${badge(n.status)}</div>${facts([['发送尝试', n.attempts + ' 次'], ['更新时间', date(n.updated_at)], ['消息标识', n.message_id || '尚未取得']])}${paragraph(n.text)}${n.error ? paragraph(n.error) : ''}</article>`).join('') : paragraph(r.kind === 'auto' ? '这条历史链路尚未关联独立的渠道回执。小鱼已有主动反馈能力，此处不据此推断是否已说话。' : '本次没有生成飞书投递记录。桌面主动反馈由小鱼原有链路处理，尚未关联到此回执。'));
    }
    const verification = r.verification || 'not_verified';
    html += section('验收', facts([['结果判定', {accepted:'已记录验收通过',rejected:'验收未通过',round_finished:'仅完成本轮，目标未验收',result_recorded:'结果已记录，目标未验收',not_verified:'尚未验收'}[verification] || verification]]) + (r.runtime?.verifications || []).map(v => `<article class="execution-delivery">${badge(v.status,v.status==='accepted'?'验收通过':'验收未通过')}${paragraph(v.evidence)}<p class="sub">${escapeHTML(v.actor)} · ${date(v.created_at)}</p></article>`).join('') + (r.runtime && r.status !== 'running' ? `<button class="button secondary compact" data-record-verify="${escapeHTML(r.id)}">记录验收结果</button>` : ''));
    if (r.model_attempts?.length) html += section('模型尝试', payload('查看实际尝试', r.model_attempts, 'attempts'));
    if (r.warnings.length) html += section('记录范围', r.warnings.map(paragraph).join(''));
    return html;
  }

  async function open(id, polling = false) {
    if (!polling) { active = id; lastMarkup = null; ++revision;openDetail('执行过程','<div class="detail-loading" role="status"><span class="loading-indicator" aria-hidden="true"></span>正在读取执行记录…</div>'); }
    const request = revision;
    detailBusy = true;
    try {
      const r = await api('/api/activity/' + encodeURIComponent(id));
      if (request !== revision || active !== id || (polling && (!$('#detail-dialog').open || $('#detail-title').textContent !== '执行过程'))) return;
      const markup = detailMarkup(r);
      if (polling && markup === lastMarkup) return;
      const expanded = new Set([...document.querySelectorAll('#detail-content details[open]')].map(n => n.dataset.evidence));
      const focused = document.activeElement?.closest('#detail-content details')?.dataset.evidence;
      const scroll = $('#detail-dialog').scrollTop, innerScroll = $('#detail-content').scrollTop;
      openDetail('执行过程', markup);
      lastMarkup = markup;
      if (polling) { document.querySelectorAll('#detail-content details').forEach(n => { n.open = expanded.has(n.dataset.evidence); if (focused && n.dataset.evidence === focused) n.querySelector('summary')?.focus({preventScroll:true}); }); $('#detail-dialog').scrollTop = scroll; $('#detail-content').scrollTop = innerScroll; }
    } catch (error) { if (request === revision && active===id && !polling && $('#detail-dialog').open) openDetail('执行过程',`<div class="detail-error" role="alert"><p>${escapeHTML(error.message)}</p><button class="button secondary" data-record="${escapeHTML(id)}">重新加载</button></div>`); }
    finally { detailBusy = false; }
  }

  document.addEventListener('click', async event => {
    const record = event.target.closest('[data-record]');
    if (record) { open(record.dataset.record); return; }
    const copy = event.target.closest('[data-record-copy]');if(copy){try{const url=new URL('/',location.origin);url.searchParams.set('view','activity');url.searchParams.set('execution',copy.dataset.recordCopy);await copyText(url.href);notice('执行记录链接已复制。');}catch{notice('复制未成功，请稍后重试。',true);}return;}
    const verify = event.target.closest('[data-record-verify]');
    if (verify) { $('#verification-id').value = verify.dataset.recordVerify; $('#verification-evidence').value = ''; $('#verification-status').value = 'accepted'; $('#verification-dialog').showModal(); return; }
    const stop = event.target.closest('[data-record-stop]');
    if (!stop || stop.disabled) return;
    const id = stop.dataset.recordStop;
    const description = id.startsWith('auto:') ? '停止整个 AI 任务及其后续轮次？执行进程会在检测到停止请求后退出。' : '取消该任务？进行中的只读调用可能稍后结束，结果不会再生成通知。';
    if (!await askConfirm(description, '确认停止')) return;
    stop.disabled = true;
    try { const result = await api('/api/activity/cancel', {id}); notice(result.message); await open(id); await refreshList(); }
    catch (error) { notice(error.message, true); stop.disabled = false; }
  });
  $('#verification-form').addEventListener('submit', async event => {
    event.preventDefault(); const button = $('#verification-save');if(button.disabled)return;button.disabled = true;
    try { const id = $('#verification-id').value; await api('/api/activity/verify', {id,accepted:$('#verification-status').value==='accepted',evidence:$('#verification-evidence').value}); $('#verification-dialog').close(); await open(id); notice('验收依据已保存。'); }
    catch(error) { notice(error.message,true); } finally { button.disabled=false; }
  });
  $('#detail-dialog').addEventListener('close', () => {
    // A queued close event may arrive after the next detail has already opened.
    if ($('#detail-dialog').open) return;
    active = null;
    ++revision;
  });
  for (const id of ['activity-kind', 'activity-status']) $('#' + id).addEventListener('change', refreshList);
  $('#activity-search').addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(refreshList, 250); });
  $('#activity-refresh').addEventListener('click', ()=>refreshList(true));
  document.addEventListener('workbench:view', event => { if (event.detail.view === 'activity') refreshList(); });
  setInterval(() => {
    if (document.hidden) return;
    if (currentView === 'activity' && !listBusy) refreshList();
    if (active && !detailBusy && $('#detail-dialog').open && $('#detail-title').textContent === '执行过程') open(active, true);
  }, 5000);
  window.ExecutionRecords = {open, refresh: refreshList};
  if (currentView === 'activity') refreshList();
})();
