# 地图数据

`create-map --input file.json` 接收如下对象：

```json
{
  "title": "地点探索",
  "summary": "说明此次筛选条件和用户关心的信息。",
  "map": {
    "intent": "position",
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

`intent` 为 `position`（底层自定义输入默认）或 `travel`。从我到目标的默认展示优先使用 [路线比较入口](route-comparison.md)，自动设为 travel。位置图清除 routes 和 point.travel_time，只保留直线距离；明确出行需求时才设为 travel。`scene` 只控制布局，不能替代 intent。旧链接没有 intent 时沿用历史场景，不改写历史文件。

`reference` 为独立距离参照点：`{"name":"已确认的参照地点","kind":"place","location":[120.0,30.0]}`（示例坐标，仅说明格式）。系统根据真实的双方坐标计算直线距离、排序用米数和大致方向，不需要调用交通接口，不把参照点计入候选数量。所有坐标使用 GCJ-02。

以用户为参照时，优先传 `user_location:"phone"`，明确以电脑为准才传 `"computer"`；发布时只读已有位置，沿用公共位置服务的时效与精度校验。成功后保存为 reference 并保留 observed_at、accuracy_m；失败时保存 location_note，省略用户坐标与相对用户的距离。user_location 和 reference 二选一。已有真实定位结果也可直接提供 `reference.kind="user"`、带时区的 observed_at 和 accuracy_m，不能自行编造“我的位置”。地图是创建时的快照，重开不会自动追踪用户。坐标可能用于必要的高德查询及所有者可访问的持久地图，不承诺完全不向地图服务发送或完全不保存。

`routes` 最多 12 条。每条可包含 `name`、`mode`、`distance`、`duration`、`note`、`fare`、`walking_distance`、`steps` 和 `path`。距离和预计用时使用带单位的文字。正常发布的打车/驾车地图应包含真实路径；仅在补查后仍失败并明确说明原因时降级为方案摘要，见下方[驾车地图发布要求](#驾车地图发布要求)。

出行字段片段（数值仅演示格式，实际填查询结果；不代表完整地图输入，驾车方案还须补齐下文规定的起终点关联和真实 path；默认比较可用方式；点名某方式仅调整排序）：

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
  {"name":"步行","mode":"walking","distance":"3.24 km","duration":"约 43 分钟"}
]
```

`path` 提供时使用真实道路路径的坐标数组或高德的 `经度,纬度;经度,纬度` 字符串，每条 2–20000 个点。字段可省略或为 `[]` 是历史兼容与失败降级能力，不代表驾车查询遇到空 path 就可以直接结束。公交等其他方式也只画该方式实际取得的路径，不能用驾车路径代替。历史 `mode:"straight"` 路径仅为虚线参考，不能充当行车路线；新位置关系图使用 reference，不写交通 routes。

`steps` 每条最多 60 步，各步支持 `mode`、`instruction`、`line`、`from`、`to`、`distance`、`duration`，均为文字。`note` 最多 1600 字，适合保存完整限制、换乘摘要等；列表展示摘要，点击方案查看完整说明和逐段行程。可在“出行对比”和“地点清单”之间切换。

搜索结果可能不含 location，需要通过 `maps_search_detail` 补查。地图、路线等原始数据留在文件中处理，避免重写长坐标串。文件由脚本原子保存到工作台 `chat-artifacts/`；页面沿用工作台登录，链接不携带访问令牌。

## 驾车地图发布要求

适用于已决定展示的打车/驾车地图；用户明确只看位置分布或直线距离时不查询交通方案。

