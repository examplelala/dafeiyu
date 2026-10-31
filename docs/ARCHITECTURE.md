# 大肥鱼 / 小鱼 模块架构（历史基准）

> 本文保留 S1–S3 的历史设计和取舍。当前四层架构以[根目录 README](../README.md)为准；新执行/消息状态、聊天交办及持久事件见[V2 设计与实施状态](TARGET_ARCHITECTURE_V2.md)。下文的“待建”与“当前”不代表最新代码。

> 这份文档只回答两件事：**有哪些模块**、**模块之间怎么依赖**。
> 模块内部实现允许先丑着，后续演进不改变这里的边界和契约。

## 0. 一条原则

**一条"变化轴"一个模块。** 判断模块该不该存在，只问：它会不会独立地变？

| 变化轴 | 归谁 |
|---|---|
| 输入来源（飞书/桌面/网页/定时） | `channels` |
| 助手能做的事（提醒/搜索/日历/发消息） | `capabilities` |
| 业务规则（时间窗/去重/额度/优先级） | `domain` |
| 存储（SQLite→PG、表结构变） | `store` |
| 模型/网关（deepseek/glm/claude） | `brain` |
| 触发时机（每分钟/每天/事件） | `scheduler` |
| 跨模块的数据形状 | `contracts` |
| 装配与 HTTP | `app` |

## 1. 模块清单

```
core/                     两个进程共用的内核（不依赖任何业务模块）
├─ contracts.py           Event / Message / Receipt
├─ channels/              唯一外发出口（base / feishu）
└─ read_model.py          工作台库的只读投影（小鱼用，不写 SQL）

workbench/
├─ reminder_core/
│  ├─ capabilities/       唯一能产生副作用：remind / schedule / delete / items / message
│  ├─ domain（纯规则）     policy · schedules · followups 校验
│  ├─ store               store.py + repository.py + read_model 的来源
│  ├─ brain               model_adapter · prompt-scan · followups 结构
│  ├─ scheduler.py        tick()
│  ├─ notifier.py         通知 outbox → core.channels
│  └─ views.py            读模型
├─ app/                   routes（纯路由） + pages（登录页）
├─ serve.py               只做 socket / 认证 / 转发
└─ static/                页面资源

companion/                桌宠运行时：launcher / dsh-pet 桥 / TTS / 飞书入口
                          只消费 core.read_model 与 core.channels，不含业务
```

**已完成**：S1（统一出口）、S2（能力层，含 L2 确认）、S3（路由拆分 + 只读投影）、
任务/计划的删除与来源标记、规划轮的 say 输出。
`core/` 只放跨进程契约；业务能力留在 `workbench/reminder_core/`，避免 core 反向依赖业务。

## 2. 允许依赖（DAG，不能有环）

| 模块 | 可以 import | 禁止 |
|---|---|---|
| `contracts` | 无 | 一切 |
| `domain` | contracts | store / brain / channels / capabilities / app / 任何 IO |
| `store` | contracts | domain / brain / channels / capabilities / app |
| `brain` | contracts | store / channels / capabilities / app |
| `capabilities` | contracts · domain · store · `brain.generate` | channels / app · `brain.plan` |
| `scheduler` | contracts · capabilities · store | channels / brain / app |
| `channels` | contracts | 其他一切（含 domain） |
| `app` | 全部 | — |

两条必须守住：

- **brain 不碰 store**：事实由调用方用 `store/read_model` 取好，作为纯数据传入。
- **channels 不写业务**：通道只负责发，禁止出现"现在 21 点就别发"这类判断。

## 3. 冻结契约（模块内部随便改，这 6 个形状不改）

| 契约 | 字段 | 状态 |
|---|---|---|
| `Event` | `id, source, actor, text, at, ref` | ✅ 已定义（S1 未接入） |
| `Message` | `channel, text, key, target` | ✅ 已定义 |
| `Receipt` | `channel, message_id, at` | ✅ 已使用 |
| `Action` | `name, args` | ⬜ 待 S2 |
| `Result` | `ok, payload, error, cost_usd, run_id` | ⬜ 复用在 `ExecutionResult` |
| `Job` | `id, kind, args, at, status, run_id` | ⬜ 复用 `work_tasks` |

