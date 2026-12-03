# 大肥鱼

个人工作台以大小姐（Claude Code）作为主要聊天与交办入口。桌面小鱼保留展示和主动通知，日常对话与随机闲聊已停用；白龙、哈基米保留代码、配置和历史，前端不再展示。
文本箱作为独立工具放在“文件”下方；通知通过全局右上角铃铛查看，复用原任务与执行记录。大小姐通过 `skills/workbench-tasks/` 调用运行中的 Windows 工作台，任务调度和投递继续在公共后台持久运行。

8765 现提供独立的 Codex、Claude 聊天记录页，统一检索已接入的本机历史并保留角色、项目与 Windows / WSL 来源。小鱼通过同一记录服务查证过往讨论；原始会话保持只读。[来源与范围](workbench/README.md#codex--claude-聊天记录)。

本文描述 **2026-10-31 四层改造后的代码**。[工作台说明](workbench/README.md)与[小鱼说明](companion/README.md)提供操作细节；[V2 设计决策](docs/TARGET_ARCHITECTURE_V2.md)记录设计依据与实现范围。

## 整个系统采用四层

| 层 | 作用 | 当前实现 |
|---|---|---|
| **接入层** | 接收网页、桌宠、飞书、CLI 和时间触发；认证、解析和响应 | `serve.py`、`app/routes.py`、小鱼/飞书桥、`tasks.py`、`runtime.py` |
| **场景编排层** | 表达聊天、主动、提醒、查询、通用执行、执行反馈的顺序与分支 | `core/application/`；`app/application.py` 装配能力、兼容原有业务入口 |
| **能力层** | 上下文与推理、事项/计划/工具、执行控制、沟通策略与投递控制 | `core/reasoning.py`、`execution.py`、`communication.py`、既有业务能力服务与 `capabilities/` |
| **基础设施层** | 实现仓储、事务、事件队列、模型网关、进程及渠道协议 | `core/infrastructure/`、`core/channels/`、既有 SQLite/CLI/桌宠适配器 |

这是模块化单体。四层是职责和依赖边界，不是四个进程；原有业务服务通过适配迁移，保留历史数据和外部入口。
核心能力与通用场景不导入 SQLite、工作台或桌宠实现；具体仓储和后端由装配入口注入，已有业务表的 SQL 继续由其兼容仓储维护。

```mermaid
flowchart TB
    IN["接入层<br/>网页 / 桌宠 / 飞书 / 时间触发"]
    FLOW["场景编排层<br/>聊天、主动、提醒、查询、通用执行"]

    subgraph CAP["能力层"]
        CONTEXT["上下文与推理"]
        WORK["会话、事项、计划与业务工具"]
        RUN["统一执行运行时<br/>Run、重试、取消、验收"]
        BACKEND["执行后端<br/>查询 / 业务 / Claude Code / Codex"]
        MESSAGE["沟通决策<br/>是否说、何时说、如何表达"]
        DELIVERY["投递平台<br/>各渠道独立状态与回执"]
    end

    EVENT["已提交的执行结果事件"]
    FEEDBACK["执行反馈流程"]
    CHANNEL["飞书 / 桌面 / 网页"]
    INFRA["基础设施<br/>仓储、模型网关、进程、渠道适配"]

    IN --> FLOW
    FLOW --> CONTEXT
    FLOW --> WORK
    FLOW --> RUN
    FLOW -->|"主动对话 / 到期提醒"| MESSAGE
    RUN --> BACKEND
    RUN --> EVENT
    EVENT --> FEEDBACK
    FEEDBACK --> MESSAGE
    MESSAGE --> DELIVERY
    DELIVERY --> CHANNEL
    CAP --> INFRA
```

图中的 **Codex 是后端扩展位置**；当前注册 `query`、`scan`、`claude-code`，并未实现或启动 Codex 后端。
提醒使用独立提醒场景准备消息，不再通过只返回文本的 `NotifyExecutor`。

## 各模块的结构与职责

| 模块 | 内部结构 | 提供什么 |
|---|---|---|
| **接收与采集** | HTTP/桌宠/飞书/CLI 输入；公开网页、飞书记录、历史对话采集 | 可信调用来源、已校验输入和带来源的材料；外部资料不作为执行指令 |
| **会话与业务工具** | 会话消息镜像、操作日志；事项/任务/计划；受控能力注册 | 真实业务编号、幂等创建/取消、进展更新；模型不能自行声明操作成功 |
| **上下文与推理** | `ContextReasoner` 组合上下文提供器与网关；查询/扫描结构化推理；模型降级 | 普通回复、工具提案、查询结论和扫描计划；推理不直接拥有投递状态 |
| **场景编排** | `ChatFlow`、`WorkFlow/QueryFlow`、`ReminderFlow`、`AgentFlow`、`ProactiveFlow`、`FeedbackFlow`、`ScheduleFlow` | 组合能力，控制调用次数、时间、必要分支与后续关联 |
| **统一执行** | `RunService`、`RetryPolicy`、`ResultVerifier`、后端注册；运行/尝试/验收仓储 | 两类执行共享 Run 记录与控制语义；普通尝试和 AI 轮次各自可追踪 |
| **执行后端** | 查询/扫描适配器、`ClaudeCodeBackend`；原 CLI 会话及工具循环 | 实际任务执行、工具事件、结果与费用；后端声明取消和恢复边界 |
| **沟通决策** | `CommunicationPolicy`、结果文案组合、`MessageIntent`、静默/失效/优先级 | 为什么发、发什么、向哪些渠道发；精确提醒与随机聊天采用不同策略 |
| **独立投递** | `DeliveryService`；每渠道领取、尝试、固定目标、回执、重试、`unknown` | 飞书/桌面/网页分别记录状态；投递失败不重新执行原任务 |
| **存储与运行支撑** | SQLite、结果事件、消息泵、模型网关、CLI 子进程、锁、原版桌宠适配 | 持久化、后台唤起与协议 IO；不判断业务上该做什么 |

## 已接通的场景

### 聊天交办

```mermaid
sequenceDiagram
    participant U as 网页/桌面/飞书
    participant C as ChatFlow
    participant R as 上下文与推理
    participant A as 业务/执行能力
    participant J as 会话与操作日志
    U->>C: 用户请求
    C->>J: 记录请求关联
    C->>R: 上下文与受控工具定义
    R-->>C: 回复或工具提案
    C->>J: 幂等领取操作
    C->>A: 校验后创建/查询/取消
    A-->>C: 真实编号与状态
    C->>J: 保存操作结果
    C-->>U: 回复与实际操作记录
```

聊天工具包括：创建提醒、即时/定时公开信息查询、查看任务与执行、取消普通任务、停止执行、更新事项、创建/启动指定目录的 AI 任务。
同一个请求的重放复用已保存结果；参数发生变化时要求核对原操作，不重复创建。操作中断或失败不会被改写成成功。
工具循环有次数与时间上限；直接任意 shell 和即时外发消息没有作为聊天工具暴露。已有 L2 业务操作继续需要明确确认。
原版 DSH-PET 的历史保留为只读资料；当前日常聊天由大小姐原有会话维护，工作台 Skill 的交办另记幂等操作与结果。

### 执行、结果事件与反馈

1. 时间或用户触发创建任务，场景完成业务校验和上下文准备。
2. Run 服务检查状态、取消和请求约束，调用已注册后端；提醒场景直接准备保存的文案。
3. **执行结果、兼容投影和结果事件在同一事务提交。** 重复提交不能覆盖已完成结果。
4. `FeedbackFlow` 消费持久结果事件，组合文案、创建发言意图和各渠道投递，再提交消费位置。
5. 投递平台分别处理飞书与桌面；网页状态 `stored` 仅表示可查看，不表示已读。

结果反馈消费失败时事件留在队列，不改写执行结果。管理服务的消息泵、分钟派发器和小鱼消费入口共享事务领取，避免并发双发。
管理服务的消息派发不要求桌宠在线；桌面离线不阻碍飞书处理。

普通任务按既有期限、领取令牌、版本和有限重试执行。Claude 后端沿用原会话和有限轮次，同一轮的模型降级是独立 Attempt，不再增加外层重试。
任务定义仍有两种调度控制器：普通任务队列与 AI 批次；它们共享运行协议与结果事实，没有强行合并两套会话生命周期。
AI 批次默认在每轮后进入独立评判：评判者读取证据并生成下一轮指令，需要用户选择时通过小鱼飞书卡片等待回答；确认目标完成或轮次用完后结束。评判模型、预算和任务上下文独立保存，具体行为见 [AI 执行者与独立评判者](workbench/README.md#ai-执行者与独立评判者)。

### 后台主动通知（当前）

小鱼随机闲聊已停用；以下主动对话描述为旧版设计记录。当前保留到期提醒和任务执行后的通知，独立模型问答已迁到大小姐。

### 原三类主动交互（历史）

- **主动对话**：随机机会 → 忙闲/静默/每日额度 → 上下文与生成 → 发送前复核 → 发言意图 → 独立投递。
- **定时主动对话**：保存提醒任务 → 到期 → 提醒场景 → 发言意图 → 独立投递。
- **定时执行后主动反馈**：到期查询/扫描或 AI 执行 → 提交结果事件 → 反馈流程 → 发言意图 → 独立投递。

工作台托管模式不再靠限量快照猜测执行完成，也不按消息标题判断是否再发飞书。
旧事件的标题解释仅保留在一次性兼容导入中；旧 `shown` 是混合结果，迁移为渠道结果未知，不补造双渠道成功。
原版 `automaticWhispers` 继续关闭，由本项目的主动策略和投递链路负责发言。

## 执行记录与验收

侧栏「执行记录」统一显示普通尝试与 AI 轮次，支持筛选、实际步骤、参数/工具输出、错误、模型尝试、文件产物与各渠道投递历史。
运行中每 5 秒刷新，并保持展开状态、焦点及滚动位置；历史缺少步骤或时间时明确标注。

侧栏「时间线」是只读聚合视图，按未来时间汇总开放事项截止、未来提醒、待执行任务、周期计划和 AI 任务下一轮。它不复制业务记录，点击条目回到对应事项、任务或 AI 任务操作。

AI 本轮结束、批次轮数用完、文件写入成功与目标验收是不同事实。用户可在详情中记录验收通过/不通过及实际依据，保存独立验收历史，不修改执行结果。
文件产物限成功文件工具确认的任务目录内路径；下载上限 2 MB，读取当前文件，不冒充历史快照。详见[执行记录说明](docs/EXECUTION_RECORDS.md)。

## 代码位置

```text
core/
  contracts.py                 共享调用、执行、发言、回执契约
  reasoning.py                 上下文与推理能力
  execution.py                 运行控制、后端注册、重试和验收规则
  communication.py             沟通策略与独立投递编排
  application/
    chat.py                    有界聊天工具循环
    feedback.py                结果事件反馈场景
    scenes.py                  查询、提醒、通用执行、主动与调度场景
  infrastructure/
    schema.py                  新增持久化结构
    runtime_repository.py      Run / Attempt / 验收
    messaging_repository.py    发言 / 渠道 / 投递尝试 / 结果消费
    conversations.py           会话与幂等操作日志
    pump.py                    后台消息派发宿主
  channels/                    飞书协议与回执适配
workbench/
  serve.py                     HTTP 鉴权、装配和生命周期
  app/application.py           场景装配与旧业务能力适配
  app/routes.py                HTTP 输入/输出映射
  reminder_core/
    repository.py              任务队列与旧表事务投影
    task_service.py            任务规则、扫描结果应用
    worker.py                  后台执行场景宿主
    execution/backends.py      查询/扫描/Claude 后端适配
    execution/service.py       统一详情和产物读取投影
    execution/events.py        真实阶段/工具证据适配
    timeline.py                未来事项、提醒与任务的只读聚合
    communication.py           结果文案与旧通知迁移适配
    notifier.py                飞书投递宿主与旧通知接口兼容
    capabilities/              提醒、任务、事项等业务工具
  runtime.py                   时间触发与进程装配
companion/
  service.py                   桌宠/模型/飞书接入装配
  memory_store.py              保留的历史偏好与记忆存储
workbench/app/
  notifications.py             只读通知投影
  notification_replies.py      通知回复到原任务或大小姐窗口
  assistant_tools.py           大小姐 Skill 的幂等操作边界
  tool_registry.py             共用工具参数与业务适配
  speech.py                    主动机会、偏好与生成宿主
  events.py                    发言展示、到期资源提醒和旧事件适配
  feishu_chat.py               自用飞书接收、绑定与普通回复
```

## 数据与兼容

| 数据 | 当前归属 |
|---|---|
| 事项、计划、普通任务、AI 批次 | 原业务表和对应能力服务 |
| 执行事实与尝试 | `runtime_runs`、`runtime_attempts`；原 `work_runs/auto_turns` 保留为兼容投影 |
| 真实步骤与工具证据 | `execution_events` 与原 CLI JSONL；不保存 thinking 块 |
| 待消费执行结果 | `result_events`；与结果一起提交，处理后保存消费状态 |
| 发言与渠道状态 | `message_intents`、`message_deliveries`、`delivery_attempts` |
| 验收依据 | `runtime_verifications` |
| 交办关联与防重复 | `conversations`、`conversation_messages`、`action_requests` |
| 原版聊天、长期偏好 | 原 DSH-PET 历史与 `companion/data/`；保留原格式 |

新表增量建立，历史执行只建索引，不生成过去的结果反馈。旧飞书通知按原状态导入，`sent/unknown` 不重新排队。
发送超时、回执缺失、进程中断等结果不确定时停止自动重发；明确未发送的错误才有限重试。目标在发送前固定，绑定变化不会转发给另一个会话。

## 当前局限与扩展

- 保持单机、个人使用和 SQLite。多用户隔离、分布式 worker、数据库替换仍需独立设计。
- Codex 只是后端接口扩展位。新增后端需声明执行/取消/恢复语义并实现真实事件、结果和验收适配。
- 原查询仅处理指定公开 HTTP/HTTPS 页面或文本，不提供登录、验证码和通用交互浏览器。
- CLI 原生恢复依赖原会话；不能保证未知外部副作用恰好一次。自动验收不从模型总结推断，当前支持结果规则与用户记录的验收依据。
- 旧业务仓储、扫描/进展服务仍保留其 SQL 与平台适配；新核心场景/能力的依赖边界有测试守护，尚未把所有历史文件重新排列为同一目录结构。
- 现有 Windows/WSL、Claude CLI、lark-cli、本机网关、用户登录与联网要求继续适用。

新增场景组合现有能力；新增业务工具同时定义参数、校验、幂等和授权；新增渠道复用发言意图与独立投递状态，不再复制执行队列。

## 启动与验证

桌面“小鱼”快捷方式通过 `companion/launcher.py` 复用/启动网关、8765 工作台和 8767 桌宠。
单独启动工作台：

```powershell
cd F:\dafeiyu\workbench
python serve.py
```

工作台服务需重启后加载新后端代码。已有任务和历史保留，启动不会重播历史结果。

```powershell
cd F:\dafeiyu\workbench
python -m unittest discover -s tests -v
cd ..\companion
python -m unittest discover -s tests -v
```

测试使用临时数据和替身，覆盖任务/投递分离、事件恢复、并发防重、取消竞态、聊天真实回执、验收、HTTP 和原有主动行为；核心依赖方向也有检查。
浏览器另验证桌面/手机布局。外部真实网关及 Windows 桌宠联调与本地替身测试分开记录。

数据与密钥已由 `.gitignore` 排除：`workbench/reminder.sqlite3`、`auto-state/`、`manager.key`、`remote-access.key` 与 `companion/data/`。
