# 白龙、大小姐的正文图示与数据图表

用图能够帮助理解时主动展示，不需要用户说“调用 Skill”。用户要求只用文字时遵从。短答案不强行插图；缺少数据先查询或询问，不能编造真实统计。

白龙、大小姐经 cc-connect 交付时，默认使用下述 CLI 发布并附真实返回链接；用户在工作台网页阅读同一回复，也使用这一出口。只有已确认的独立网页专用出口才直接输出绘图代码块。不要交付 Codex 桌面专用可视化标记或仅给本地路径。

## Mermaid

网页回复可以直接在解释之间写：

```mermaid
flowchart LR
  A[取得真实数据] --> B[整理比较]
  B --> C[展示结论]
```

支持 `flowchart` / `graph`、`sequenceDiagram`、`classDiagram`、`stateDiagram-v2`、`mindmap`。最多 16000 字符和 250 行/分号，渲染边数最多 300；复杂问题拆成小图。工作台统一样式，不添加 `classDef`、`style`、`linkStyle`、frontmatter、初始化指令、HTML、外部图片/链接或点击回调。

发布输入 `diagram.json`：

```json
{"title":"数据处理流程","diagram":"flowchart LR\n A[取得数据] --> B[比较] --> C[展示]"}
```

执行 `python3 /mnt/f/dafeiyu/workbench/chat_artifact.py create-diagram --input diagram.json`，原样把返回 `markdown` 放在回复对应位置。网页嵌入，飞书保留打开链接。

## 数据图表

网页直接写 `dafeiyu-chart` 代码块，内部是下列 JSON。这里是格式示例，不是用户真实数据：

```dafeiyu-chart
{
  "version": 1,
  "type": "bar",
  "title": "每月完成事项",
  "data_status": "example",
  "description": "仅用于说明图表格式",
  "unit": "项",
  "x_label": "月份",
  "y_label": "完成数",
  "labels": ["九月", "十月", "十一月"],
  "series": [{"name":"完成数","values":[12,0,null]}],
  "sources": [{"label":"格式示例"}]
}
```

完整围栏会转换为图表，后面可以接解释文字。不要再复制同一数据的长表格；用户可以点击“查看数据”。

持久发布使用 `chart.json`，其结构是 `{"title":"标题","chart":上面的图表对象}`。命令为 `python3 /mnt/f/dafeiyu/workbench/chat_artifact.py create-chart --input chart.json`，成功后附真实返回链接；不要把包装对象放进 `dafeiyu-chart` 代码块。

| 字段 | 规则 |
| --- | --- |
| `type` | `bar`、`line`、`pie`、`donut` |
| `horizontal` | 布尔值，仅用于 `bar`，得到条形图 |
| `area` | 布尔值，仅用于 `line`，得到面积图 |
| `stacked` | 布尔值，仅用于 `bar` 或 `line` + `area:true` |
| `labels` | 1–2000 个分类字符串，各最长 120 字 |
| `series` | 1–8 组 `{name,values}`，每组与 labels 等长，合计最多 2000 个数值位置 |
| `values` | 有限数字或 `null`，绝对值不超过 1e15；`null` 缺失，`0` 真实零值 |
| `unit` | 同张图共用量纲；不同单位拆图 |
| `data_status` | `observed` 已取得、`derived` 计算结果、`example` 示例、`estimate` 估算 |
| `sources` | 最多 12 个 `{label,url?}`；URL 只能是无凭据的 HTTP/HTTPS 链接 |
| `queried_at` | 可选，实际查询时间；没有就省略，不伪造实时性 |
| `related_artifact_id` | 可选，实际关联的 32 位地图展示 id |
| `references` | 可选，与 labels 等长，每项仅含已有 `point_id` / `route_id` |

饼图、环形图只用一组非负数值，已知值总和必须大于零。存在缺失项时图表会说明占比仅基于已知值。总输入不超过 128 KB，不添加未知字段、formatter、函数、ECharts option 或任意 HTML。

地图继续保留高德的场景和数据。需要地图旁边的通勤柱状图时，用高德已返回的真实 duration，先换算到相同单位再比较，明确是否含实时拥堵；没有返回的用时保留 null。不要用 ECharts 的地图代替高德底图。
