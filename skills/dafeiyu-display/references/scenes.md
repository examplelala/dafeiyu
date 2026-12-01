# 场景组织示例

以下只说明结构，坐标、时间、价格等应替换为实际结果。所有内容放在 create-map 输入的 `map` 对象中。points 的 id 用来关联路线与行程，不能重复；同一地点重复到访时重复引用 id。

## 单地点

`intent: "position"`、`scene: "place"`，points 包含已确认地点，focus_id 指向它。提供可用的 address、category、rating、cost、opening_hours、phone、photos、business_area、city、note。details 可放其他有用信息：`[{"label":"停车","value":"已查证的停车信息"}]`。不要用一个带大量无关候选的搜索列表代替单点详情。

## 周边与候选

`intent: "position"`、`scene: "explore"`，center 为 `{"name":"中心地点","location":[真实经度,真实纬度]}`，radius_m 为搜索半径（米）。points 是候选，可带 distance_m（排序数值）、distance（带单位文字）、distance_kind（直线用 straight）、rating、cost。脚本周边搜索会计算并明确标注直线距离。没有中心时可直接对比多个候选，不填写虚构半径。

## 出行与多个目的地

先按[驾车地图发布要求](map-data.md#驾车地图发布要求)取得完整数据。以下是字段结构示例，所有坐标和“查询结果”均须替换，path 占位文字也必须替换为对应方案的真实道路坐标串，不能直接发布。默认比较可用的驾车、公交和适合距离的步行；点名某方式时只把该方式前置。新查询优先使用 [共用路线比较入口](route-comparison.md)，以下为需要自定义组织时的字段示意。

```json
{
  "intent": "travel",
  "scene": "route",
  "points": [
    {"id":"home","name":"起点","location":[120.1,30.2],"role":"origin"},
    {"id":"a","name":"公司A","location":[120.2,30.3],"role":"destination"},
    {"id":"b","name":"公司B","location":[120.3,30.4],"role":"destination"}
  ],
  "routes": [
    {"id":"a-drive","name":"驾车","mode":"driving","origin_id":"home","destination_id":"a","distance":"同一方案的距离（带单位）","duration":"同一方案的预计用时（带单位）","path":"替换为公司A所选方案的真实道路坐标串"},
    {"id":"a-bus","name":"公交","mode":"transit","origin_id":"home","destination_id":"a","steps":[]},
    {"id":"b-drive","name":"驾车","mode":"driving","origin_id":"home","destination_id":"b","distance":"同一方案的距离（带单位）","duration":"同一方案的预计用时（带单位）","path":"替换为公司B所选方案的真实道路坐标串"}
  ]
}
```

页面按目的地筛选方案，起终点与所选方案对应。只有两个地点的旧记录可自动关联第一个到第二个；多个地点时必须明确关联，不依靠路线名称猜目的地。

## 从我的位置打车或驾车

以下为结构示意，坐标不是用户定位或实际道路；发布前用有效定位和同一次查询的所选驾车方案替换全部占位数据。已有出发地点时使用该地点的名称，不标“我的位置”。本例不依赖 reference 绘制起点。

```json
{
  "intent": "travel",
  "scene": "route",
  "source": "实际查询来源：高德 MCP 或高德 Web 服务",
  "queried_at": "实际查询时间（带时区）",
  "points": [
    {"id":"my-location","name":"我的位置（手机最近定位）","location":[120.1,30.2],"role":"origin",
     "details":[{"label":"定位信息","value":"实际定位时间与精度"}]},
    {"id":"destination","name":"已确认的目的地","location":[120.2,30.3],"role":"destination"}
  ],
  "routes": [
    {"id":"drive","name":"驾车参考路线","mode":"driving",
     "origin_id":"my-location","destination_id":"destination",
     "distance":"所选方案的路线距离（带单位）",
     "duration":"所选方案的预计用时（秒换算后带单位）",
     "path":"替换为所选方案的全部真实道路坐标串",
     "note":"按实际查询注明路况口径；未查询的等车时间和费用不包含在内"}
  ]
}
```

使用工作台驾车查询入口，自动检查 MCP 完整路径与分段几何，仍无轨迹时最多用 Web 接口补查一次；先查看 geometry_status 和 warning，不再重复另行补查。补查后整体采用同一 Web 方案的路径、距离、时间与分段说明。补查仍失败时，省略 path，并在 note 和回复中写“未取得路线轨迹”与原因；这属于降级展示，不能声称已画出道路路线。

## 多日行程

```json
{
  "intent":"travel",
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
