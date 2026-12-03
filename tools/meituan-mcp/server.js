'use strict';

// MCP/HTTP transport composes independent platform adapters. Importing does not
// launch Chrome or listen; browser creation remains lazy and platform scoped.
const http = require('http');
const fs = require('fs');
const path = require('path');
const { VERSION, PORT, PROFILES } = require('./config');
const { createBrowserRuntime } = require('./browser');
const { createMeituanTools, meituanNetwork, locationResult, parseMtMenu, parseMtShops } = require('./platforms/meituan');
const { createDianpingTools, parseDpShops } = require('./platforms/dianping');
const runtime = createBrowserRuntime({ network: { mt: meituanNetwork } });
const { queue, lifecycle, page, contexts } = runtime;
const TOOLS = [...createMeituanTools(runtime), ...createDianpingTools(runtime)];
const lastResults = new Map();

function jsonrpc(id, result) { return { jsonrpc: '2.0', id, result }; }
function jsonrpcError(id, code, message) { return { jsonrpc: '2.0', id, error: { code, message } }; }

async function handle(msg) {
  if (!msg || typeof msg !== 'object' || Array.isArray(msg) || msg.jsonrpc !== '2.0' || typeof msg.method !== 'string') {
    return jsonrpcError(msg?.id ?? null, -32600, '无效 JSON-RPC 请求');
  }
  const { id, method, params } = msg;
  if (method === 'initialize') {
    return jsonrpc(id, {
      protocolVersion: '2025-03-26',
      capabilities: { tools: {} },
      serverInfo: { name: 'meituan-mcp', version: VERSION },
    });
  }
  if (method === 'notifications/initialized' || method === 'notifications/cancelled') return null;
  if (method === 'ping') return jsonrpc(id, {});
  if (method === 'tools/list') {
    return jsonrpc(id, { tools: TOOLS.map(t => ({ name: t.name, description: t.description, inputSchema: t.inputSchema })) });
  }
  if (method === 'tools/call') {
    const name = params && params.name;
    const args = (params && params.arguments) ?? {};
    const tool = TOOLS.find(t => t.name === name);
    if (!tool) return jsonrpcError(id, -32602, '未知工具：' + name);
    if (!args || typeof args !== 'object' || Array.isArray(args)) return jsonrpcError(id, -32602, 'arguments 必须是对象');
    const started = Date.now();
    try {
      const result = await tool.handler(args);
      recordResult(name, started, result.status || 'success', result.diagnostics);
      return jsonrpc(id, { content: [{ type: 'text', text: JSON.stringify(result, null, 2) }] });
    } catch (e) {
      const code = e.code || (String(e.message).includes('Executable doesn\'t exist') ? 'browser_unavailable' : 'browser_error');
      recordResult(name, started, code, e.details?.diagnostics);
      const messages = { browser_unavailable:'Chrome 或 Playwright 未安装，请检查本地浏览器配置。', browser_error:'浏览器操作失败或配置被占用；请查看本地诊断，不要连续重试。' };
      return { jsonrpc:'2.0', id, error:{code:-32000, message:messages[code] || e.message, data:{ error_code:code, ...(e.details || {}) }} };
    }
  }
  return jsonrpcError(id, -32601, '不支持的方法：' + method);
}

function recordResult(tool, started, status, diagnostics) {
  const record = { tool, status, at:new Date().toISOString(), duration_ms:Date.now()-started, diagnostics };
  lastResults.set(tool, record);
  try {
    const dir = path.join(__dirname,'.local');
    fs.mkdirSync(dir,{recursive:true});
    const file = path.join(dir,'diagnostics.jsonl');
    if (fs.existsSync(file) && fs.statSync(file).size > 1024*1024) {
      fs.rmSync(file+'.previous', {force:true});
      fs.renameSync(file, file+'.previous');
    }
    fs.appendFileSync(file, JSON.stringify(record)+'\n');
  } catch (_) {}
}

const server = http.createServer(async (req, res) => {
  const origin = req.headers.origin;
  if (origin) {
    let allowed = false;
    try { allowed = ['127.0.0.1','localhost','[::1]'].includes(new URL(origin).hostname); } catch (_) {}
    if (!allowed) { res.writeHead(403); res.end('Local clients only'); return; }
  }
  if (req.method === 'GET' && req.url === '/health') {
    res.writeHead(200,{'Content-Type':'application/json'});
    res.end(JSON.stringify({ok:true,version:VERSION,platforms:queue.summary(),browsers:lifecycle.summary(),last_results:[...lastResults.values()]}));
    return;
  }
  if (!['/mcp','/browsers/close'].includes(req.url)) { res.writeHead(404); res.end('Not found'); return; }
  if (req.method !== 'POST') { res.writeHead(405); res.end('POST only'); return; }
  if (!String(req.headers['content-type']).startsWith('application/json')) { res.writeHead(415); res.end('JSON required'); return; }
  const chunks = [];
  let bytes = 0;
  for await (const chunk of req) {
    bytes += chunk.length;
    if (bytes > 65536) { res.writeHead(413); res.end('Request too large'); return; }
    chunks.push(chunk);
  }
  const raw = Buffer.concat(chunks).toString('utf8');
  let msg;
  try { msg = JSON.parse(raw || '{}'); } catch (_) { res.writeHead(400); res.end('bad json'); return; }
  if (req.url === '/browsers/close') {
    if (!msg || typeof msg !== 'object' || Array.isArray(msg)) {
      res.writeHead(400);res.end('JSON object required');return;
    }
    const platforms=msg?.platforms ?? ['mt','dp'];
    if (!Array.isArray(platforms) || platforms.some(p=>!['mt','dp'].includes(p))) {
      res.writeHead(400);res.end('Invalid platforms');return;
    }
    const results=await Promise.all([...new Set(platforms)].map(p=>lifecycle.close(p)));
    const ok=results.every(r=>!r.busy&&!r.error);
    res.writeHead(ok?200:409,{'Content-Type':'application/json'});
    res.end(JSON.stringify({ok,results}));return;
  }
  try {
    const out = await handle(msg);
    if (out === null) { res.writeHead(202); res.end(); return; }
    const body = JSON.stringify(out);
    res.writeHead(200, { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) });
    res.end(body);
  } catch (e) {
    const body = JSON.stringify(jsonrpcError(msg?.id ?? null, -32603, '内部请求处理失败'));
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(body);
  }
});

if (require.main === module) server.listen(PORT, '127.0.0.1', () => {
  console.log('[meituan-mcp] listening on http://127.0.0.1:' + PORT + '/mcp');
  try { fs.writeFileSync(process.env.MEITUAN_MCP_PIDFILE || 'F:/temp/meituan-mcp.pid', String(process.pid)); } catch (_) {}
});

module.exports = { handle, server, page, contexts, PROFILES, TOOLS, locationResult, parseMtMenu, parseMtShops, parseDpShops, queue, lifecycle };
