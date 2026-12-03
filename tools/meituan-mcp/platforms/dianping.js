'use strict';

const { ToolError, limit: queryLimit, keyword: queryKeyword, shopUrl, cityId } = require('../reliability');

async function parseDpShops(page, limit) {
  return page.evaluate((n) => {
    const items = [...document.querySelectorAll('li')].filter(li => li.querySelector('.tit h4')).slice(0, n);
    return items.map((li) => {
      const name = li.querySelector('.tit h4').innerText.trim();
      const link = li.querySelector('.tit a[href*="/shop/"]');
      const comment = li.querySelector('.comment');
      const mean = li.querySelector('.mean-price');
      const star = li.querySelector('.comment [class*="star_"]');
      const starCls = star ? star.className : '';
      const m = starCls.match(/star_(\d{2})/);
      const rating = m ? (Number(m[1]) / 10).toFixed(1) : '';
      const lines = li.innerText.split('\n').map(s => s.trim()).filter(Boolean);
      return {
        name,
        url: link ? link.href : '',
        rating,
        reviews: comment ? comment.innerText.replace(/\s+/g, ' ').trim() : '',
        avgPrice: mean ? mean.innerText.trim() : '',
        hasDeal: !!(li.querySelector('.promo-icon .igroup') || li.querySelector('[class*="igroup"]')),
        summary: lines.slice(0, 8).join(' / '),
      };
    }).filter(s => s.name);
  }, limit);
}

function createDianpingTools(runtime) {
  const { run, diagnostic, checkPage, navigate, waitFor } = runtime;

  async function dpNearbyDeals(args) {
    const keyword = args.keyword == null || args.keyword === '' ? '美食' : queryKeyword(args.keyword);
    const city = cityId(args.city_id), count = queryLimit(args.limit);
    return run('dp', 'search', args, async p => {
      const url = 'https://www.dianping.com/search/keyword/' + city + '/0_' + encodeURIComponent(keyword);
      await navigate(p, url, 'dp-search');
      await waitFor(p, 'li .tit h4', 10000);
      const text = await checkPage(p, 'dp-search');
      const shops = await parseDpShops(p, count);
      if (!shops.length && !/没有找到|暂无.*结果/.test(text)) throw new ToolError('parse_error', '点评列表未成功读取，不能报告没有商户。', {diagnostics:diagnostic(p)});
      return { platform:'dianping', city_id:city, location_mode:'city_keyword', keyword, status:shops.length?'success':'empty', shops };
    });
  }

  async function dpShopDeals(args) {
    const url = shopUrl(args.shop_url);
    return run('dp', 'shop', args, async p => {
      await navigate(p, url, 'dp-shop');
      await waitFor(p, '.shop-name, .shopName, #shop-tuan, h1', 10000);
      await p.waitForTimeout(1800);
      await checkPage(p, 'dp-shop');
      const data = await p.evaluate(() => {
        const text = (root, sel) => { const e = root.querySelector(sel); return e ? e.innerText.trim() : ''; };
        const head = document.querySelector('.shop-name, .shopName, h1');
        const coupons = [...document.querySelectorAll('.coupon-item-container')].map(c => ({
          title: text(c, '.title'),
          price: text(c, '#price-info-price'),
          discount: text(c, '#price-info-discount'),
          tags: [...c.querySelectorAll('.deal-tags')].map(e => e.innerText.trim()).filter(Boolean),
        })).filter(c => c.title);
        const meals = [...document.querySelectorAll('.meal-item-container')].map(m => ({
          title: text(m, '.title'),
          price: text(m, '#price-line-price'),
          original: text(m, '.value'),
          discount: text(m, '.discount-tag'),
          tags: [...m.querySelectorAll('.deal-tags')].map(e => e.innerText.trim()).filter(Boolean),
        })).filter(m => m.title);
        return { name: head ? head.innerText.trim() : '', coupons, meals };
      });
      if (!data.name) throw new ToolError('parse_error', '点评门店页面未识别，不能把空套餐当成没有团购。', {diagnostics:diagnostic(p)});
      const count = data.coupons.length + data.meals.length;
      return { platform:'dianping', status:count?'success':'partial', url, ...data,
        completeness:{status:'partial', warning:count?'套餐价格来自本次页面展示，使用条件和结算价格需到平台核实。':'识别到门店，但未读取到团购区域；不能断言没有团购。'} };
    });
  }

  return [
    {
      name: 'dp_nearby_deals',
      description: '按明确城市和关键词查询大众点评商户。必须传 city_id（成都为 8），不猜城市；不传关键词时搜索该城市美食。这是城市搜索，不是坐标附近搜索。',
      inputSchema: {
        type: 'object',
        properties: {
          keyword: { type: 'string', description: '搜索词，如 火锅' },
          city_id: { type: 'integer', description: '必须明确的点评城市 ID；成都为 8', minimum: 1 },
          limit: { type: 'integer', minimum: 1, maximum: 40 },
        },
        required: ['city_id'],
      },
      handler: dpNearbyDeals,
    },
    {
      name: 'dp_shop_deals',
      description: '读取大众点评店铺的团购套餐与代金券（只读）。传店铺链接，返回套餐名、现价、原价、折扣和代金券。',
      inputSchema: {
        type: 'object',
        properties: {
          shop_url: { type: 'string', description: 'https://www.dianping.com/shop/...' },
        },
        required: ['shop_url'],
      },
      handler: dpShopDeals,
    },
  ];
}

module.exports = { createDianpingTools, parseDpShops };
