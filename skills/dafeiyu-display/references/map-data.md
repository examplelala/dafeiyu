# 地图数据

`create-map --input file.json` 接收如下对象：

```json
{
  "title": "地点探索",
  "summary": "说明此次筛选条件和用户关心的信息。",
  "map": {
    "city": "杭州",
    "source": "高德地图 MCP",
    "queried_at": "2026-11-18T10:00:00+08:00",
    "points": [
      {
        "id": "查询返回的 POI 编号",
        "name": "查询返回的地点名",
        "location": [120.0, 30.0],
        "address": "查询返回的地址",
        "category": "博物馆",
        "note": "与用户需求相关的说明",
        "group": "第一天"
      }
    ],
    "routes": []
  }
}
```

示例坐标只说明数据格式，使用时换成真实查询的 GCJ-02 坐标，顺序是经度、纬度。`points` 为 1–100 个，至少提供 name 和 location，其他字段可省略。`queried_at` 使用实际查询时间；不填时记录创建时间。

`routes` 最多 12 条，既可展示真实路径，也可只展示方案信息。每条可包含 `name`、`mode`、`distance`、`duration`、`note`、`fare`、`walking_distance`、`steps` 和 `path`。距离和用时使用带单位的文字。

出行对比示例（数值仅演示格式，实际填查询结果）：

```json
[
  {"name":"驾车","mode":"driving","distance":"3.3 km","duration":"约 9–10 分钟","note":"不含实时拥堵"},
  {"name":"公交","mode":"transit","distance":"3.36 km","duration":"约 34 分钟",
   "note":"步行接驳 + 301路 + 步行到达",
   "steps":[
     {"mode":"步行","distance":"1.1 km","instruction":"前往西校门站"},
     {"mode":"公交","line":"301路","from":"西校门站","to":"地铁红高路站"},
     {"mode":"步行","distance":"278 m","instruction":"步行到目的地"}
   ]},
  {"name":"骑行","mode":"cycling","distance":"3.32 km","duration":"约 13 分钟"},
  {"name":"步行","mode":"walking","distance":"3.24 km","duration":"约 43 分钟"},
  {"name":"直线","mode":"straight","distance":"2.59 km","note":"参考值"}
]
```

`path` 可省略或为 `[]`，此时仅标出地点并展示方案，不绘制道路。提供时使用真实道路路径的坐标数组或高德的 `经度,纬度;经度,纬度` 字符串，每条 2–20000 个点。直线参考提供 path 时使用 `mode: "straight"`，地图以虚线区分。

`steps` 每条最多 60 步，各步支持 `mode`、`instruction`、`line`、`from`、`to`、`distance`、`duration`，均为文字。`note` 最多 1600 字，适合保存完整限制、换乘摘要等；列表展示摘要，点击方案查看完整说明和逐段行程。可在“出行对比”和“地点清单”之间切换。

搜索结果可能不含 location，需要通过 `maps_search_detail` 补查。地图、路线等原始数据留在文件中处理，避免重写长坐标串。文件由脚本原子保存到工作台 `chat-artifacts/`；页面沿用工作台登录，链接不携带访问令牌。

## 场景与完整信息字段

map.scene 支持 auto/place/explore/route/itinerary；不填时由地点、中心、路线和 days 推断。map.focus_id 指定详情默认选中的地点。地点 id 唯一，默认生成 point-1、point-2；关联路线和行程时应显式填写稳定 id。

| 位置 | 可选字段 | 用途 |
|---|---|---|
| point | role | origin/destination/center/stop，用于起终点等标签 |
| point | rating、cost、opening_hours、phone | 真实评分、带单位消费、营业时间、电话 |
| point | city、business_area | 所在城市、商圈 |
| point | photos | 最多 6 张高德相关域名照片 URL，HTTP 自动转为 HTTPS |
| point | details | 最多 20 个 `{label,value}`，保留停车、设施等其他相关信息 |
| point | distance、distance_m、distance_kind、travel_time | 带单位距离、用于排序的米数、距离类型、出行时间；直线类型为 straight |
| map | center、radius_m | 中心 `{name,location}` 与 1–50000 米搜索半径，可画范围圈 |
| route | id、origin_id、destination_id | 关联实际起终点；多目的地时不能省略关联 |
| route | group | 有 days 时引用 day.id，表示相邻站点交通属于哪一天 |
| map | days | 最多 30 天，每天含 id、label、date、summary、stops，可带 distance/duration/cost 合计 |
| day.stop | point_id、time、duration、note | 按数组顺序展示站点、到达时刻、停留时长、说明；同一地点可重复引用 |
| map | weather | `{title,summary,details:[{label,value}]}`，任何场景可附加真实天气信息 |

周边与候选支持原始顺序、名称、距离、评分排序，以及横向可滚动的对比表。缺少排序数值的候选排在有值候选之后，不将“未知”解释为零分、零距离或免费。

查看 [场景示例](scenes.md) 组织单地点、周边、多目的地与多日行程。已有记录读取时会补齐默认字段，无需重建旧链接。
