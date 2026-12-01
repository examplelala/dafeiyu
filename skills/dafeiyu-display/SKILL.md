---
name: dafeiyu-display
description: 白龙、大小姐经 cc-connect 交付飞书和大肥鱼时，无论当前项目或目录，主动选择高德地图、Mermaid 图示、数据图表或交互 HTML。适用于地点路线、流程解释、数据比较和趋势，无需用户说画图；输出持久展示链接，不用 Codex 专用 visualize 标记或本地文件路径交付。
---

这是模型组织和展示结果的工具。空间关系、多个候选、多种交通方式、行程顺序等用地图更易理解时，可直接生成并嵌入；比较数值、趋势或解释流程时主动选择图表或图示。简单地址、单个数字、短答或用户明确偏好纯文字时无需生成。先简短回答结论，再把展示放在相关解释段落之间，避免重复粘贴整份页面内容，也不用先问用户是否要画图。新增图示和数据图表用于白龙、大小姐及其历史展示；小鱼本轮不接入，已有高德地图能力保留。

使用工作台入口 `/mnt/f/dafeiyu/workbench/chat_artifact.py`（Windows 为 `F:/dafeiyu/workbench/chat_artifact.py`）。脚本只写展示文件，不启动第二份工作台；显式请求设备位置时只读公共位置记录，不修改事项数据。地图采用共用底图和四种场景面板，默认紧凑布局，地图占主要面积。

## 渠道优先，不依赖当前项目

白龙、大小姐都通过 cc-connect 交付飞书和大肥鱼，当前工作目录即使是 `F:\cc-connect` 或其他项目，也按本 Skill 发布展示。最终优先交付工具成功返回的持久链接；不要输出 Codex 桌面专用的 `visualize...` 或仅给本地 HTML 路径。若其他可视化 Skill 生成了文件，仍须转换为大肥鱼可用的展示。细则见 [cc-connect 渠道规则](references/channel-policy.md)。

## 选择场景

默认把“从我这里到目标”的地图组织为可切换的多种路线：使用 `route-map` 一次查询驾车、公交和适合距离的步行，按预计用时从短到长排列，默认选中并画出第一项。用户说“看公交/步行/驾车”时设置 `preferred_mode`，把指定方式放在前面，其他可用方式仍按用时排序；这只是展示偏好，不代表删掉其他方式。指定方式没有可用方案或查询失败时，明确说明，再展示已有方式，不能把查询失败说成没有公交。步行默认超过 3 公里不展示，阈值可调整；用户点名步行时仍尝试展示。驾车默认查询，但不保证每个地点都存在可驾车方案。

路线比较优先读 [多种路线与排序](references/route-comparison.md)，通过 `python3 /mnt/f/dafeiyu/workbench/chat_artifact.py route-map --input 请求文件` 发布；工作台工具使用 `amap_route_map`。先确认目标，再调用此共用入口，不直接绕过它分别调外部路线 MCP，否则会跳过自动补查、排序及部分轨迹保留。首次回答即给出查到的路线，不等待用户再次要求“画出来”。明确只看地点分布、直线距离或只要文字时，遵从指定，使用位置图或纯文字。

位置关系图明确参照点：以“我”为参照时，`search-map --user-location phone` 或自定义 `map.user_location="phone"` 读取已有有效手机位置；明确以电脑位置为准才用 `computer`。系统标注最近定位时间与精度，定位不可用则说明并仅展示目标，不用旧位置、城市中心或 IP 代替。用户指定家、公司或 A 地点时，用 `reference` 标出该已确认位置，不标成“我的位置”。参照点只用于展示和计算直线距离，不改变目标的搜索范围；周边搜索范围仍由 `location/center_name/radius` 控制。多点默认相对同一参照点比较，不自动生成两两路线；只有参照关系无法从上下文确定且会改变结果时才询问。

定位过期或尚未启用时，优先给用户可点击的更新入口：位置 MCP `get-current-location` 返回手机 `update.markdown` / `update.instruction`，电脑在 `computer.update`；地图发布回执也会在需要定位时返回 `location_update`，并把更新链接附入 `markdown`。原样附链接，用户用对应设备点开后，专页会尝试定位并保存，无需寻找设置。若内置浏览器无法定位，提示用系统浏览器打开；仍失败再指向工作台“设置 → 我的位置”。更新后重新读取定位再查路线；页面成功保存不代表旧地图或已结束的聊天会自动续查。不调用 enable 冒充定位，不由 Agent 打开电脑页来更新手机位置。

