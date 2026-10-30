# 模块与执行规范

本项目使用单个 Python 项目和单个 SQLite 数据库。模块通过明确的数据接口交接。

## 主流程

对话 skill / 网页 / CLI → TaskService → 任务存储 → Scheduler → 就绪队列 → Worker → ExecutorRegistry。
执行结果交回 TaskService，按策略形成通知请求；NotificationDispatcher 消费通知请求并调用 Sender。
Windows 仅负责唤起 runtime.py tick，runtime 是组合入口，不在 Scheduler 内启动模型或发送消息。

## 边界

| 模块 | 职责与接口 |
|---|---|
| contracts.py | ExecutionResult、Notification、Receipt、Executor/Sender 协议和请求校验 |
| task_service.py | 接收任务、上下文准备、状态转换、重试策略、结果通知内容 |
| scheduler.py | 根据时间把到期任务变为就绪，调用 repository；不导入执行、模型和通知实现 |
| executors.py | execute(params) → ExecutionResult，查询和扫描只返回结果 |
| notifier.py | Sender 发送到已验证的本人；Dispatcher 处理通知队列及回执 |
| repository.py | 所有新任务/队列的 SQL、原子领取、租约、幂等和历史 |
| sources.py / model_adapter.py / web_fetcher.py | 外部数据、模型网关、公开网页的具体适配器 |
| reminder_service.py / policy.py / calendar_delivery.py | 兼容已有提醒业务，分离业务判断、纯规则与飞书日历通知 |
| runtime.py | 组合和启动模块；任务执行期间不占用调度器 |
| tunnel.py | 按需启停公网隧道、发现地址、监测进程退出；不参与任务调度和执行 |

runner.py 保留旧扫描 CLI 和函数入口，扫描也通过 TaskService 和 ScanExecutor 执行。
progress.py 继续负责用户反馈和旧提醒同步，同时使关联的新查询任务及未发送通知失效。

## 数据

- items：长期事项。查询成功不等于事项完成。
- work_tasks：一次即时/延迟任务，含执行时间、补跑期限、关联事项和通知策略。
- work_runs：执行尝试；重试保留每次结果和费用记录。
- work_notifications：独立通知队列；发送重试复用执行结果和消息幂等键。
- task_schedules：周期规则。每日 03:00 扫描是其中一个周期任务。
- runs / reminders / progress_events / reminder_jobs：保留已有历史、服务端提醒和反馈同步记录。

所有时间都用带偏移的 ISO 8601，并统一归一到 UTC+8。sources 必须是公开 HTTP/HTTPS 来源。
已创建任务通过 request_key + 请求摘要防止重复；重复键不能用于不同任务。

## 状态与失败

任务：pending → ready → running → completed / retry / failed / expired。
取消或暂缓可使旧执行版本失效。执行完成前核对领取令牌、版本和关联事项状态；失效结果不产生通知。
失去执行进程的租约到期后，重新派发只读查询；旧进程不能覆盖新结果。

通知：pending → sending → sent / retry / failed / unknown。
sent 只表示平台返回了消息 ID，不表示已读。发送不确定或进程中断时保留 unknown，避免长期盲目重发。
明确拒绝可重试最多三次，收件人在首次尝试时固定为经过验证的本人；账号变化后停止发送。

查询来源失败不等同于“尚未开始”。结果包含来源和时间；有来源缺失的否定结果会降为 uncertain。
第一版读取指定页面和公开文本，不负责登录、验证码或依赖浏览器渲染的网站。

## 测试与发布

测试使用临时 SQLite 和模拟 Executor/Sender。调度测试只验证派发，不触发网络。
发布先备份脚本和数据库，再做增量建表；已有事项、提醒和进展数据不作重置。
Windows 每分钟唤起轻量 tick；没有到期任务就退出，有任务才启动独立 worker。每日 03:00 的旧触发保留为唤醒入口，统一调用 tick。

## 本地与公网访问

管理服务默认只监听 127.0.0.1，本地直接访问。公网隧道默认关闭，不恢复上次的开启状态。
前端通过带来源校验和会话令牌的 start/stop API 操作 TunnelManager，轮询状态并展示可复制的当前链接。
只有当前运行隧道的域名允许远程访问，仍需访问口令；公网关闭或进程异常退出后清除地址并拒绝旧域名。
启动隧道异步获取地址，重复开启不会重复启动进程；关闭和正常退出会停止所持有的进程。
