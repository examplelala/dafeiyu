'use strict';

const { ToolError, coordinates, limit: queryLimit, keyword: queryKeyword } = require('../reliability');
const { searchShops, menuData, mergeShopRows, reviewData } = require('../data');

const HOME = 'https://h5.waimai.meituan.com/waimai/mindex/home';
const MT_SEARCH = (kw) => 'https://h5.waimai.meituan.com/waimai/mindex/searchresults?queryType=12002&keyword=' +
  encodeURIComponent(kw) + '&entranceId=0&qwTypeId=11002&mode=search';
const MT_MENU = (poi, lat, lng) => 'https://h5.waimai.meituan.com/waimai/mindex/menu?actualLat=' + lat +
  '&actualLng=' + lng + '&channel=default&dishId=&h5_detail_back=&initialLat=' + lat + '&initialLng=' + lng +
  '&mtOrderId=&mtShopId=-100&poi_id_str=' + encodeURIComponent(poi) + '&source=searchresult&utm_source=';

const ADDRESS_SLACK_M = 1200;

// Inspect responses already received by the normal page. The shared browser
// runtime delegates platform payloads here and never replays these requests.
const meituanNetwork = {
  initialState: () => ({ search:null, menu:null, foods:[], reviews:null }),
  isDataPath: pathname => /home\/shopList|search\/globalpage|\/poi\/food(?:\/collect)?$|\/poi\/comments$/.test(pathname),
  readResponse(state, phase, pathname, body) {
    if (phase === 'search' && /search\/globalpage$/.test(pathname)) state.search = body;
    if (phase === 'menu' && /\/poi\/food$/.test(pathname)) state.menu = body.data;
    if (phase === 'menu' && /\/poi\/food\/collect$/.test(pathname) && Array.isArray(body.data)) state.foods.push(...body.data);
    if (phase === 'reviews' && /\/poi\/comments$/.test(pathname)) state.reviews = body;
  },
};

function metersBetween(aLat, aLng, bLat, bLng) {
  const R = 6371000, rad = (d) => d * Math.PI / 180;
  const dLat = rad(bLat - aLat), dLng = rad(bLng - aLng);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(rad(aLat)) * Math.cos(rad(bLat)) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}

function locationResult(used, lat, lng, switched) {
  const actualLat = Number(used?.lat), actualLng = Number(used?.lng);
  const drift = used && Number.isFinite(actualLat) && Number.isFinite(actualLng)
    ? Math.round(metersBetween(lat, lng, actualLat, actualLng)) : null;
  const location = { requested: { lat, lng }, actual: drift == null ? null : { lat: actualLat, lng: actualLng }, switched, drift_m: drift, max_drift_m: ADDRESS_SLACK_M };
  if (drift == null || drift > ADDRESS_SLACK_M) {
    throw new ToolError('location_mismatch', '实际收货地址未切换到请求位置附近，已停止返回商家。', { location });
  }
  return location;
}

async function parseMtShops(page, limit) {
  return page.evaluate((n) => {
    const q = (root, sel) => root.querySelector(sel);
    const text = (root, sel) => { const e = q(root, sel); return e ? e.innerText.trim() : ''; };
    const cards = [...document.querySelectorAll('.poilist-item, div[class*="shopCard_"]')].slice(0, n);
    return cards.map((c) => {
      const tags = [...new Set([...c.querySelectorAll('[class*="d_lb"]')].map(e => e.innerText.trim()).filter(Boolean))];
      if (c.classList.contains('poilist-item')) {
        const pieces = [...c.querySelectorAll('.poi-info-txt')].map(e => e.innerText.trim());
        const find = (re) => pieces.find(s => re.test(s)) || '';
        return {
          name: text(c, '.poilist-item-info1name'),
          rating: find(/^\d(\.\d)?分$/).replace('分', ''),
          monthlySales: find(/^月售/).replace('月售', ''),
          minOrder: find(/^起送/).replace(/起送\s*¥?/, ''),
          deliveryFee: find(/^配送/).replace(/配送\s*约?¥?/, ''),
          eta: find(/^\d+分钟$/),
          distance: find(/^\d+(\.\d+)?(km|m)$/),
          deliveryTag: text(c, '.poi-info-deliverytag'),
          quote: text(c, '.info4-item-txt'),
          tags,
          featured: [],
        };
      }
      const counts = [...c.querySelectorAll('[class*="infoCount_"]')].map(e => e.innerText.trim());
      const td = text(c, '[class*="deliveryTimeDistance_"]').split('\n').map(s => s.trim()).filter(Boolean);
      const featured = [...c.querySelectorAll('[class*="product_"]')].map(p => ({
        name: text(p, '[class*="name_"]'),
        price: text(p, '[class*="price_"]'),
        original: text(p, '[class*="originalPrice"]'),
      })).filter(p => p.name);
      return {
        name: text(c, '[class*="nameLine_"]'),
        rating: text(c, '[class*="scoreNumber_"]'),
        monthlySales: counts[0] || '',
        minOrder: counts[1] || '',
        deliveryFee: counts[2] || '',
        eta: td[0] || '',
        distance: td[1] || '',
        tags,
        featured,
      };
    }).filter(s => s.name);
  }, limit);
}

