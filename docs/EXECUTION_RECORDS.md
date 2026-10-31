# 执行记录、结果反馈与渠道投递

当前实现日期：2026-10-31。全局四层图与模块职责见[根目录 README](../README.md)。

## 页面与真实状态

侧栏「执行记录」汇总普通任务尝试与 Claude Code 轮次，可按类型、状态、任务名筛选。
详情显示目标、触发方式、已报告时间/费用、真实步骤、工具参数/输出、错误、结果、产物、各渠道投递与验收历史。
新事件到来时保留已展开内容、键盘焦点和滚动位置。

- Run 成功与投递成功分别保存，投递失败不会改写执行结果或触发原任务重跑。
- AI 一轮结束仅表示 `round_finished`。用户可填写实际依据，记录验收通过/未通过，保留独立验收历史。
- 网页 `stored` 表示记录可查看；桌面 `accepted` 表示广播接口已接受；飞书 `sent` 保存平台消息标识。三者均不表示已读。
- 每渠道有自己的尝试、目标、错误和回执。发送中断或结果不确定进入 `unknown`，不会自动重发。

## 实际模块与数据流

```mermaid
flowchart TB
    INPUT[网页 / 桌宠 / 飞书 / 时间]
    SCENE[场景：查询 / 提醒 / 通用执行]
    RUN[RunService 与后端]
    COMMIT[同一事务：Run 结果 + 兼容投影 + 结果事件]
    FEEDBACK[FeedbackFlow]
    INTENT[MessageIntent]
    F[飞书 Delivery]
    D[桌面 Delivery]
    W[网页 Delivery]
    VIEW[统一详情与验收]
    INPUT --> SCENE --> RUN --> COMMIT
    COMMIT --> FEEDBACK --> INTENT
    INTENT --> F
    INTENT --> D
    INTENT --> W
    COMMIT --> VIEW
    INTENT --> VIEW
    F --> VIEW
    D --> VIEW
    W --> VIEW
```

| 模块 | 当前职责 |
|---|---|
| `core/execution.py` | 类型化执行请求、运行控制、后端注册、重试与验收规则 |
| `core/infrastructure/runtime_repository.py` | Run/Attempt/验收存储；结果与事件事务提交；拒绝覆盖已提交结果 |
| `core/application/feedback.py` | 消费持久结果事实，调用文案/沟通能力，不实际发送 |
| `core/communication.py` | 沟通策略、渠道调用编排与不确定错误分类 |
| `core/infrastructure/messaging_repository.py` | 消费位置、发言去重、各渠道领取与尝试、固定目标和回执 |
| `reminder_core/communication.py` | 文案组合和旧通知记录适配 |
| `reminder_core/notifier.py` | 飞书投递宿主，兼容原通知接口；使用共同投递平台 |
| `companion/events.py` | 桌面投递宿主、资源提醒、旧事件导入；托管模式不猜测运行状态 |
| `execution/events.py` | 真实阶段、Claude 工具调用/结果和生命周期证据；不保存 thinking 内容 |
| `execution/service.py` | 旧记录读取适配、统一详情、受限产物读取 |
| `static/execution.js` | 统一记录、各渠道投递历史、用户验收及持续刷新 |

结果事件与发言投递是持久主链路；细粒度步骤是尽力采集的观测数据。步骤采集故障不改变业务结果，缺失结束事件会明确标为“缺少结束记录”。
反馈在结果提交后尝试消费；中断后由消息泵/派发器继续处理。发言、投递与消费位置同事务提交，重复消费不重复建消息。
实际网络/桌宠调用发生在投递领取事务之外，避免一个慢渠道锁住其他渠道。

## 接口

接口复用现有登录、Host/Origin 校验和修改请求 token。

| 接口 | 用途 |
|---|---|
| `GET /api/activity?kind=all&status=all&q=&limit=200` | 完整匹配计数与最近记录，上限 200 |
| `GET /api/activity/work:<id>` | 普通尝试详情，包括统一运行事实与消息 |
| `GET /api/activity/auto:<id>` | AI 轮次详情，包括后端尝试、消息和验收 |
| `POST /api/activity/cancel`，`{"id":"work:<id>"}` | 取消任务；auto 编号停止所属 AI 任务及后续轮次 |
| `POST /api/activity/verify`，`{"id":"auto:<id>","accepted":true,"evidence":"实际检查依据"}` | 保存用户验收记录；不改变技术执行状态 |
| `GET /api/activity/<key>/artifacts/<registered-id>` | 下载已登记产物，不接受任意文件路径 |
| `GET /api/messages` | 查询发言及独立渠道状态/尝试 |
| `GET /api/runtime/backends` | 查看已安装后端能力；不宣称未实现的 Codex 可用 |

旧 `/api/executions/<id>` 保留，任务页与 AI 轮次页打开同一新详情。

## 兼容与证据边界

历史执行仅建立统一索引，不重新发布过去的结果。旧通知按原状态导入；旧桌面 `shown` 只说明组合链路曾成功，单渠道回执仍记未知。
旧普通记录没有步骤时显示摘要；历史 Claude JSONL 可只读还原工具事件，没有时间就不补造时间。
持久事件最多读取最近 500 条，旧日志每份最多读取 2 MB、最多还原 500 条事件，超过时注明范围。
字段有展示长度/深度限制和常见凭据遮蔽；不等同于任意文本敏感信息识别。

文件产物仅来自成功的 Write/Edit/MultiEdit 结果，限制在任务目录内并排除敏感配置/目录越界。
下载上限 2 MB，读取当前文件；后续轮次可能继续修改它，不能作为不可变历史快照。通过 shell 创建但未报告的文件不会推断为产物。
模型总结与工具输出分开；运行成功和人工验收分开，未引入从自然语言自动判定目标完成的逻辑。

普通队列和 AI 批次继续管理各自任务计划，统一 Run 管理实际执行事实。正在进行的只读调用可能稍后才结束，但失效领取不能生成后续通知。
Claude 恢复依赖原会话，取消和恢复不会凭空获得后端不支持的能力。

## 验证

`workbench/tests/test_architecture_v2.py` 验证跨层依赖、提交后恢复、消费幂等、取消竞态、并发投递、未知发送、聊天真实编号/重放、提醒分流和独立验收。
`companion/tests/test_delivery_v2.py` 验证托管模式不猜测执行结果、部分渠道成功、明确渠道选择、旧混合状态迁移和不同静默规则。
原有任务、调度、模型、渠道、HTTP 和主动行为测试继续保留。浏览器使用临时数据验证桌面/手机界面和验收交互，没有发送真实消息或调用真实模型。
