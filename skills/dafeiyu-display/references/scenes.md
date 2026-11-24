# 场景组织示例

以下只说明结构，坐标、时间、价格等应替换为实际结果。所有内容放在 create-map 输入的 `map` 对象中。points 的 id 用来关联路线与行程，不能重复；同一地点重复到访时重复引用 id。

## 单地点

`scene: "place"`，points 包含已确认地点，focus_id 指向它。提供可用的 address、category、rating、cost、opening_hours、phone、photos、business_area、city、note。details 可放其他有用信息：`[{"label":"停车","value":"已查证的停车信息"}]`。不要用一个带大量无关候选的搜索列表代替单点详情。

## 周边与候选

`scene: "explore"`，center 为 `{"name":"中心地点","location":[真实经度,真实纬度]}`，radius_m 为搜索半径（米）。points 是候选，可带 distance_m（排序数值）、distance（带单位文字）、distance_kind（直线用 straight）、rating、cost、travel_time。脚本周边搜索会计算并明确标注直线距离。没有中心时可直接对比多个候选，不填写虚构半径。

## 出行与多个目的地

```json
{
  "scene": "route",
  "points": [
    {"id":"home","name":"起点","location":[120.1,30.2],"role":"origin"},
    {"id":"a","name":"公司A","location":[120.2,30.3],"role":"destination"},
    {"id":"b","name":"公司B","location":[120.3,30.4],"role":"destination"}
  ],
  "routes": [
    {"id":"a-drive","name":"驾车","origin_id":"home","destination_id":"a","distance":"查询结果","duration":"查询结果"},
    {"id":"a-bus","name":"公交","origin_id":"home","destination_id":"a","steps":[]},
    {"id":"b-drive","name":"驾车","origin_id":"home","destination_id":"b","distance":"查询结果","duration":"查询结果"}
  ]
}
```

页面按目的地筛选方案，起终点与所选方案对应。只有两个地点的旧记录可自动关联第一个到第二个；多个地点时必须明确关联，不依靠路线名称猜目的地。

## 多日行程

```json
{
  "scene":"itinerary",
  "points":[
    {"id":"museum","name":"博物馆","location":[120.1,30.2]},
    {"id":"park","name":"公园","location":[120.2,30.3]}
  ],
  "days":[
    {"id":"day1","label":"第一天","date":"实际日期","summary":"当天安排",
     "stops":[
       {"point_id":"museum","time":"09:00","duration":"停留2小时","note":"已查证的参观注意事项"},
       {"point_id":"park","time":"下午","duration":"停留1小时"}
     ]},
    {"id":"day2","label":"第二天","stops":[{"point_id":"park","time":"上午"}]}
  ],
  "routes":[
    {"id":"museum-park","group":"day1","origin_id":"museum","destination_id":"park",
     "name":"公交","duration":"查询结果","steps":[]}
  ]
}
```

切换日期只展示当天地点与匹配路径。相邻站点之间的方案可点击查看；无真实路径不画连接线。days 可带 distance、duration、cost 表示已知当天合计，不自动拼接相加含义不明的文字值。

## 天气与补充信息

任一场景可带 `weather: {"title":"成都天气","summary":"真实天气摘要及时间","details":[{"label":"风力","value":"实际值"}]}`。纯天气短问可直接文字回答，不需要为附加天气强行创建地图。
