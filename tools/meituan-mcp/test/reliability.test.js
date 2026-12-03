'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { coordinates, limit, cityId, shopUrl, failure, PlatformQueue } = require('../reliability');
const { searchShops, menuData, mergeShopRows, reviewData } = require('../data');
const { handle, locationResult } = require('../server');
const delay = ms => new Promise(r=>setTimeout(r,ms));

test('missing, partial, nonfinite and out-of-range coordinates never become school defaults', () => {
  for (const args of [{},{lat:31},{lat:NaN,lng:107},{lat:Infinity,lng:107},{lat:91,lng:107},{lat:'31',lng:107},{lat:true,lng:107}]) {
    assert.throws(()=>coordinates(args));
  }
  assert.deepEqual(coordinates({lat:0,lng:0}),{lat:0,lng:0});
});

test('query limits reject zero, negative, fractional and oversized values', () => {
  for (const n of [0,-1,1.5,41,'3']) assert.throws(()=>limit(n));
  assert.equal(limit(),20); assert.equal(limit(40),40);
});

test('Dianping requires an explicit city; other cities remain intact', () => {
  assert.throws(()=>cityId(),e=>e.code==='needs_city');
  assert.equal(cityId(1),1);
  assert.throws(()=>cityId(-1));
});

test('shop URLs cannot navigate the logged-in browser to other sites or local files', () => {
  for (const url of ['file:///C:/secret','http://127.0.0.1/','https://www.dianping.com.evil.test/shop/1','https://evil.test@www.dianping.com/shop/1','https://www.dianping.com:88/shop/1','https://www.dianping.com/search']) assert.throws(()=>shopUrl(url));
  assert.equal(shopUrl('https://www.dianping.com/shop/ABC_12?tracking=foo'),'https://www.dianping.com/shop/ABC_12');
});

test('340km address drift is a failure even when the UI says it switched', () => {
  assert.throws(()=>locationResult({lat:31.21,lng:107.45},30.74,103.93,true),e=>e.code==='location_mismatch'&&e.details.location.switched);
  assert.throws(()=>locationResult(null,31,107,false),e=>e.code==='location_mismatch');
  assert.equal(locationResult({lat:31,lng:107},31,107,false).drift_m,0);
});

test('homepage 403 is not a search failure; search 403 is distinguishable from network failure', () => {
  const snapshot={responses:[{phase:'home',critical:true,status:403}],text:'网络不给力'};
  assert.equal(failure(snapshot,'home').code,'platform_restricted');
  assert.equal(failure({responses:snapshot.responses,text:'正常搜索结果'},'search'),null);
  assert.equal(failure({failures:[{phase:'search',critical:true,error:'net::ERR_NAME_NOT_RESOLVED'}]},'search').code,'network_error');
});

test('verification and login failure are distinguishable and do not assert account ban', () => {
  assert.equal(failure({url:'https://verify.meituan.com/v2/verify'},'search').code,'verification_required');
  assert.equal(failure({url:'https://account.dianping.com/login'},'dp-search').code,'login_required');
  assert.equal(failure({text:'暂无商家'},'home'),null);
});

test('same-browser calls cannot overlap while independent platforms can run', async () => {
  const q=new PlatformQueue(); let active=0, maximum=0; const order=[];
  const one=q.run('mt','search',{},async()=>{active++;maximum=Math.max(maximum,active);await delay(15);order.push('mt1');active--;});
  const two=q.run('mt','menu',{},async()=>{active++;maximum=Math.max(maximum,active);order.push('mt2');active--;});
  await q.run('dp','search',{},async()=>order.push('dp'));
  await Promise.all([one,two]);
  assert.equal(maximum,1);assert.deepEqual(order,['dp','mt1','mt2']);
});

test('403 cooling skips queued nearby calls but allows keyword searches', async () => {
  const {ToolError}=require('../reliability');let hits=0;
  const q=new PlatformQueue();
  const one=q.run('mt','nearby',{limit:1},async()=>{await delay(5);throw new ToolError('platform_restricted','restricted');});
  const two=q.run('mt','nearby',{limit:2},async()=>{hits++;});
  await assert.rejects(one,e=>e.code==='platform_restricted');
  await assert.rejects(two,e=>e.code==='cooldown');
  await assert.rejects(q.run('mt','nearby',{},async()=>{hits++;}),e=>e.code==='cooldown');
  await q.run('mt','search',{},async()=>{hits++;});
  assert.equal(hits,1);
});

test('expired queued jobs do not touch the browser and the queue recovers after failure', async () => {
  let now=0,hits=0;const q=new PlatformQueue({now:()=>now});
  const one=q.run('mt','search',{},async()=>{now=200;throw new Error('fail');});
  const two=q.run('mt','menu',{_timeout_ms:100},async()=>{hits++;});
  await assert.rejects(one);
  await assert.rejects(two,e=>e.code==='timeout');
  await q.run('mt','search',{},async()=>{hits++;});assert.equal(hits,1);
});

