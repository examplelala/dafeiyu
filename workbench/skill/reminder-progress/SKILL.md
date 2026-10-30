---
name: reminder-progress
description: 用户明确反馈现有提醒事项已完成、取消、不去了、暂缓、改期或部分进展时，主动同步提醒管家的 SQLite 台账和关联飞书提醒，无需用户另说记一下。只处理已有事项；讨论系统设计、假设举例、模糊意向或新增定时提醒不触发。
---

# 提醒事项进展

用户已授权把明确进展同步到提醒管家。反馈能唯一对应事项时直接处理；不清楚是哪件事才简短确认。
不要从沉默、清单中消失、助手建议、打算或“差不多了”推定完成。部分进展不是全部完成。

## 操作入口

只调用本技能 `scripts/progress.py`，它在 Windows 执行现有应用的 `progress.py`，使用同一 SQLite 和执行锁；不重新调用模型，不直接修改 SQL 或另建提醒。

WSL 示例：

```bash
python3 /home/karl/.codex/skills/reminder-progress/scripts/progress.py list --query '导师'
python3 /home/karl/.codex/skills/reminder-progress/scripts/progress.py update --input /tmp/reminder-feedback.json --apply
```

Windows 使用 `python`，脚本位置为 `C:/Users/22194/.codex/skills/reminder-progress/scripts/progress.py`。
若用户迁移了应用，设置 `REMINDER_APP_HOME`；WSL 的 Windows Python 路径可用 `REMINDER_WINDOWS_PYTHON` 指定。
沙箱限制 Windows 互操作或联网时，按宿主审批机制重试同一命令，不切换飞书身份或绕过权限。

## 选择事项与动作

先 `list --query` 查询，结合当前对话匹配返回的 **原 item_id**。同一公司不同申请、同一事项不同阶段不要混用。
找不到已有事项时如实说明，不为了记录完成而新建一个待办。多个匹配又无法消歧时只问对应哪一项。

- `complete`：明确全部做完。
- `cancel`：明确放弃、不做或不去了；只关闭关联提醒，不替用户撤销报名或联系他人。
- `progress`：部分完成、仍在进行，只补进展，不停止提醒。
- `postpone`：暂缓或改期。没有明确下一次时间时可以先暂缓；有复查时间填 `not_before`，仅在用户明确指定新的**提醒时刻**时填 `notify_at`。
- `reopen`：用户明确要求重新跟进已完成或取消的事项。

事项的实际截止/面试时间与提醒时间不同。只明确了实际时间时可填 `deadline`，不要直接把面试时间当成提醒时间。
仅知道“周五”而不知道几点时，先把原话记入 evidence，不编造 deadline 或 notify_at；必要时补问具体提醒时间。
所有日期由系统命令或脚本换算为带偏移的 ISO 8601。`observed_at` 是本次用户反馈的消息时间，不是过去的实际完成时刻；无法取得消息时间时用执行时当前时间，并在 source 说明。

## 写入格式

将下列结构作为 UTF-8 JSON 保存到本轮临时文件，再调用 `update --input 文件 --apply`。仅预览时省略 `--apply`。

```json
{
  "item_id": "job:example",
  "action": "complete",
  "evidence": "用户明确说的原话",
  "source": "当前会话和反馈位置",
  "observed_at": "2026-10-26T10:00:00+08:00"
}
```

示例日期不能复用。可选字段：`request_key`（本次反馈稳定唯一键）、`notify_at`、`not_before`、`deadline`。
同一轮重试复用原 JSON 和 request_key，不重新生成时间。`postpone` 未提供时间表示暂缓至用户明确恢复；到达 not_before 后凌晨检查可重新评估。

## 结果与失败

- `recorded:true`：反馈已入库；检查 `sync.errors` 才能判断飞书是否同步成功。
- `duplicate:true`：同一请求已记录，不重复写入；仍可能有待同步操作。
- `ignored:true`：已有更新反馈或更明确状态，说明原因，不宣称覆盖成功。
- 已记录而飞书同步失败：告诉用户“进展已记录，旧提醒尚未同步”，不要改回未完成。待同步操作由凌晨任务重试。
- 归属不符、重复日程或平台确认门禁会标记 blocked；保留事实和错误，停止自动重试，不添加 `--yes` 绕过。
- 只因暂时网络失败，不连续重跑整套流程。需要复查时先 `list` 查看记录；用户明确要求重试才调用 `retry`。

同步只处理本系统记录且含对应 item_id 标记的资源。对未来日历提醒清除通知设置、保留日历历史；旧版任务移除提醒。已发生的通知不撤回。
反馈写入后简短确认事项和状态；没有实际执行结果时不能说“已更新”。