| 问题 | scene | 展示重点 |
|---|---|---|
| 明确只看某地点详情、暂不可取得出发位置 | place | 精确地点、地址、营业时间、评分、照片、消费等可用详情 |
| 附近有哪些、这几个候选怎么选 | explore | 中心与范围、候选分布、距离与评分排序、对比表和详情 |
| 从我/指定起点到目标，或关心通勤 | route | 默认比较多种方式，指定方式优先，其余按用时排序 |
| 一天去几站、几天如何安排 | itinerary | 日期、站点顺序、到达/停留时间与相邻站点间的交通 |

`intent` 决定是否包含交通信息，`scene` 决定页面布局，两者分开。新建地图默认 `intent=position`；出行与含交通的行程须显式写 `intent=travel`。`auto` 根据 days、允许展示的 routes、中心点和地点数量选择布局。已知场景时明确指定，尤其不要把多日行程仅作为一串无序地点。字段与完整例子见 [地图数据](references/map-data.md) 和 [场景示例](references/scenes.md)；只在需要组织对应结构时读取。

## 获取数据与发布

明确只看地点详情时，已有真实 POI 编号可直接生成：

```bash
python3 /mnt/f/dafeiyu/workbench/chat_artifact.py search-map --poi-id '真实POI编号' --scene place
```

需要看该目标离自己多远时，在上述命令加 `--user-location phone`，无需重新搜索或把目标限制到自己附近。指定其他参照地点时使用 `--reference-location '真实经度,真实纬度' --reference-name '已确认地点名'`；与 `--user-location` 二选一。只有城市/目标已知而不需要用户位置时，直接展示目标。

关键词搜索与周边搜索：

```bash
python3 /mnt/f/dafeiyu/workbench/chat_artifact.py search-map --keywords '博物馆' --city '杭州' --scene explore --limit 6
python3 /mnt/f/dafeiyu/workbench/chat_artifact.py search-map --keywords '餐厅' --location '真实经度,真实纬度' --center-name '已确认的中心地点' --radius 1500 --scene explore
```

确认城市、起点或同名地点，只在缺失信息会改变结果时询问，不把 IP 定位当作用户位置。单地点精确匹配不明时先搜索核对 POI，不随意取同名结果第一条。

地点检索可使用已有高德 MCP，或 `query --tool maps_text_search --arguments '{"keywords":"博物馆","city":"杭州"}' --output /tmp/places.json`。详情工具 `maps_search_detail` 参数为 `{"id":"真实POI编号"}`。查询结果可保存在文件中，保留完整几何数据后再编写展示 JSON，执行 `create-map --input 文件路径`。

保留与问题有关且真实取得的营业时间、评分、照片、参考消费、商圈、交通等，不因模板不方便就只保留名称与地址。额外文字信息放入 point.details；天气可作为 map.weather 卡片附加到任一场景，注明查询时间。缺失的字段省略，不填写看起来真实的示例值。

出行图必须在 points 中显式提供真实起点和目的地，分别使用 `role=origin/destination`，由路线的 `origin_id/destination_id` 引用；多个目的地时逐一关联。从“我”出发时先读取有效定位，并显式提供该位置作为起点；漏传时，发布入口会在有效参照点和路线关系明确时补齐起点及关联，多目的地不猜终点。travel 模式不单独绘制 reference 标记，因此不能只检查参照卡片就声称起点已经显示。定位不可用时说明并等待用户刷新或指定起点，不猜测起点或路线。