async function parseMtMenu(page) {
  return page.evaluate(() => {
    const text = (root, sel) => { const e = root.querySelector(sel); return e ? e.innerText.trim() : ''; };
    const cats = [...document.querySelectorAll('[data-tag="spu-category"]')].map((dl) => {
      const items = [...dl.querySelectorAll('[data-tag="spu"]')].map((dd) => ({
        name: text(dd, '[class*="name_"]'),
        unit: text(dd, '[class*="unit_"]'),
        desc: text(dd, '[class*="desc_"]'),
        sold: text(dd, '[class*="sold_"]'),
        price: text(dd, '[class*="cprice_"]'),
        original: text(dd, '[class*="oprice_"]'),
        tags: [...dd.querySelectorAll('[class*="simpleLabel_"]')].map(e => e.innerText.trim()).filter(Boolean),
      })).filter(i => i.name);
      return { name: text(dl, '[data-tag="title"]') || text(dl, 'dt'), items };
    }).filter(c => c.name && c.items.length);
    return cats;
  });
}

function createMeituanTools(runtime) {
  const { run, observations, diagnostic, checkPage, navigate, waitFor } = runtime;

  // The delivery address the page will actually query, cached in localStorage.
  async function pickedPoi(p) {
    return p.evaluate(() => {
      try { return JSON.parse(localStorage.getItem('pickedpoi') || 'null'); } catch (_) { return null; }
    });
  }

  async function currentAddress(p) {
    return p.evaluate(() => {
      const e = document.querySelector('[class*="addr_"]') || document.querySelector('[class*="ellipsis_"]');
      return e ? e.innerText.trim() : '';
    });
  }

  // Switching the saved address is what actually moves the nearby list; geolocation alone does not.
  // The panel's "当前位置" uses a cached geopoi, so re-locate first or it keeps the previous place.
  async function switchToCurrentLocation(p) {
    const addr = p.locator('[class*="addr_"]').first();
    if (!(await addr.count())) return false;
    await addr.click({ force: true }).catch(() => {});
    await p.waitForTimeout(2200);

    const reloc = p.getByText('重新定位', { exact: true }).first();
    if (await reloc.count()) {
      await reloc.click({ force: true }).catch(() => {});
      await p.waitForTimeout(9000);
    }

    const cur = p.locator('text=当前位置').first();
    if (!(await cur.count())) {
      await p.keyboard.press('Escape').catch(() => {});
      return false;
    }
    await cur.click({ force: true }).catch(() => {});
    await p.waitForTimeout(4000);
    return true;
  }

  // The list follows the saved delivery address, not the geolocation; move it when they differ.
  // Meituan snaps the address to a nearby POI; ADDRESS_SLACK_M bounds the drift.

  async function ensureAddress(p, lat, lng) {
    const before = await pickedPoi(p);
    const drift = before && before.lat
      ? metersBetween(lat, lng, Number(before.lat), Number(before.lng))
      : Infinity;
    if (drift <= ADDRESS_SLACK_M) return locationResult(before, lat, lng, false);
    const switched = await switchToCurrentLocation(p);
    if (switched) {
      await navigate(p, HOME, 'home');
      await p.waitForTimeout(1200);
    }
    return locationResult(await pickedPoi(p), lat, lng, switched);
  }

  async function prepareLocation(p, args) {
    const { lat, lng } = coordinates(args);
    await p.context().setGeolocation({ latitude: lat, longitude: lng });
    // Reuse a verified saved address. Opening HOME for every search needlessly
    // hits its independently rate-limited shopList endpoint.
    if (p.url().startsWith('https://h5.waimai.meituan.com/')) {
      const used = await pickedPoi(p);
      try { return locationResult(used, lat, lng, false); } catch (_) {}
    }
    await navigate(p, HOME, 'home');
    await waitFor(p, '[class*="addr_"]', 8000);
    return ensureAddress(p, lat, lng);
  }

  async function mtNearbyFood(args) {
    coordinates(args); const count = queryLimit(args.limit);
    return run('mt', 'nearby', args, async p => {
      const location = await prepareLocation(p, args);
      if (!observations.get(p).responses.some(r => r.phase === 'home')) await navigate(p, HOME, 'home');
      await waitFor(p, '.poilist-item, div[class*="shopCard_"]', 9000);
      const text = await checkPage(p, 'home');
      const shops = await parseMtShops(p, count);
      if (!shops.length && !/没有找到.*餐厅|暂无.*商家|附近暂无/.test(text)) {
        throw new ToolError('parse_error', '附近列表未成功读取，不能据此判断没有商家。', { diagnostics: diagnostic(p) });
      }
      return { platform: 'meituan', address: await currentAddress(p), location, status: shops.length ? 'success' : 'empty', shops };
    });
  }

  async function searchOnPage(p, keyword, count) {
    await navigate(p, MT_SEARCH(keyword), 'search');
    await waitFor(p, 'div[class*="shopCard_"], .poilist-item', 10000);
    const text = await checkPage(p, 'search');
    const api = searchShops(observations.get(p).search, count);
    const shops = mergeShopRows(await parseMtShops(p, count), api, count);
    if (!shops.length && !/没有找到|暂无.*结果|没有搜索到/.test(text)) {
      throw new ToolError('parse_error', '搜索页面未成功解析，不能把空列表当成搜索成功。', { diagnostics: diagnostic(p) });
    }
    return shops;
  }

  async function mtSearchFood(args) {
    coordinates(args); const keyword = queryKeyword(args.keyword), count = queryLimit(args.limit);
    return run('mt', 'search', args, async p => {
      const location = await prepareLocation(p, args);
      const shops = await searchOnPage(p, keyword, count);
      return { platform: 'meituan', keyword, location, status: shops.length ? 'success' : 'empty', shops };
    });
  }

  async function mtShopMenu(args) {
    coordinates(args);
    let poi = String(args.poi_id || '').trim();
    const requestedName = String(args.shop_name || '').trim();
    if (poi && !/^[A-Za-z0-9_-]{1,160}$/.test(poi)) throw new ToolError('invalid_arguments', 'poi_id 格式无效。');
    if (!poi && !requestedName) throw new ToolError('needs_shop', '请先搜索并选择具体分店，传 poi_id 或完整 shop_name；不自动选择搜索第一家。');
    return run('mt', 'menu', args, async p => {
      const location = await prepareLocation(p, args);
      if (!poi) {
        const shops = await searchOnPage(p, queryKeyword(args.keyword || requestedName), 40);
        const matches = shops.filter(s => s.name === requestedName);
        if (matches.length !== 1 || !matches[0].poi_id) {
          throw new ToolError('needs_shop', '无法唯一确认指定分店，请从搜索结果选择带 poi_id 的门店。', { candidates: shops.map(s => ({name:s.name,poi_id:s.poi_id})) });
        }
        poi = matches[0].poi_id;
      }
      await navigate(p, MT_MENU(poi, args.lat, args.lng), 'menu');
      await waitFor(p, '[data-tag="spu"], [class*="shopName"]', 10000);
      await p.waitForTimeout(1200);
      await checkPage(p, 'menu');
      // Normal scrolling lets the site's own lazy loader populate more rows.
      // Bound it; never claim that traversing some categories proves completeness.
      for (let i = 0; i < 3; i++) {
        await p.evaluate(() => {
          const rows = [...document.querySelectorAll('[data-tag="spu-category"]')];
          rows[Math.min(rows.length - 1, Math.floor(rows.length / 3) + 1)]?.scrollIntoView({block:'center'});
        });
        await p.waitForTimeout(500);
      }
      const text = await checkPage(p, 'menu'), s = observations.get(p);
      let data;
      if (s.menu) data = menuData(s.menu, s.foods);
      else {
        const categories = await parseMtMenu(p);
        data = { categories, completeness: { status:'partial', returned_items:categories.reduce((n,c)=>n+c.items.length,0), warning:'仅页面已渲染商品，未取得菜单分类响应。' } };
      }
      if (!data.completeness.returned_items) throw new ToolError('parse_error', '菜单未取得有效商品，不能报告读取成功。', {diagnostics:diagnostic(p)});
      const name = s.menu?.poi_info?.name || await p.locator('[class*="shopName"], h1').first().innerText().catch(() => '');
      return { platform:'meituan', status:'partial', shop:{name,poi_id:poi}, location, currency:'CNY', ...data };
    });
  }

  async function mtShopReviews(args) {
    coordinates(args);
    const poi=String(args.poi_id||'').trim(), count=queryLimit(args.limit ?? 20);
    if(!/^[A-Za-z0-9_-]{1,160}$/.test(poi)) throw new ToolError('needs_shop','评价查询需要搜索返回的具体分店 poi_id。');
    return run('mt','reviews',args,async p=>{
      const location=await prepareLocation(p,args);
      await navigate(p,MT_MENU(poi,args.lat,args.lng),'menu');
      await waitFor(p,'[data-tag="spu"], [class*="shopName"]',8000);
      await checkPage(p,'menu');
      const tab=p.getByText(/^评价\s*(?:[（(]?\s*\d+\s*[）)]?)?$/).first();
      observations.get(p).phase='reviews';
      try {await tab.tap({timeout:4000});} catch (_) {
        await checkPage(p,'reviews');
        throw new ToolError('parse_error','未找到可读取的评价入口，不能说该店没有评论。');
      }
      const until=Date.now()+6500;
      while(!observations.get(p).reviews&&Date.now()<until) {
        await p.waitForTimeout(100);
        if(observations.get(p).responses.some(r=>r.phase==='reviews'&&r.status>=400)) break;
      }
      await checkPage(p,'reviews');
      const state=observations.get(p);
      if(!state.reviews)throw new ToolError('parse_error','评价数据未成功读取，不能报告评论为空。',{diagnostics:diagnostic(p)});
      const data=reviewData(state.reviews,Math.min(count,20));
      if(!data.reviews.length&&data.total_reviews!==0)throw new ToolError('parse_error','识别到评价页，但评论正文未成功解析。',{diagnostics:diagnostic(p)});
      return {platform:'meituan',status:data.reviews.length?'partial':'empty',
        shop:{poi_id:poi,name:state.menu?.poi_info?.name||''},location,...data};
    });
  }

  return [
    {
      name:'mt_shop_reviews',
      description:'读取已选定美团门店评价页已加载的部分评论正文和分项评分。必须传 poi_id 与同组 lat/lng；不保证全部评论，不返回评价者账号，不把读取失败当成没有评论。',
      inputSchema:{type:'object',properties:{poi_id:{type:'string'},lat:{type:'number'},lng:{type:'number'},limit:{type:'integer',minimum:1,maximum:20}},required:['poi_id','lat','lng']},
      handler:mtShopReviews,
    },
    {
      name: 'mt_nearby_food',
      description: '查询指定坐标附近的外卖商家。必须传有效 lat/lng；会切换账号当前收货地址，但不下单。返回并核验实际位置；被限制时停止重试，不把失败当作没有商家。',
      inputSchema: {
        type: 'object',
        properties: {
          lat: { type: 'number', description: '纬度' },
          lng: { type: 'number', description: '经度' },
          limit: { type: 'integer', minimum: 1, maximum: 40 },
        },
        required: ['lat', 'lng'],
      },
      handler: mtNearbyFood,
    },
    {
      name: 'mt_search_food',
      description: '按关键词搜索美团外卖商家，必须传 lat/lng；会切换并核对收货地址。返回店铺 poi_id，读菜单时沿用此 ID 和同组坐标。不会下单。',
      inputSchema: {
        type: 'object',
        properties: {
          keyword: { type: 'string', description: '搜索词，如 火锅、冒菜' },
          limit: { type: 'integer', minimum: 1, maximum: 40 },
          lat: { type: 'number', description: '必填：查询位置纬度' },
          lng: { type: 'number', description: '必填：查询位置经度' },
        },
        required: ['keyword', 'lat', 'lng'],
      },
      handler: mtSearchFood,
    },
    {
      name: 'mt_shop_menu',
      description: '读取已选择分店的网页菜单，必须传 lat/lng 和 poi_id 或完整 shop_name。整理网页自身已加载的分类和商品，返回完整性标记；不承诺整店完整菜单，不自动选搜索第一家。',
      inputSchema: {
        type: 'object',
        properties: {
          poi_id: { type: 'string', description: '美团 poi_id_str' },
          keyword: { type: 'string', description: '用于搜索进入店铺的关键词' },
          shop_name: { type: 'string', description: '店铺名，用于定位搜索结果' },
          lat: { type: 'number' },
          lng: { type: 'number' },
        },
        required: ['lat', 'lng'],
      },
      handler: mtShopMenu,
    },
  ];
}

module.exports = { createMeituanTools, meituanNetwork, locationResult, parseMtMenu, parseMtShops };
