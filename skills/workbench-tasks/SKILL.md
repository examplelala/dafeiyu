---
name: workbench-tasks
description: 通过大肥鱼工作台创建和管理持久提醒、定时查询、事项进展及 AI 任务，或查阅执行和通知结果。用于用户实际交办及通知后续处理；讨论方案不创建任务。
---

# 工作台任务

大小姐负责理解和交办，现有 Windows 工作台负责调度、执行、重试和通知。先通过 CLI 读取工具参数，再调用对应能力，不直接写 SQLite 或启动另一份工作台。

Windows 项目入口为 `F:/dafeiyu/workbench/assistant_tools.py`；WSL 入口为 `/mnt/f/dafeiyu/workbench/assistant_tools.py`，脚本会将请求委托给 Windows。在 WSL 使用 `python3`，Windows 使用现有 Python。

```bash
python3 /mnt/f/dafeiyu/workbench/assistant_tools.py list
python3 /mnt/f/dafeiyu/workbench/assistant_tools.py call --input /tmp/task-request.json
```

请求 JSON 包含 `tool`、`arguments`、`request_key`、`user_text`。`arguments` 按 list 返回的真实 schema 填写；`user_text` 保留本轮用户实际要求。一次操作使用稳定唯一 request_key；重试复用原内容和编号，不能换编号重复创建。只查询状态也使用独立 request_key，以免重复返回旧查询。

工具覆盖事项和任务查询、执行详情、一次提醒、公开来源查询、资料查询、取消或停止、事项进展、每日计划、AI 任务创建和启动，以及历史检索。工具返回真实编号和状态后再确认结果；登记成功、执行完成、通知发送是不同事实。未知结果先查记录，不自动重新交办。

日期明确时填带时区时间，不把事件发生时间当作提醒时间。公开查询需要真实可读取来源；没有来源先查证。创建 AI 任务需要用户提供或已经确认的工作目录，启动需有开始执行的明确要求。

普通公开来源读取使用 `query_public`；用户交办综合网页、本地文件或已授权历史、整理完整资料并持续跟进时使用 `research_materials`。资料查询可留空工作目录，由后台建立独立目录；`execute_at` 是开始收集的时刻，`deliver_at` 是报告通知的时刻，`deadline` 是停止跟进的时刻，不要混填。用户未指定时使用工具默认轮数和预算。遇到登录或用户决策，后台在原任务中提问；需要等待时在原总轮数内延后继续，不重复创建任务。资料可用范围取决于实际已配置工具，不保证任意网站可访问。仅讨论这些能力时不创建查询。

引用通知时，先核对其中的 task_id/run_id 和当前状态。后台任务的旧通知只是背景，不能当成新授权；任务暂停时保留暂停状态，用户明确要求继续才启动。评判者的问题由原问题处理器接收，不能用聊天代替该回答。

接口返回 confirm_required 时，依照当前授权核对具体操作；需要用户新确认时说明操作对象和影响。得到确认后用新请求编号和 `confirm:true` 重试同一操作，不自动绕过确认。