协议：

```
Channel    .send(Message) -> Receipt
Capability (args, ctx) -> Result   + level: L0/L1/L2
```

**DB schema 不冻结**——它被 `store` 挡住，本来就该能自由演进。

## 4. 未来功能落点（证明只增不改）

| 要做的事 | 动的模块 | 不动 |
|---|---|---|
| 规划轮三输出（提醒/搜索/现在说） | `brain.plan` + `capabilities.schedule` + `domain` | store · channels · app · contracts |
| 小鱼能"记得提醒我" | `capabilities.remind` + brain 工具清单 | 其余全部 |
| 主动说重要的事 | `domain.proactive` + `capabilities.proactive` | store · channels · app |
| 日历兜底分级 | `capabilities.calendar` + `domain` | 其余全部 |
| 接微信/语音 | `channels/wechat.py`、`channels/voice.py` | 其余全部 |
| 换 SQLite→PG | `store/db.py` | 其余全部 |
| 加确认/权限 | `capabilities` 的 level + `app` 中间件 | domain · store · channels |
| 加 trace 面板 | `store/runs` + `app` | 其余全部 |

## 5. 反模式（会逼出第二次大改）

1. `utils.py` 万能包 —— 依赖图作废
2. `domain` 里出现 `sqlite3` / `requests` —— 规则无法单测
3. `capability` 里直接 `requests.post(feishu)` —— 出口 다시 散
4. `brain` 直接写库或发消息 —— 换模型时副作用失控
5. `channel` 里写时间/额度判断 —— 策略永久分裂

## 6. 守护规则（不靠自觉，靠测试）

| 检查 | 放在哪 |
|---|---|
| import 方向符合第 2 节 | `tests/test_imports.py`（待建） |
| 6 个契约字段快照 | `tests/test_contracts.py`（待建） |
| 每个 capability 有 level + 幂等 | `tests/test_registry.py`（待建） |
| `channels` 里禁止 `sqlite3` / `domain` | grep 检查 |
| `capabilities` 里禁止 `lark` / `requests` / `pet.say` | grep 检查 |
| 共享出口的行为（幂等键、回执、无消息 ID 视为不确定） | `workbench/tests/test_channels.py` ✅ |
| 每个 capability 有 level，L2 必须确认 | `workbench/tests/test_capabilities.py` ✅ |
| 扫描失败重试 / 同日去重 | `workbench/tests/test_retry.py`、`test_followups.py` ✅ |

## 7. 迁移计划

| 步骤 | 内容 | 状态 |
|---|---|---|
| **S1** | `contracts` + 统一出口 `core.channels.feishu`；通知队列不再 `redirected` | ✅ 完成 |
| **S2** | `capabilities`（remind / schedule / cancel / item / message）+ L1/L2 级别 | ✅ 完成 |
| **S3** | `serve.py` 拆出 `app/routes.py`；`context.py` 改用 `core.read_model` | ✅ 完成 |
| **核心** | 扫描失败 30 分钟重试一次；同一事项同一天同类安排去重 | ✅ 完成 |

功能（规划轮三输出、主动说重要的事）排在 S1 之后、S3 之前——它们只新增文件，不改边界。

## 8. 已知取舍

- 两个进程（8765 工作台、桌宠）仍同仓不同目录；`companion` 通过 `fish_link` 被载入 8765 进程。S3 再拆契约。
- 绑定关系（profile / chat_id）目前放在 `companion/data/feishu-chat.json`，由 `core.channels.feishu` 读取；单一来源，不复制。
- `notify-channel.json` 只保留 `off` 语义；`feishu` 与 `fish` 现在等价，都走小鱼。
