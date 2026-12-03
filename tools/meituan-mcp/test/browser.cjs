'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { parseMtMenu, parseMtShops, parseDpShops, PROFILES, contexts, handle } = require('../server');
const pw = require(process.env.MEITUAN_PLAYWRIGHT_MODULE || 'F:/qwengate/node_modules/playwright');

test('Dianping default category search and partial details use its own isolated context', async () => {
  const browser = await pw.chromium.launch({headless:true, executablePath:PROFILES.dp.opts.executablePath});
  const context = await browser.newContext();
  const original = contexts.dp;
  const mtBefore = contexts.mt;
  contexts.dp = context;
  try {
    await context.newPage();
    await context.route('**/*', route => {
      const u = new URL(route.request().url());
      if (u.hostname !== 'www.dianping.com') return route.abort();
      if (u.pathname.startsWith('/search/keyword/251/')) {
        return route.fulfill({contentType:'text/html; charset=utf-8',body:`<ul><li>
          <div class="tit"><a href="https://www.dianping.com/shop/buffet"><h4>模拟自助餐</h4></a></div>
          <div class="comment">20 条评价</div><div class="mean-price">人均 ￥50</div>
          <span class="igroup"></span></li></ul>`});
      }
      if (u.pathname === '/shop/buffet') return route.fulfill({contentType:'text/html; charset=utf-8',body:'<h1>模拟自助餐</h1>'});
      return route.abort();
    });
    const rpc = (name,args) => handle({jsonrpc:'2.0',id:1,method:'tools/call',params:{name,arguments:args}});
    const search = await rpc('dp_nearby_deals',{city_id:251,limit:3});
    assert.ok(!search.error,JSON.stringify(search.error));
    const data = JSON.parse(search.result.content[0].text);
    assert.equal(data.keyword,'美食');assert.equal(data.location_mode,'city_keyword');
    assert.equal(data.shops[0].hasDeal,true);assert.equal(data.shops[0].avgPrice,'人均 ￥50');
    const detail = await rpc('dp_shop_deals',{shop_url:data.shops[0].url});
    assert.ok(!detail.error,JSON.stringify(detail.error));
    const info = JSON.parse(detail.result.content[0].text);
    assert.equal(info.status,'partial');assert.equal(info.coupons.length,0);
    assert.match(info.completeness.warning,/不能断言没有团购/);
    assert.equal(contexts.mt,mtBefore);
  } finally { contexts.dp=original;await browser.close(); }
});

test('isolated Chrome parses synthetic shop/menu/DP fixtures without logging in or visiting platforms', async () => {
  const browser = await pw.chromium.launch({headless:true, executablePath:PROFILES.mt.opts.executablePath});
  try {
    const p=await browser.newPage();
    await p.route('**/*',r=>r.abort());
    await p.setContent(`<div class="poilist-item">
      <span class="poilist-item-info1name">模拟分店</span>
      <span class="poi-info-txt">4.5分</span><span class="poi-info-txt">月售100</span>
      <span class="poi-info-txt">起送 ¥15</span><span class="poi-info-txt">配送 ¥0</span>
      <span class="poi-info-txt">25分钟</span><span class="poi-info-txt">851m</span></div>`);
    const shops=await parseMtShops(p,3);
    assert.equal(shops.length,1);assert.equal(shops[0].distance,'851m');assert.equal(shops[0].deliveryFee,'0');
    await p.setContent(`<dl data-tag="spu-category"><dt data-tag="title">模拟分类</dt>
      <dd data-tag="spu"><b class="name_test">模拟套餐</b><span class="cprice_test">12.5</span><span class="oprice_test">20</span></dd></dl>`);
    const menu=await parseMtMenu(p);assert.equal(menu[0].items[0].price,'12.5');
    await p.setContent(`<ul><li><div class="tit"><a href="https://www.dianping.com/shop/demo"><h4>模拟团购门店</h4></a></div>
      <div class="comment"><span class="star_45">50条评价</span></div><div class="mean-price">人均¥50</div><span class="igroup"></span></li></ul>`);
    const dp=await parseDpShops(p,2);assert.equal(dp[0].rating,'4.5');assert.equal(dp[0].hasDeal,true);assert.equal(dp[0].url,'https://www.dianping.com/shop/demo');
  } finally { await browser.close(); }
});

