'use strict';

class ToolError extends Error {
  constructor(code, message, details = {}) {
    super(message);
    this.code = code;
    this.details = details;
  }
}

function coordinates(args) {
  if (args.lat == null && args.lng == null) {
    throw new ToolError('needs_location', '需要明确的查询坐标；请先读取有效共享位置或询问用户，不能使用默认学校地址。');
  }
  if (typeof args.lat !== 'number' || !Number.isFinite(args.lat) || Math.abs(args.lat) > 90 ||
      typeof args.lng !== 'number' || !Number.isFinite(args.lng) || Math.abs(args.lng) > 180) {
    throw new ToolError('invalid_arguments', 'lat/lng 必须同时提供有效数值坐标。');
  }
  return { lat: args.lat, lng: args.lng };
}

function limit(value) {
  if (value == null) return 20;
  if (!Number.isInteger(value) || value < 1 || value > 40) {
    throw new ToolError('invalid_arguments', 'limit 必须是 1–40 的整数。');
  }
  return value;
}

function keyword(value) {
  if (typeof value !== 'string' || !value.trim() || value.length > 120) {
    throw new ToolError('invalid_arguments', '请提供 1–120 字的 keyword。');
  }
  return value.trim();
}

function shopUrl(value) {
  let u;
  try { u = new URL(value); } catch (_) {}
  if (!u || u.protocol !== 'https:' || u.hostname !== 'www.dianping.com' ||
      u.port || u.username || u.password || !/^\/shop\/[A-Za-z0-9_-]+\/?$/.test(u.pathname)) {
    throw new ToolError('invalid_arguments', 'shop_url 必须是 https://www.dianping.com/shop/店铺编号。');
  }
  return u.origin + u.pathname;
}

function cityId(value) {
  if (value == null) throw new ToolError('needs_city', '点评按城市搜索，请明确城市并传 city_id；不能默认成都。');
  if (!Number.isInteger(value) || value <= 0 || value > 100000) {
    throw new ToolError('invalid_arguments', 'city_id 必须是有效的正整数。');
  }
  return value;
}

function failure({ url = '', text = '', responses = [], failures = [] }, phase) {
  const events = responses.filter(r => r.phase === phase && r.critical);
  const errors = failures.filter(r => r.phase === phase && r.critical);
  if (/verify\.|\/verify(?:\/|\?)|captcha|yoda\.|sec\.dianping/.test(url) || /滑动.*验证|拖动.*滑块|请输入.*验证码|安全验证|访问验证/.test(text)) {
    return new ToolError('verification_required', '平台要求人工验证，已停止自动重试。');
  }
  if (/account\.dianping|\/mlogin|\/login(?:\/|\?|$)/.test(url) || /扫码登录后|登录后查看/.test(text)) {
    return new ToolError('login_required', '登录已失效或页面要求登录，请在对应 Windows 浏览器窗口登录后再查。');
  }
  const blocked = events.find(e => [403, 418, 429].includes(e.status));
  if (blocked || /403 Forbidden|访问过于频繁|请求过于频繁|操作过于频繁/.test(text)) {
    return new ToolError('platform_restricted', '平台限制了本次查询，已停止重载；这不等于账号被封禁。', { http_status: blocked?.status });
  }
  if (events.some(e => e.status >= 500) || errors.length || /网络.*不给力|网络异常|网络连接失败|ERR_(?:CONNECTION|PROXY|NAME|TUNNEL)/.test(text)) {
    return new ToolError('network_error', '网页或数据请求失败，请查看本次网络诊断；未将失败当成没有商家。');
  }
  return null;
}

// Time includes queue wait. Closing only the operation's page interrupts a slow
// navigation; the queue stays occupied until the handler actually settles.
class PlatformQueue {
  constructor({ maxPending = 3, cooldownMs = 60000, now = Date.now } = {}) {
    this.maxPending = maxPending;
    this.cooldownMs = cooldownMs;
    this.now = now;
    this.states = new Map();
  }
  state(platform) {
    if (!this.states.has(platform)) this.states.set(platform, { tail: Promise.resolve(), pending: 0, blockedUntil: 0, inFlight: new Map() });
    return this.states.get(platform);
  }
  run(platform, operation, args, fn) {
    const s = this.state(platform), now = this.now();
    const fingerprint = operation + ':' + JSON.stringify(Object.fromEntries(Object.entries(args).filter(([k])=>k !== '_timeout_ms').sort(([a],[b])=>a.localeCompare(b))));
    if (s.inFlight.has(fingerprint)) return s.inFlight.get(fingerprint);
    const gate = `${platform}:${operation}`;
    const block = this.state(gate);
    if (block.blockedUntil > now) return Promise.reject(new ToolError('cooldown', '该查询正在冷却，请稍后再试；未重新访问平台。', { retry_after_seconds: Math.ceil((block.blockedUntil - now) / 1000) }));
    if (s.pending >= this.maxPending) return Promise.reject(new ToolError('busy', '同平台查询正在排队，请等待现有查询完成。'));
    const requested = args._timeout_ms ?? 60000;
    if (!Number.isFinite(requested) || requested < 100 || requested > 60000) return Promise.reject(new ToolError('invalid_arguments', '_timeout_ms 必须为 100–60000 毫秒。'));
    const deadline = now + requested;
    s.pending++;
    let completion = Promise.resolve();
    const next = s.tail.then(async () => {
      if (this.now() >= deadline) throw new ToolError('timeout', '请求排队时已超时，未访问平台。');
      if (block.blockedUntil > this.now()) throw new ToolError('cooldown', '前一个请求触发限制，已跳过排队请求。');
      const job = { deadline, page: null, expired: false, operation };
      let timer;
      const task = Promise.resolve().then(() => fn(job));
      completion = task.catch(() => {});
      // Register settlement handling before racing so a timed out task never
      // becomes an unhandled rejection, nor overlaps the following operation.
      try {
        return await Promise.race([task, new Promise((_, reject) => {
          timer = setTimeout(() => {
            job.expired = true;
            if (job.page) job.page.close().catch(() => {});
            reject(new ToolError('timeout', '查询超时，已停止本次页面操作；结果未确认。'));
          }, Math.max(1, deadline - this.now()));
        })]);
      } catch (e) {
        if (['platform_restricted', 'verification_required', 'login_required'].includes(e.code)) block.blockedUntil = this.now() + this.cooldownMs;
        throw e;
      } finally {
        clearTimeout(timer);
      }
    });
    s.inFlight.set(fingerprint, next);
    s.tail = next.catch(() => {}).then(() => completion).finally(() => { s.pending--; s.inFlight.delete(fingerprint); });
    return next;
  }
  summary() {
    return [...this.states].filter(([k]) => !k.includes(':')).map(([platform,s]) => ({ platform, pending: s.pending }));
  }
}

module.exports = { ToolError, coordinates, limit, keyword, shopUrl, cityId, failure, PlatformQueue };
