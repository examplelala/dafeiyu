# 飞书聊天中的图表展示调研

核验日期：2026-11-19。本轮仅查阅官方文档与本地发送代码，没有发送飞书测试消息，也没有修改 cc-connect。

## 结论与当前实现

| 内容 | 飞书平台能力 | 当前白龙、大小姐出口 |
| --- | --- | --- |
| 柱状、折线、面积、饼/环等数据图表 | 消息卡片原生 `chart` 组件，使用 VChart spec | 尚无图表适配器，本版附工作台展示链接 |
| Mermaid | 飞书文档有独立文本绘图小组件；不能当作聊天 Markdown 能力 | 尚未生成预览图片，本版附工作台展示链接 |
| 高德交互地图与自定义 HTML | 普通聊天 Markdown 不运行任意 HTML/JS | 保留已登录工作台链接，点击打开交互页面 |

工作台网页的 ECharts/Mermaid 渲染与飞书客户端是两个不同出口，不能因为网页支持就声称飞书消息已能渲染。Aily 有自身的消息扩展语法，也不能据此判断 cc-connect 发送的普通机器人消息支持相同语法。

## 官方证据

- [卡片 JSON 2.0 图表组件](https://open.feishu.cn/document/uAjLw4CM/ukzMukzMukzM/feishu-cards/card-json-v2-components/content-components/chart)：采用 VChart 定义，支持多种数据图表与部分交互，不支持 JavaScript。应使用基本图种与属性，注意手机限制，单卡建议最多五张图。
- [卡片 Markdown](https://open.feishu.cn/document/feishu-cards/feishu-card-cardkit/components/markdown?lang=zh-CN)：消息富文本有指定语法范围，不是任意网页渲染器。
- [文本绘图小组件](https://www.feishu.cn/hc/zh-CN/articles/496118428959-%E4%BD%BF%E7%94%A8%E6%96%87%E6%9C%AC%E7%BB%98%E5%9B%BE%E5%B0%8F%E7%BB%84%E4%BB%B6)：文档内用 Mermaid；官方说明导入含 Mermaid 的 Markdown 文档不会自动转成绘图小组件。它不能作为聊天消息直接支持 Mermaid 的依据。

本地 `F:\cc-connect\platform\feishu\card.go` 的现有正文以 markdown 元素输出，尚未找到 `chart_spec` 或 Mermaid 转换。进展卡片已有 JSON 2.0 结构，不意味着正文已经转换图表；新增支持需修改发送链路并回归更新/折叠行为。

## 建议的后续适配

1. 保留当前统一业务图表 JSON，由工作台适配成 ECharts、飞书适配成 VChart，不要求模型写两套原生配置。
2. 图表卡片的开头、图表元素、后续说明按原叙述顺序排列，并附原工作台链接。明确 null/缺失值、单位、来源和示例/估算标记；验证 VChart 的缺失值语义后再启用。
3. Mermaid 在受控本地渲染器生成 PNG 后，经已有机器人图片上传能力取得 image_key，作为图片/卡片组件展示；继续附可查看源码和交互图的工作台链接。
4. 高德地图继续使用已有交互页面。可另加静态预览图片，但不将截图称为飞书内交互地图，也不为预览公开受登录保护的页面或凭据。
5. 处理卡片/图片过大、客户端兼容或转换失败时，回退为简短说明和原展示链接。保留工作台消息事件中的源图表数据，避免转为原生卡片后网页历史只剩文本或丢图。
6. 首先离线生成并验证卡片 JSON 和图片；如需发送真实测试消息，须由用户明确授权相应接收方与发送范围。当前“先看看”的请求不包含这一步。

以上是适配方向，不表示飞书原生图表或图片出口已经完成。
