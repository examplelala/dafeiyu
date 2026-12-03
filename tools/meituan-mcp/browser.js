'use strict';

// Shared browser ownership, observation, deadlines and platform queues.
const { ToolError, failure, PlatformQueue } = require('./reliability');
const { BrowserLifecycle } = require('./lifecycle');
const { PROFILES } = require('./config');

function loadPlaywright() {
  if (process.env.MEITUAN_PLAYWRIGHT_MODULE) return require(process.env.MEITUAN_PLAYWRIGHT_MODULE);
  try { return require('playwright'); } catch (_) {}
  return require('F:/qwengate/node_modules/playwright');
}

function createBrowserRuntime({ profiles = PROFILES, network = {} } = {}) {
  let pw;
  const queue = new PlatformQueue();
  const observations = new WeakMap();
  const requestPhases = new WeakMap();
  const contexts = { mt: null, dp: null };
  const lifecycle = new BrowserLifecycle(contexts, {
    idleMs: Number(process.env.MEITUAN_BROWSER_IDLE_MS || 15000),
    isBusy: platform => queue.state(platform).pending > 0,
  });

  async function context(platform, timeout = 20000) {
    const live = contexts[platform];
    if (live) {
      try { live.pages(); return live; } catch (_) { contexts[platform] = null; }
    }
    const cfg = profiles[platform];
    pw = pw || loadPlaywright();
    const ctx = await pw.chromium.launchPersistentContext(cfg.dir, { ...cfg.opts, timeout });
    ctx.on('close', () => { if (contexts[platform] === ctx) contexts[platform] = null; });
    contexts[platform] = ctx;
    return ctx;
  }

  async function page(platform, timeout) {
    const observer = network[platform] || {};
    const ctx = await context(platform, timeout);
    const pages = ctx.pages();
    const p = pages.find(p => !p.isClosed()) || await ctx.newPage();
    if (!observations.has(p)) {
      observations.set(p, freshObservation(platform));
      p.on('request', r => {
        const state = observations.get(p);
        requestPhases.set(r, { state, phase: state.phase });
      });
      p.on('response', r => {
        const observed = requestPhases.get(r.request()) || {state:observations.get(p),phase:observations.get(p).phase};
        const state = observed.state, u = new URL(r.url());
        if (!/\.(?:meituan|dianping)\.com$/.test(u.hostname) && !/^(?:meituan|dianping)\.com$/.test(u.hostname)) return;
        const phase = observed.phase;
        const critical = (r.request().isNavigationRequest() && r.request().frame() === p.mainFrame()) || !!observer.isDataPath?.(u.pathname);
        if (!critical) return;
        state.responses.push({ phase, path: u.pathname, status: r.status(), critical });
        if (state.responses.length > 80) state.responses.shift();
        if (r.status() !== 200) return;
        const task = (async () => {
          try {
            const body = await r.json();
            observer.readResponse?.(state, phase, u.pathname, body);
            if (body && typeof body.code === 'number' && body.code !== 0) {
              state.apiErrors.push({ phase, code: body.code });
            }
          } catch (_) {} // HTML navigation responses are expected.
        })();
        state.pending.add(task);
        task.finally(() => state.pending.delete(task));
      });
      p.on('requestfailed', r => {
        const observed = requestPhases.get(r) || {state:observations.get(p),phase:observations.get(p).phase};
        const state = observed.state, u = new URL(r.url());
        if ((r.isNavigationRequest() && r.frame() === p.mainFrame()) || observer.isDataPath?.(u.pathname)) {
          state.failures.push({ phase: observed.phase, path: u.pathname, error: r.failure()?.errorText, critical: true });
        }
      });
    }
    return p;
  }

  function freshObservation(platform) {
    return { phase: '', responses: [], failures: [], apiErrors: [], pending: new Set(),
      ...network[platform]?.initialState?.() };
  }

  function diagnostic(p) {
    const s = observations.get(p);
    return { responses: s.responses, failed_requests: s.failures, api_errors: s.apiErrors };
  }

  async function checkPage(p, phase) {
    const s = observations.get(p);
    await Promise.allSettled([...s.pending]);
    const text = await p.evaluate(() => document.body?.innerText.slice(0, 5000) || '');
    const error = failure({ url: p.url(), text, responses: s.responses, failures: s.failures }, phase);
    if (error) { error.details.diagnostics = diagnostic(p); throw error; }
    if (s.apiErrors.some(e => e.phase === phase)) {
      throw new ToolError('upstream_error', '平台数据接口返回业务错误，未当成空结果。', { diagnostics: diagnostic(p) });
    }
    return text;
  }

  async function navigate(p, url, phase) {
    observations.get(p).phase = phase;
    try { await p.goto(url, { waitUntil: 'domcontentloaded', timeout: 25000 }); }
    catch (e) {
      await checkPage(p, phase);
      throw new ToolError('network_error', '页面导航失败或超时。', { diagnostics: diagnostic(p) });
    }
  }

  function run(platform, operation, args, fn) {
    return queue.run(platform, operation, args, job => lifecycle.use(platform, async () => {
      const p = await page(platform, Math.max(1, Math.min(20000, job.deadline-Date.now())));
      job.page = p;
      if (job.expired) { await p.close(); throw new ToolError('timeout', '浏览器启动时查询已超时。'); }
      observations.set(p, freshObservation(platform));
      const result = await fn(p);
      return { ...result, queried_at: new Date().toISOString(), diagnostics: diagnostic(p) };
    }));
  }

  async function waitFor(page, selector, timeout = 15000) {
    try { await page.waitForSelector(selector, { timeout }); return true; } catch (_) { return false; }
  }

  return { queue, contexts, lifecycle, page, run, observations, diagnostic, checkPage, navigate, waitFor };
}

module.exports = { createBrowserRuntime };