test('queue pressure has a bounded rejection instead of unlimited waiting', async () => {
  const q=new PlatformQueue({maxPending:1});let release;
  const one=q.run('mt','search',{keyword:'one'},()=>new Promise(r=>release=r));
  await assert.rejects(q.run('mt','search',{keyword:'two'},async()=>{}),e=>e.code==='busy');
  await delay(0); release();await one;
});

test('identical in-flight searches share one browser visit without caching later queries', async () => {
  const q=new PlatformQueue();let hits=0;
  const fn=async()=>{hits++;await delay(10);return {shops:[1]};};
  const a=q.run('mt','search',{keyword:'火锅',limit:3},fn);
  const b=q.run('mt','search',{limit:3,keyword:'火锅'},fn);
  assert.equal(a,b);await Promise.all([a,b]);assert.equal(hits,1);
  await delay(0);await q.run('mt','search',{keyword:'火锅',limit:3},fn);assert.equal(hits,2);
});

test('timeout closes only its page and the next job waits for cleanup', async () => {
  const q=new PlatformQueue();let stop,closed=0;
  const one=q.run('mt','search',{_timeout_ms:100},async job=>{
    job.page={close:async()=>{closed++;stop();}};
    await new Promise(r=>stop=r);await delay(5);
  });
  const two=q.run('mt','menu',{},async()=>{assert.equal(closed,1);});
  await assert.rejects(one,e=>e.code==='timeout');await two;
});

test('a slow cleanup cannot delay the timeout response or overlap the next browser job', async () => {
  const q=new PlatformQueue();let release,secondStarted=false;
  const one=q.run('mt','search',{_timeout_ms:100},async job=>{
    job.page={close:async()=>{}};
    await new Promise(r=>release=r);
  });
  const two=q.run('mt','menu',{},async()=>{secondStarted=true;});
  try {
    const outcome=await Promise.race([one.then(()=> 'unexpected',e=>e.code),delay(250).then(()=> 'late')]);
    assert.equal(outcome,'timeout');assert.equal(secondStarted,false);
  } finally {release();await two;}
});

test('search response projection preserves stable IDs without account or tracking fields', () => {
  const input={data:{module_list:[{string_data:'broken'},{string_data:JSON.stringify({poi_id_str:'shop_A',name:'示例分店',wm_poi_score:4.5,token:'DO_NOT_RETURN'})},{string_data:JSON.stringify({poi_id_str:'shop_A',name:'示例分店'})}]}};
  const rows=searchShops(input);assert.equal(rows.length,1);assert.equal(rows[0].poi_id,'shop_A');assert.ok(!JSON.stringify(rows).includes('DO_NOT_RETURN'));
  assert.equal(mergeShopRows([{name:'示例分店',distance:'500m'}],rows,3)[0].poi_id,'shop_A');
  assert.equal(mergeShopRows([{name:'示例分店'}],[...rows,{...rows[0],poi_id:'shop_B'}],3)[0].poi_id,null);
});

test('lazy response items merge with category metadata, retain variants and flag missing categories', () => {
  const food={id:1,tag:'a',name:'模拟商品',min_price:10,skus:[{id:11,price:10,origin_price:12,spec:'小份'},{id:12,price:18,spec:'大份'}]};
  const data=menuData({food_spu_tags:[{tag:'a',name:'模拟分类',product_count:2,spus:[food]},{tag:'b',name:'未加载分类',product_count:1,spus:[]}]},[food,{...food,id:2}]);
  assert.equal(data.categories[0].items.length,2);assert.equal(data.categories[0].items[0].skus.length,2);
  assert.equal(data.completeness.returned_items,2);assert.deepEqual(data.completeness.missing_categories,['未加载分类']);assert.equal(data.completeness.status,'partial');
});

test('invalid RPC and invalid tools return errors without loading Playwright', async () => {
  for(const input of [null,[],{}, {jsonrpc:'2.0',method:'tools/call',params:{name:'not_a_tool'}}]) assert.ok((await handle(input)).error);
  for(const [name,args,code] of [['mt_nearby_food',{},'needs_location'],['mt_shop_menu',{lat:31,lng:107,keyword:'火锅'},'needs_shop'],['dp_nearby_deals',{},'needs_city'],['dp_shop_deals',{shop_url:'http://127.0.0.1/'},'invalid_arguments']]) {
    const r=await handle({jsonrpc:'2.0',id:1,method:'tools/call',params:{name,arguments:args}});
    assert.equal(r.error.data.error_code,code);
  }
  const list=await handle({jsonrpc:'2.0',id:2,method:'tools/list'});assert.equal(list.result.tools.length,6);
});

test('review projection keeps scored public text and excludes labels and user accounts',()=>{
  const data=reviewData({data:{recordCount:297,shopScore:4.6,qualityScore:4.7,list:[
    {comment:'模拟好评',score:5,user_id:'PRIVATE_ACCOUNT'},
    {comment:'模拟差评',score:1,token:'PRIVATE_TOKEN'},
    {content:'好评(238)'},
  ]}},20);
  assert.equal(data.reviews.length,2);assert.equal(data.total_reviews,297);
  assert.equal(data.completeness.status,'partial');assert.equal(data.ratings.taste,4.7);
  assert.ok(!JSON.stringify(data).includes('PRIVATE'));
});
