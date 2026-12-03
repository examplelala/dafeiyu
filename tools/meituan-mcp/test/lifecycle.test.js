'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {BrowserLifecycle}=require('../lifecycle');
const delay=ms=>new Promise(r=>setTimeout(r,ms));

test('idle collection closes only the two explicitly owned contexts',async()=>{
  let mt=0,dp=0,user=0;
  const unrelated={close:async()=>user++};
  const contexts={mt:{close:async()=>mt++},dp:{close:async()=>dp++}};
  const owner=new BrowserLifecycle(contexts,{idleMs:20});
  await owner.use('mt',async()=>{});await owner.use('dp',async()=>{});
  await delay(60);
  assert.equal(mt,1);assert.equal(dp,1);assert.equal(user,0);
  assert.equal(contexts.mt,null);assert.equal(contexts.dp,null);assert.ok(unrelated.close);
});

test('active and queued calls are never interrupted by cleanup',async()=>{
  let closed=0,release;const contexts={mt:{close:async()=>closed++}};
  const owner=new BrowserLifecycle(contexts,{idleMs:15});
  const running=owner.use('mt',()=>new Promise(r=>release=r));
  await delay(30);assert.equal((await owner.close('mt')).busy,true);assert.equal(closed,0);
  release();await running;await delay(45);assert.equal(closed,1);
  let busy=true;contexts.mt={close:async()=>closed++};
  const queued=new BrowserLifecycle(contexts,{idleMs:15,isBusy:()=>busy});
  await queued.use('mt',async()=>{});await delay(30);assert.equal(closed,1);
  busy=false;await delay(40);assert.equal(closed,2);
});

test('a new operation waits for context close to finish before opening its profile',async()=>{
  let release;const contexts={mt:{close:()=>new Promise(r=>release=r)}};
  const owner=new BrowserLifecycle(contexts,{idleMs:50});
  const closing=owner.close('mt');let started=false;
  const query=owner.use('mt',async()=>{started=true;});
  await delay(5);assert.equal(started,false);release();await closing;await query;assert.equal(started,true);
});

test('close failures retain ownership and do not claim success',async()=>{
  const ctx={close:async()=>{throw new Error('busy browser');}};
  const contexts={mt:ctx};const owner=new BrowserLifecycle(contexts,{idleMs:50});
  assert.equal((await owner.close('mt')).error,'browser_close_failed');assert.equal(contexts.mt,ctx);
});

test('a query reuses the browser within its idle window and resets that window',async()=>{
  let closed=0;const contexts={mt:{close:async()=>closed++}};
  const owner=new BrowserLifecycle(contexts,{idleMs:50});
  await owner.use('mt',async()=>{});await delay(30);await owner.use('mt',async()=>{});
  await delay(30);assert.equal(closed,0);await delay(40);assert.equal(closed,1);
});
