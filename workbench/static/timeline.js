'use strict';
// Read-only future timeline. Business state remains owned by items, tasks and runs.
(() => {
  const root = document.querySelector('#timeline');
  if (!root) return;
  let days = 30, filter = 'all', busy = false, revision = 0, data = null;
  const typeLabels = {
    item_deadline: '事项截止',
    item_reminder: '事项提醒',
    schedule: '周期计划',
    work_task: '定时任务',
    auto_task: 'AI 任务'
  };
  const statusLabels = {
    open: '跟进中', deferred: '已暂缓', scheduled: '已安排', legacy: '已安排',
    pending: '等待执行', ready: '已就绪', running: '执行中', retry: '等待重试',
    paused: '已暂停', enabled: '已启用', disabled: '已关闭'
  };
  const filterKinds = {
    items: ['item_deadline', 'item_reminder'],
    tasks: ['schedule', 'work_task', 'auto_task']
  };
  const taipei = 'Asia/Taipei';

  function dayKey(value) {
    const parts = new Intl.DateTimeFormat('en-US', {
      timeZone: taipei, year: 'numeric', month: '2-digit', day: '2-digit'
    }).formatToParts(new Date(value));
    const pick = type => parts.find(part => part.type === type)?.value || '';
    return pick('year') + '-' + pick('month') + '-' + pick('day');
  }
  const timeLabel = value => new Intl.DateTimeFormat('zh-CN', {
    timeZone: taipei, hour: '2-digit', minute: '2-digit', hour12: false
  }).format(new Date(value));
  const dayLabel = value => new Intl.DateTimeFormat('zh-CN', {
    timeZone: taipei, month: 'long', day: 'numeric', weekday: 'long'
  }).format(new Date(value));
  function relation(value) {
    return ReminderTime.relative(value);
  }
  function statusBadge(event) {
    if (!event.status) return '';
    return badge(event.status, statusLabels[event.status] || event.status);
  }
  function titleMarkup(event) {
    const id = escapeHTML(event.link_id);
    const title = escapeHTML(event.title);
    if (event.link_kind === 'item') return `<button class="record-title" data-item="${id}">${title}</button>`;
    if (event.link_kind === 'auto') return `<button class="record-title" data-auto-detail="${id}">${title}</button>`;
    return `<button class="record-title" data-definition="${id}">${title}</button>`;
  }
  function filtered() {
    if (filter === 'all') return data?.events || [];
    const kinds = filterKinds[filter] || [];
    return (data?.events || []).filter(event => kinds.includes(event.kind));
  }
  function render() {
    const events = filtered();
    const total = data?.total ?? 0;
    $('#timeline-count').textContent = data
      ? `${events.length} 个事件${total > (data.events || []).length ? ` / 共 ${total} 个` : ''}`
      : '读取失败';
    if (!events.length) {
      paint('#timeline-body', '<div class="timeline-empty"><b>这个范围里没有安排</b><p>未来的事项截止、提醒和定时任务会出现在这里。</p></div>');
      return;
    }
    const groups = new Map();
    for (const event of events) {
      const key = dayKey(event.at);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(event);
    }
    const today = dayKey(new Date().toISOString());
    const tomorrowDate = new Date();
    tomorrowDate.setDate(tomorrowDate.getDate() + 1);
    const tomorrow = dayKey(tomorrowDate.toISOString());
    paint('#timeline-body', [...groups.entries()].map(([key, rows], index) => {
      const date = rows[0].at;
      const relationLabel = key === today ? '今天' : key === tomorrow ? '明天' : '';
      return `<section class="timeline-day" aria-labelledby="timeline-day-${index}">
        <div class="timeline-day-head"><h2 id="timeline-day-${index}">${escapeHTML(dayLabel(date))}</h2>${relationLabel ? `<span>${relationLabel}</span>` : ''}<small>${rows.length} 项</small></div>
        <div class="timeline-events">${rows.map(event => `<article class="timeline-event ${escapeHTML(event.kind)}">
          <div class="timeline-time"><b>${escapeHTML(timeLabel(event.at))}</b><span>${escapeHTML(relation(event.at))}</span></div>
          <div class="timeline-event-card">
            <div class="timeline-event-head"><span class="timeline-kind">${escapeHTML(typeLabels[event.kind] || event.kind)}</span>${statusBadge(event)}</div>
            <div class="timeline-title-row">${titleMarkup(event)}${event.item_id && event.link_kind !== 'item' ? `<button class="text-button" data-item="${escapeHTML(event.item_id)}">关联事项</button>` : ''}</div>
            ${event.detail ? `<p class="timeline-detail">${escapeHTML(compactText(event.detail, 260))}</p>` : ''}
          </div>
        </article>`).join('')}</div>
      </section>`;
    }).join(''));
  }
  async function load(manual = false) {
    if (busy) return;
    busy = true;
    const request = ++revision;
    const button = $('#timeline-refresh');
    if (manual) { button.disabled = true; button.textContent = '刷新中…'; }
    if (!data) paint('#timeline-body', '<div class="timeline-loading"><span class="loading-indicator" aria-hidden="true"></span>正在整理时间线…</div>');
    try {
      const result = await api('/api/timeline?days=' + days);
      if (request !== revision) return;
      data = result;
      render();
    } catch (error) {
      if (request !== revision) return;
      $('#timeline-count').textContent = '读取失败';
      paint('#timeline-body', `<div class="timeline-empty error"><b>暂时无法读取时间线</b><p>${escapeHTML(error.message)}</p><button class="button secondary compact" id="timeline-retry">重新加载</button></div>`);
    } finally {
      if (request === revision) {
        busy = false;
        button.disabled = false;
        button.textContent = '刷新';
      }
    }
  }
  function setFilter(value) {
    filter = (filterKinds[value] || value === 'all') ? value : 'all';
    document.querySelectorAll('[data-timeline-filter]').forEach(button => {
      const active = button.dataset.timelineFilter === filter;
      button.classList.toggle('selected', active);
      button.setAttribute('aria-pressed', String(active));
    });
    render();
  }
  document.addEventListener('click', event => {
    const filterButton = event.target.closest('[data-timeline-filter]');
    if (filterButton) { setFilter(filterButton.dataset.timelineFilter); return; }
    if (event.target.closest('#timeline-retry')) load(true);
  });
  $('#timeline-range').addEventListener('change', event => {
    days = Number(event.target.value);
    data = null;
    load(true);
  });
  $('#timeline-refresh').addEventListener('click', () => load(true));
  document.addEventListener('workbench:view', event => {
    if (event.detail.view === 'timeline') load(false);
  });
  setInterval(() => {
    if (currentView === 'timeline' && !document.hidden) load(false);
  }, 60000);
  if (currentView === 'timeline') load(false);
})();