正常发布的打车/驾车地图必须同时有起点标记、目的地标记、真实行车路径、路线距离和预计用时。通过工作台 `query --tool maps_direction_driving --arguments JSON --output 文件路径` 查询，工具入口 `amap_query` 使用同一实现：先整理 MCP 完整路径或分段坐标，仍缺轨迹时自动使用已配置且具有权限的高德 Web 服务 Key 调用 v3 驾车接口（`extensions=all`）补查一次。读取 `geometry_status`、`source` 和可能的 `warning` 后再发布；不要在自动补查失败后反复另起请求。路径、距离、用时和分段说明采用同一次查询的同一个方案，不拼接不同来源或不同方案。取轨迹、凭据读取和失败降级细则见 [驾车地图发布要求](references/map-data.md#驾车地图发布要求)，遇到缺轨迹时读取。公共查询入口已内置上述补查，直接绕过工作台调用外部 MCP 时不具备此保护。CLI 的输出文件保留完整结果，驾车工具结果保留完整 path，不使用通用的列表截断。

公交的步行、线路、上下车站及铁路等跨城段保留到 steps；部分轨迹用 path_segments 按真实路段分别绘制，缺失段保持为空，不串接两侧路径。位置关系图通过 `reference` 自动计算直线距离，不把直线写进 routes 以免变成交通方案；不把直线距离当作道路距离或据此推算交通用时。保留查询实际支持的路况口径；无实时路况数据时明确注明，驾车预计用时不包含未查询的等车时间。补查后仍未取得轨迹时，才可省略 path 降级展示已确认起终点及可靠数据，必须在地图和回复中说明“未取得路线轨迹”，不能声称路线已完整显示或用直线冒充道路。每种要展示的交通方式分别查询，原始 duration 通常以秒返回，转换后带单位。缺失字段不编造，不虚构评论、到站、拥堵、优惠等数据。MCP 能力不等于高德 App 全量信息，页面有高德跳转入口供继续查看。

多日行程用 days.stops 明确顺序与日期；同一地点可在多个日期引用。不要把评分或未知营业状态推断为“现在营业”，不要承诺实时导航或持续定位。

## 图示与数据图表

白龙、大小姐的正常回复经 cc-connect 共用飞书出口，即使用户正在工作台网页阅读，也默认使用下方 CLI 发布持久展示。只有确认是完全独立的网页专用出口时，才直接在正文中输出 `mermaid` / `dafeiyu-chart` 代码块。前端支持这些代码块不代表飞书能渲染它们。

cc-connect 交付图示或数据图表时，主动创建持久展示，原样附命令返回的 markdown：

```bash
python3 /mnt/f/dafeiyu/workbench/chat_artifact.py create-diagram --input diagram.json
python3 /mnt/f/dafeiyu/workbench/chat_artifact.py create-chart --input chart.json
```

输入格式、完整代码块示例和限制见 [图示与图表](references/charts.md)。持久化输入分别为 `{"title":"标题","diagram":"Mermaid源码"}`、`{"title":"标题","chart":{图表数据}}`；`dafeiyu-chart` 代码块只放内部图表对象。不能把任意 ECharts option 或 JS 作为图表数据。

数值只能来自已取得的数据或明确标注的估算/示例，注明单位与来源。缺失值为 `null`，不能补零。高德地图继续使用专用地图命令；比较真实路线用时可以另配图表，保留地点/路线标识与查询时间，秒转分钟后明确单位。同一份内容不要重复输出整段绘图代码和持久展示卡片。

Mermaid 不加入 frontmatter、初始化指令、HTML 标签、点击链接、外部图片或自定义样式。图表的配色和交互由工作台提供，模型只组织数据。语法或发布失败时如实说明，不声称已经画出。

## 其他 HTML

标准数据图表优先使用 `create-chart`，流程图优先使用 Mermaid；需要自定义筛选列表、对比页面或计算展示时，仍可调用 `create-html --input 文件路径`，输入为 `{"title":"标题","summary":"说明","html":"完整HTML"}`。CSS/JS 内联，自包含、适配窄屏、标题与字号紧凑、标注单位与来源；地图优先用场景模板，不重复生成宽标题与大留白。外部资源仅放行高德相关域名。

页面在无同源权限的沙箱运行，不能访问工作台 DOM、Cookie 或 API；不放入密码、MCP URL 或访问令牌。外链使用 `target="_blank" rel="noopener noreferrer"`。

## 交付

成功后在正常回复中原样附上返回的 markdown，工作台自动嵌入 HTML，历史可重新打开；不能只输出本地文件路径或 HTML 代码。链接失效或创建失败时说明实际情况，不声称已经展示。

其他文字渠道（包括飞书）保留打开链接。当前不自动生成地图截图或配置飞书链接预览；不能声称飞书消息中已有缩略图。若渠道无法保留链接，可以用代码块 `dafeiyu-artifact`，正文仅填真实返回的 32 位 id。