test('normal search-to-menu flow projects mocked page responses with zero platform traffic', async () => {
  const browser = await pw.chromium.launch({headless:true,executablePath:PROFILES.mt.opts.executablePath});
  const context = await browser.newContext({geolocation:{latitude:31,longitude:107},permissions:['geolocation'],hasTouch:true,isMobile:true});
  const original = contexts.mt;
  contexts.mt = context;
  try {
    await context.newPage();
    await context.route('**/*', async route => {
      const u=new URL(route.request().url());
      try {
        if(u.pathname.endsWith('/home')) return await route.fulfill({contentType:'text/html; charset=utf-8',body:`<span class="addr_fixture">模拟地址</span><script>localStorage.setItem('pickedpoi',JSON.stringify({lat:31,lng:107}));fetch('https://i.waimai.meituan.com/tsp/open/openh5/home/shopList');</script>`});
        if(u.pathname.endsWith('/shopList')) {
          await new Promise(r=>setTimeout(r,100));
          return await route.fulfill({status:403,body:'Forbidden'});
        }
        if(u.pathname.endsWith('/searchresults')) return await route.fulfill({contentType:'text/html; charset=utf-8',body:`<script>fetch('https://i.waimai.meituan.com/openh5/search/globalpage').then(r=>r.json()).then(()=>document.body.innerHTML='<div class="shopCard_fixture"><span class="nameLine_fixture">模拟分店</span></div>')</script>`});
        if(u.pathname.endsWith('/globalpage')) return await route.fulfill({json:{code:0,data:{module_list:[{string_data:JSON.stringify({poi_id_str:'demo_A',name:'模拟分店'})}]}}});
        if(u.pathname.endsWith('/menu')) return await route.fulfill({contentType:'text/html; charset=utf-8',body:`<h1>模拟分店</h1><button onclick="fetch('https://i.waimai.meituan.com/openh5/poi/comments')">评价<span>23</span></button><script>fetch('https://i.waimai.meituan.com/openapi/v1/poi/food').then(r=>r.json()).then(()=>document.body.innerHTML+='<dl data-tag="spu-category"><dd data-tag="spu">模拟商品</dd></dl>')</script>`});
        if(u.pathname.endsWith('/comments')) return await route.fulfill({json:{code:0,data:{recordCount:23,shopScore:4.6,list:[{comment:'模拟好评',score:5},{comment:'模拟差评',score:1}]}}});
        if(u.pathname.endsWith('/food')) return await route.fulfill({json:{code:0,data:{poi_info:{name:'模拟分店'},food_spu_tags:[{tag:'1',name:'模拟分类',product_count:1,spus:[{id:1,name:'模拟商品',min_price:12,skus:[{id:11,price:12}]}]}]}}});
        return await route.abort();
      } catch (_) {} // Navigating away can abort the deliberately delayed HOME request.
    });
    const rpc=async(name,args)=>handle({jsonrpc:'2.0',id:1,method:'tools/call',params:{name,arguments:args}});
    const search=await rpc('mt_search_food',{lat:31,lng:107,keyword:'模拟',limit:3});
    assert.ok(!search.error,JSON.stringify(search.error));
    const data=JSON.parse(search.result.content[0].text);
    assert.equal(data.shops[0].poi_id,'demo_A');assert.equal(data.location.drift_m,0);
    assert.ok(!data.diagnostics.failed_requests.some(r=>r.phase==='search'));
    const menu=await rpc('mt_shop_menu',{lat:31,lng:107,poi_id:data.shops[0].poi_id});
    assert.ok(!menu.error,JSON.stringify(menu.error));
    const details=JSON.parse(menu.result.content[0].text);
    assert.equal(details.categories[0].items[0].skus[0].price,12);
    assert.equal(details.completeness.status,'partial');
    const reviews=await rpc('mt_shop_reviews',{lat:31,lng:107,poi_id:'demo_A'});
    assert.ok(!reviews.error,JSON.stringify(reviews.error));
    const comments=JSON.parse(reviews.result.content[0].text);
    assert.equal(comments.total_reviews,23);assert.equal(comments.reviews.length,2);
  } finally {contexts.mt=original;await browser.close();}
});