1. **显式起终点。** `points` 同时包含起点、目的地，使用稳定 id 和 `role=origin/destination`；每条路线的 `origin_id/destination_id` 引用对应 id，`mode="driving"`。用户位置作为起点时，先用公共位置服务或 `get-current-location` 取得 `usable=true` 的定位；保留定位时间、精度和设备来源说明，再把同一坐标用于起点标记和路线查询。优先显式提供起点。发布入口会在漏传 origin_id 且只有一个显式起点、或有效 reference 能作为起点时补齐关联；多目的地缺 destination_id 会报错，不能靠 reference 猜终点。仅在 points 里写 role 而未确认路线关联也不够。
2. **保留完整返回。** 使用 CLI 的 `--output` 保存完整结果，检查顶层路径及分段坐标，不只看摘要里的空 `path`。驾车工具会精简重复的分段几何，但保留完整可画 path，不截断到 200 个点。如果完整结果的同一方案已有分段路径，按顺序整理；空顶层字段不证明不存在道路轨迹，也不能据此认定是 MCP 裁剪。
3. **Web 补查。** 工作台 `chat_artifact.py query --tool maps_direction_driving` 与 `amap_query` 共用自动补查实现；先整理 MCP 轨迹，仍缺轨迹时最多请求一次 `https://restapi.amap.com/v3/direction/driving`，参数包括已确认的 `origin`、`destination`、`extensions=all`、`output=JSON` 和可用的 Web 服务 Key；保留适用的途经点、避让条件、策略等用户约束。凭据使用现有 `app.location_conversion.web_key(base)` 读取，配置来源为工作台 map-config 的 web_key 或已有 MCP URL 中的 Key；并非任意 JS Key 或任意 MCP 凭据都可用于 Web 服务。不要打印含 Key 的 URL、把 Key 放进命令行、错误日志或展示文件。返回结果中的 `geometry_status=available` 表示道路几何完整可用，`source` 标识实际来源；补查成功时 `fallback_used=true`。补查失败且 MCP 仍有方案时，保留原 MCP 方案并返回 `geometry_status=unavailable` 与 warning，不混入失败 Web 结果的距离或时间。两边都没有可用方案时返回明确错误。
4. **选定同一方案。** 确认 Web 返回成功且 `route.paths` 非空，选择满足用户约束的一条方案 `route.paths[n]`。从该方案的 `steps[*].polyline` 按行驶顺序拼接坐标串，移除相邻的重复点，检查经纬度有效、顺序为经度在前，至少有两个不同坐标点；不补直线、不拿其他方案凑齐缺失的路段。路径坐标沿路网吸附，可能与定位点略有差别，不人为追加一段冒充实际道路。
5. **同步更新指标。** 该方案的 distance（米）、duration（秒）、分段说明和路径一起写入展示数据；换算单位后明确标注预计用时。Web 补查成功后使用 Web 方案的整套结果，不沿用另一份 MCP 结果的距离或时间。注明真实查询来源、时间及路况数据口径；未查询等车时间、费用等就不推算补齐。
6. **失败有界、发布核对。** 公共入口在剩余时间预算内最多补查一次；仍遇到缺凭据、无权限、网络失败、无可用方案或轨迹不完整时停止，不重复循环。不能安全映射的查询参数会阻止 Web 补查，避免静默丢失用户约束。可保留已确认的起终点及仍可靠的数据。发布入口会为缺轨迹的驾车方案补上降级说明，助手仍须在 route.note 和正文明确写“未取得路线轨迹”及简短原因；可靠用时也没有就省略。无法定位且没有用户指定起点时仅展示目标，不发布虚构起点或行车路线。发布前确认点的引用正确，path、distance、duration 来自所选方案；成功后才可声称已生成含道路路径的数据，实际检查渲染后才声称已看见路线。

接口字段依据：[高德 Web 服务 v3 路径规划文档](https://lbs.amap.com/api/webservice/guide/api/direction/)。权限或接口返回变化时核对该文档，不把一次成功当作所有 Key 和所有路线都必然可用。

## 路线排序与分段轨迹

`preferred_mode` 为 driving/transit/walking（自定义图亦可 cycling），为空则按预计用时排序；指定方式前置，其他方式继续按用时排序。`route.duration_s` 用真实秒数排序，不能把未知填为零；旧文字用时仅在单位明确时解析，区间按上界排序，不表示保证用时。未知用时排在已知用时之后，同用时保持稳定顺序。每个目的地切换时选中该组的第一项；显式打开某 route id 时保留该选择。

`mode_results` 是交通方式查询状态列表，每项 `{mode,status,reason}`。status 可为 available、partial、summary、no_route、failed、skipped。区分“没有可用方案”和“查询失败”；没有指定方式时显示可用方式，说明记录在 route_notice，不能编造缺失方式。来源、查询时间可分别保存在 route.source、route.queried_at。

`route.path_segments` 最多 200 个分段，每项 `{name,mode,path}`，path 为空表示该段无轨迹。只绘制有实际坐标的段，不把它们合并为一条穿过缺口的 path。分段存在时忽略整条 path，系统推导 geometry_status=available/partial/unavailable。公交含铁路或出租段时，不能只保留 bus/walking 丢掉其他交通信息；总用时和票价仍属于整套方案，不能把局部轨迹的距离误当全程距离。新旧 path 格式均可打开。

## 场景与完整信息字段

map.scene 支持 auto/place/explore/route/itinerary；不填时由地点、中心、路线和 days 推断。map.focus_id 指定详情默认选中的地点。地点 id 唯一，默认生成 point-1、point-2；关联路线和行程时应显式填写稳定 id。

| 位置 | 可选字段 | 用途 |
|---|---|---|
| map | intent | position 仅位置关系；travel 查询所得交通方案 |
| map | reference | 独立参照点 `{name,location,kind}`；定位可带 observed_at、accuracy_m |
| map | user_location、location_note | 请求读取 phone/computer 定位；定位失败的说明 |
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
