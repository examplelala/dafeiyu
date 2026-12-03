'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const http=require('node:http');
const {server}=require('../server');
const {version}=require('../package.json');

test('HTTP transport handles health, invalid requests and cross-site browser calls without Chrome',async()=>{
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  const base=`http://127.0.0.1:${server.address().port}`;
  try {
    const health=await fetch(base+'/health');
    assert.equal(health.status,200);
    assert.equal((await health.json()).version,version);
    const cleaned=await fetch(base+'/browsers/close',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({platforms:['mt','dp']})});
    assert.equal(cleaned.status,200);assert.equal((await cleaned.json()).results.length,2);
    assert.equal((await fetch(base+'/unknown')).status,404);
    assert.equal((await fetch(base+'/mcp')).status,405);
    assert.equal((await fetch(base+'/mcp',{method:'POST',body:'{}'})).status,415);
    assert.equal((await fetch(base+'/mcp',{method:'POST',headers:{'Content-Type':'application/json',Origin:'https://other.example'},body:'{}'})).status,403);
    const post=body=>fetch(base+'/mcp',{method:'POST',headers:{'Content-Type':'application/json'},body});
    const init=await (await post(JSON.stringify({jsonrpc:'2.0',id:1,method:'initialize'}))).json();
    assert.equal(init.result.serverInfo.version,version);
    assert.equal((await post('not JSON')).status,400);
    assert.equal((await (await post('null')).json()).error.code,-32600);
    const missing=await (await post(JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/call',params:{name:'mt_nearby_food',arguments:{}}}))).json();
    assert.equal(missing.error.data.error_code,'needs_location');
    const body=Buffer.from(JSON.stringify({jsonrpc:'2.0',id:'中文边界🍜',method:'ping'}));
    const split=body.indexOf(Buffer.from('中'))+1;
    const decoded=await new Promise((resolve,reject)=>{
      const request=http.request(base+'/mcp',{method:'POST',headers:{'Content-Type':'application/json'}},response=>{
        const chunks=[];response.on('data',c=>chunks.push(c));response.on('end',()=>resolve(JSON.parse(Buffer.concat(chunks).toString('utf8'))));
      });
      request.on('error',reject);request.write(body.subarray(0,split));
      setTimeout(()=>request.end(body.subarray(split)),5);
    });
    assert.equal(decoded.id,'中文边界🍜');
    assert.equal((await post(' '.repeat(65537))).status,413);
  } finally {await new Promise(r=>server.close(r));}
});
