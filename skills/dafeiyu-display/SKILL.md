---
name: dafeiyu-display
description: 白龙、大小姐经 cc-connect 交付飞书和大肥鱼时，无论当前项目或目录，主动选择高德地图、Mermaid 图示、数据图表或交互 HTML。适用于地点路线、流程解释、数据比较和趋势，无需用户说画图；输出持久展示链接，不用 Codex 专用 visualize 标记或本地文件路径交付。
---

这是模型组织和展示结果的工具。空间关系、多个候选、多种交通方式、行程顺序等用地图更易理解时，可直接生成并嵌入；比较数值、趋势或解释流程时主动选择图表或图示。简单地址、单个数字、短答或用户明确偏好纯文字时无需生成。先简短回答结论，再把展示放在相关解释段落之间，避免重复粘贴整份页面内容，也不用先问用户是否要画图。新增图示和数据图表用于白龙、大小姐及其历史展示；小鱼本轮不接入，已有高德地图能力保留。

使用工作台入口 `/mnt/f/dafeiyu/workbench/chat_artifact.py`（Windows 为 `F:/dafeiyu/workbench/chat_artifact.py`）。脚本只写展示文件，不启动第二份工作台、不访问事项数据库。地图采用共用底图和四种场景面板，默认紧凑布局，地图占主要面积。

## 渠道优先，不依赖当前项目

白龙、大小姐都通过 cc-connect 交付飞书和大肥鱼，当前工作目录即使是 `F:\cc-connect` 或其他项目，也按本 Skill 发布展示。最终优先交付工具成功返回的持久链接；不要输出 Codex 桌面专用的 `visualize...` 或仅给本地 HTML 路径。若其他可视化 Skill 生成了文件，仍须转换为大肥鱼可用的展示。细则见 [cc-connect 渠道规则](references/channel-policy.md)。

## 选择场景

| 问题 | scene | 展示重点 |
|---|---|---|
| 某个公司/餐厅/景点在哪里、怎么样 | place | 精确地点、地址、营业时间、评分、照片、消费等可用详情 |
| 附近有哪些、这几个候选怎么选 | explore | 中心与范围、候选分布、距离与评分排序、对比表和详情 |
| A 到 B 怎么去、多家公司哪个通勤方便 | route | 明确起终点，按目的地分组比较交通方式、换乘与费用 |
| 一天去几站、几天如何安排 | itinerary | 日期、站点顺序、到达/停留时间与相邻站点间的交通 |

`auto` 根据 days、routes、中心点和地点数量选择。已知场景时明确指定，尤其不要把多日行程仅作为一串无序地点。字段与完整例子见 [地图数据](references/map-data.md) 和 [场景示例](references/scenes.md)；只在需要组织对应结构时读取。

## 获取数据与发布

已有真实 POI 编号时直接生成单地点详情：

```bash
python3 /mnt/f/dafeiyu/workbench/chat_artifact.py search-map --poi-id '真实POI编号' --scene place
```

关键词搜索与周边搜索：

```bash
python3 /mnt/f/dafeiyu/workbench/chat_artifact.py search-map --keywords '博物馆' --city '杭州' --scene explore --limit 6
python3 /mnt/f/dafeiyu/workbench/chat_artifact.py search-map --keywords '餐厅' --location '真实经度,真实纬度' --center-name '已确认的中心地点' --radius 1500 --scene explore
```

确认城市、起点或同名地点，只在缺失信息会改变结果时询问，不把 IP 定位当作用户位置。单地点精确匹配不明时先搜索核对 POI，不随意取同名结果第一条。

自定义组织使用已有高德 MCP，或 `query --tool maps_text_search --arguments '{"keywords":"博物馆","city":"杭州"}' --output /tmp/places.json`。详情工具 `maps_search_detail` 参数为 `{"id":"真实POI编号"}`。查询结果可保存在文件中，保留完整几何数据后再编写展示 JSON，执行 `create-map --input 文件路径`。

保留与问题有关且真实取得的营业时间、评分、照片、参考消费、商圈、交通等，不因模板不方便就只保留名称与地址。额外文字信息放入 point.details；天气可作为 map.weather 卡片附加到任一场景，注明查询时间。缺失的字段省略，不填写看起来真实的示例值。

路线通过 origin_id、destination_id 引用地点 id，多个目的地时逐一关联。公交的步行、线路、上下车站写入 steps。没有真实路径时省略 path，仍可展示距离、用时与换乘，不用直线冒充道路；直线参考明确使用 mode=straight。不要把中心点的直线距离说成步行或驾车距离。保留“不含实时拥堵”“参考值”等说明。每种要展示的交通方式应分别查询，取得真实 duration 和 distance 后填写带单位的用时与距离；原始 duration 通常以秒返回，不能把秒数误作分钟。不要只画起终点而遗漏已有的用时。没有返回某字段就省略，不能为追求高德 App 的完整外观填空栏或虚构评论、到站、拥堵、优惠等数据。MCP 的工具与返回字段是有限的，不能声称与高德 App 全量信息一致。页面有高德跳转入口供查看完整地点或当前方式的路线。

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
