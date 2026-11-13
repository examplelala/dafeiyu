'use strict';
// A full-screen tank: two video layers crossfade between idle, random actions and clicks.
(() => {
  const $ = selector => document.querySelector(selector);
  const token = $('meta[name=reminder-token]').content;
  const stage = $('#fish-stage'), bubble = $('#tank-bubble'), bubbleText = $('#tank-bubble-text'), hint = $('#tank-ready');
  const form = $('#tank-chat'), input = $('#tank-input'), send = $('#tank-send');
  const videos = [$('#fish-a'), $('#fish-b')], bubbleHost = $('#bubbles'), full = $('#tank-full');
  const squashHost = $('#fish-squash');

  const IDLE = '待机呼吸休闲', TURN = '东张西望';
  const CLICKS = [
    '点击回应-开心跃动', '点击回应-害羞惊讶', '点击回应-傲娇生气',
    '点击回应-挠痒咯咯笑', '点击回应-元气挥手'
  ];
  const ACTIONS = [
    '小幅度原地360度旋转展示', '原地专心玩魔方', '荡秋千', '蓝鲸现世', '鲸鱼吐泡泡特效',
    '放烟花', '原地跳跃抓碎头顶物品', '玩游戏气急败坏', '可爱宅舞', '轻快摇摆舞',
    '撸猫', '吃西瓜', '涮火锅', '吹笛子', '小提琴演奏', '照镜子', '被吓一跳',
    '超大伸懒腰', '写代码', '原地漂浮踏步', '蝴蝶蜜蜂环绕头顶开花', '变鸽子',
    '扑克魔术', '三球抛接', '抽陀螺', '骑木马', '轻快记录', '摇扇纳凉'
  ];
  const LINES = [
    '嗯？怎么啦～', '我在呢。', '戳我干嘛呀～', '今天也要开心哦。',
    '要不要一起玩？', '我一直在这儿陪着你。', '摸摸头～'
  ];
  const EXPAND = 'M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5';
  const COLLAPSE = 'M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5';

  const pick = list => list[Math.floor(Math.random() * list.length)];
  const asset = (name, hd = true) => (hd ? '/pet-hd/' : '/pet-assets/') + encodeURIComponent(name) + '.webm';
  const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;

  let front = 0, current = '', sequence = 0, busy = false;
  let bubbleTimer = 0, hideTimer = 0, fishName = '小鱼', bag = [], squashToken = 0;

  // Shuffle bag: every action appears once per cycle instead of random repeats.
  function nextAction() {
    if (!bag.length) {
      bag = ACTIONS.slice();
      for (let i = bag.length - 1; i > 0; i -= 1) {
        const j = Math.floor(Math.random() * (i + 1));
        [bag[i], bag[j]] = [bag[j], bag[i]];
      }
    }
    return bag.pop();
  }

  // Same Q-elastic squash as the desktop pet: 220ms, anchored at the feet.
  function squashScale(u, depth = .55) {
    if (u < .45) {
      const p = u / .45;
      return 1 - (1 - depth) * p * p;
    }
    const p = (u - .45) / .55, c1 = 1.70158, c3 = c1 + 1;
    const f = 1 + c3 * Math.pow(p - 1, 3) + c1 * Math.pow(p - 1, 2);
    return Math.min(1.12, depth + (1 - depth) * Math.max(f, 0));
  }

  function squash() {
    if (reduceMotion) return;
    const token = ++squashToken, t0 = performance.now();
    const step = () => {
      if (token !== squashToken) return;
      const u = Math.min((performance.now() - t0) / 220, 1);
      squashHost.style.transform = 'scaleY(' + squashScale(u) + ')';
      if (u < 1) requestAnimationFrame(step);
      else squashHost.style.transform = '';
    };
    requestAnimationFrame(step);
  }

  // The desktop pet chains clips at their boundaries with a short crossfade.
  // Idle 10%, turn 10%, otherwise a shuffled action (no mid-clip cuts).
  function advance() {
    if (document.hidden) return;
    const roll = Math.random() * 100;
    if (roll < 10) play(IDLE);
    else if (roll < 20) play(TURN);
    else play(nextAction());
  }

  function play(clip, { sd = false, after = null, bump = false } = {}) {
    if (!clip) return;
    const my = ++sequence;
    const previous = videos[front], next = videos[1 - front];
    let revealed = false;
    const reveal = () => {
      if (revealed || my !== sequence) return;
      revealed = true;
      next.classList.add('on');
      previous.classList.remove('on');
      front = 1 - front;
      current = clip;
      const started = next.play();
      if (started) started.catch(() => {});
      if (bump) squash();
      next.onended = () => {
        if (my !== sequence) return;
        if (after) play(after);
        else advance();
      };
      setTimeout(() => { if (my === sequence) previous.pause(); }, 260);
    };
    next.onended = null;
    next.oncanplay = reveal;
    next.onerror = () => {
      if (my !== sequence) return;
      if (!sd) play(clip, { sd: true, after, bump });
      else if (clip !== IDLE) {
        if (after) play(after);
        else play(IDLE);
      }
    };
    next.loop = false;
    next.src = asset(clip, !sd);
    next.load();
  }

  // The desktop pet is an always-on-top window that would swallow clicks on
  // the tank, so ask the workbench to tuck it away while this page is in front.
  let petTucked = false;
  function setPetTucked(tucked) {
    if (tucked === petTucked) return;
    petTucked = tucked;
    fetch('/api/pet/' + (tucked ? 'hide' : 'show'), {
      method: 'POST',
      headers: { 'X-Reminder-Token': token },
      keepalive: !tucked
    }).catch(() => {});
  }

  function say(text, duration = 5600) {
    clearTimeout(bubbleTimer);
    clearTimeout(hideTimer);
    bubbleText.textContent = text;
    bubbleText.scrollTop = 0;
    bubble.hidden = false;
    requestAnimationFrame(() => bubble.classList.add('show'));
    if (duration > 0) {
      bubbleTimer = setTimeout(() => {
        bubble.classList.remove('show');
        hideTimer = setTimeout(() => { bubble.hidden = true; }, 240);
      }, duration);
    }
  }

  function plain(text) {
    return String(text || '')
      .replace(/```[\s\S]*?```/g, '（代码略）')
      .replace(/`([^`]+)`/g, '$1')
      .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
      .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
      .replace(/^#{1,6}\s+/gm, '')
      .replace(/[*_~]{1,3}([^*_~]+)[*_~]{1,3}/g, '$1')
      .replace(/^\s*[-*+]\s+/gm, '· ')
      .trim();
  }

  async function api(path, body) {
    const response = await fetch('/api/fish/' + path, {
      method: body === undefined ? 'GET' : 'POST',
      headers: {
        'X-Reminder-Token': token,
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' })
      },
      ...(body === undefined ? {} : { body: JSON.stringify(body) })
    });
    let data;
    try { data = await response.json(); }
    catch { throw Error('服务暂时不可用，请稍后重试。'); }
    if (!response.ok || data.ok === false) {
      throw Error(typeof data.error === 'string' ? data.error : data.message || '小鱼暂时没能完成这一步');
    }
    return data;
  }

  function updateSend() {
    send.disabled = busy || !input.value.trim();
    send.textContent = busy ? '…' : '发送';
    send.setAttribute('aria-busy', String(busy));
  }

  function makeBubbles() {
    if (reduceMotion) return;
    for (let i = 0; i < 16; i += 1) {
      const b = document.createElement('span');
      const size = 4 + Math.random() * 14;
      b.style.cssText = 'left:' + (Math.random() * 100).toFixed(2) + '%;width:' + size.toFixed(1) +
        'px;height:' + size.toFixed(1) + 'px;animation-duration:' + (12 + Math.random() * 15).toFixed(1) +
        's;animation-delay:' + (-Math.random() * 24).toFixed(1) + 's;--sway:' +
        (Math.random() * 70 - 35).toFixed(1) + 'px';
      bubbleHost.append(b);
    }
  }

  // The tank responds to taps with a small reaction and a spoken-looking line.
  stage.addEventListener('click', () => {
    play(pick(CLICKS), { after: IDLE, bump: true });
    say(pick(LINES));
  });

  // Muted autoplay should start on its own; this rescues autoplay-blocked browsers.
  document.addEventListener('pointerdown', () => {
    videos.forEach(video => {
      if (video.classList.contains('on') && video.paused) {
        const started = video.play();
        if (started) started.catch(() => {});
      }
    });
  }, { passive: true });
  videos.forEach(video => video.addEventListener('playing', () => hint.classList.add('gone'), { once: true }));

  input.addEventListener('input', updateSend);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    const text = input.value.trim();
    if (!text) return;
    busy = true;
    input.value = '';
    updateSend();
    say('让我想想…', 0);
    try {
      await api('chat', { text });
      let reply = '';
      try {
        const data = await api('history');
        const rows = data.messages || [];
        const last = [...rows].reverse().find(row => row.role !== 'user' && String(row.content || '').trim());
        reply = last ? plain(last.content) : '';
      } catch {}
      if (reply.length > 1600) reply = reply.slice(0, 1600) + '…';
      say(reply || '我听到啦～', reply.length > 260 ? 18000 : 9000);
      play(pick(CLICKS), { after: IDLE });
    } catch (error) {
      if (!input.value) input.value = text;
      say(error.message || '刚才没连上，再说一次好吗？', 9000);
    } finally {
      busy = false;
      updateSend();
      input.focus({ preventScroll: true });
    }
  });

  if (!document.documentElement.requestFullscreen) full.hidden = true;
  full.addEventListener('click', async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch {}
  });
  document.addEventListener('fullscreenchange', () => {
    const on = Boolean(document.fullscreenElement);
    full.querySelector('path').setAttribute('d', on ? COLLAPSE : EXPAND);
    full.title = on ? '退出全屏' : '全屏';
    full.setAttribute('aria-label', full.title);
  });

  document.addEventListener('visibilitychange', () => {
    setPetTucked(!document.hidden);
    videos.forEach(video => {
      if (document.hidden) video.pause();
      else if (video.classList.contains('on')) {
        const started = video.play();
        if (started) started.catch(() => {});
      }
    });
  });
  window.addEventListener('pagehide', () => setPetTucked(false));
  window.addEventListener('pageshow', event => {
    if (event.persisted) setPetTucked(!document.hidden);
  });

  if (!document.hidden) setPetTucked(true);
  makeBubbles();
  updateSend();
  play(IDLE);
  setTimeout(() => {
    if (!bubble.classList.contains('show')) say('我在这儿～ 点我一下，或者和我说句话。', 7000);
  }, 1600);

  api('state')
    .then(data => {
      fishName = data.memory?.name || fishName;
      document.title = '鱼缸 · ' + fishName;
      stage.setAttribute('aria-label', fishName + '在鱼缸里游来游去，点一下会有回应');
    })
    .catch(() => {});
})();
