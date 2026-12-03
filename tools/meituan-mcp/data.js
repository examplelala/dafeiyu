'use strict';

// Project only public shop/menu fields from the responses the normal webpage
// itself loaded. Never replay private API requests or return login/session data.
function searchShops(body, limit = 20) {
  const out = [], seen = new Set();
  for (const module of body?.data?.module_list || []) {
    let d = module.data;
    try { if (typeof module.string_data === 'string') d = JSON.parse(module.string_data); } catch (_) { continue; }
    if (!d || typeof d !== 'object' || !d.poi_id_str || !d.name || seen.has(d.poi_id_str)) continue;
    seen.add(d.poi_id_str);
    out.push({
      poi_id: String(d.poi_id_str), name: d.name,
      rating: d.wm_poi_score ?? '', monthlySales: d.month_sales_tip || '',
      minOrder: d.min_price_tip || '', deliveryFee: d.shipping_fee_tip || '',
      eta: d.delivery_time_tip || '', distance: d.distance || '',
      address: d.address || '', status: d.status_desc || '',
    });
    if (out.length >= limit) break;
  }
  return out;
}

function menuData(meta, collected) {
  const tags = meta?.food_spu_tags || [];
  const categories = [];
  for (const tag of tags) {
    const rows = [...(tag.spus || []), ...collected.filter(s => String(s.tag) === String(tag.tag))];
    const seen = new Set(), items = [];
    for (const row of rows) {
      if (!row.name || row.id == null || seen.has(String(row.id))) continue;
      seen.add(String(row.id));
      const skus = (row.skus || []).map(s => ({
        sku_id: String(s.id), spec: s.spec || '',
        price: typeof s.price === 'number' ? s.price : null,
        original: typeof s.origin_price === 'number' ? s.origin_price : null,
        box_price: typeof s.box_price === 'number' ? s.box_price : null,
      }));
      items.push({
        spu_id: String(row.id), name: row.name, unit: row.unit || '',
        sold: row.month_saled_content || '',
        price: typeof row.min_price === 'number' ? row.min_price : null,
        skus,
      });
    }
    categories.push({
      id: String(tag.tag), name: tag.name, items,
      expected_items: Number.isInteger(tag.product_count) ? tag.product_count : null,
    });
  }
  const missing = categories.filter(c => (c.expected_items != null && c.items.length < c.expected_items) ||
    (c.expected_items == null && !c.items.length));
  const total = categories.reduce((n,c) => n + c.items.length, 0);
  return {
    categories,
    completeness: {
      status: 'partial', // Counts alone cannot prove lazy loading/variants complete.
      returned_items: total,
      missing_categories: missing.map(c => c.name),
      warning: '只包含本次网页已加载的商品，不能据此认定整店完整菜单；金额单位为元，非结算总价。',
    },
  };
}

function mergeShopRows(dom, api, limit) {
  const byName = new Map();
  for (const row of api) byName.set(row.name, [...(byName.get(row.name) || []), row]);
  const merged = dom.map(s => {
    const candidates = byName.get(s.name) || [];
    const matched = candidates.length === 1 ? candidates[0] : {};
    return { ...matched, ...s, poi_id: matched.poi_id || s.poi_id || null };
  });
  return (merged.length ? merged : api).slice(0, limit);
}

function reviewData(body, limit=10) {
  const data=body?.data || {};
  const rows=Array.isArray(data.list)?data.list:[];
  const reviews=rows.map(row=>({
    content:typeof row.comment==='string'?row.comment.trim().slice(0,500):typeof row.content==='string'?row.content.trim().slice(0,500):'',
    score:typeof row.score==='number'?row.score:typeof row.order_comment_score==='number'?row.order_comment_score:null,
  })).filter(row=>row.content&&row.score!=null).slice(0,limit);
  return {
    total_reviews:typeof data.recordCount==='number'?data.recordCount:null,
    ratings:{shop:data.shopScore??data.integratedScore??null,taste:data.qualityScore??null,
      packaging:data.packScore??null,delivery:data.deliveryScore??null},
    reviews, completeness:{status:'partial',returned_reviews:reviews.length,
      warning:'仅本次评价页已加载的部分评论；平台标签可能重叠，不据此推断整体好坏比例。'},
  };
}

module.exports = { searchShops, menuData, mergeShopRows, reviewData };
