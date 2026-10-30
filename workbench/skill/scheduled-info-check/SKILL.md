---
name: scheduled-info-check
description: 用户明确要求现在或在指定时间查询公开信息、查看公告是否发布或事项是否开始，并在查询完成后通知本人时，登记即时或定时执行任务。只支持可直接读取的公开 HTTP/HTTPS 网页或文本；单纯定时提醒走 feishu-reminder，事项完成或改期反馈走 reminder-progress。
---

# 查询信息并通知

任务管理、调度、执行和发送已分开。此技能负责把用户的明确请求登记到提醒管家，不用常驻聊天或 sleep 等待。
只向当前登录用户本人发飞书机器人结果通知，不替用户报名、提交材料、登录网站或联系他人。

## 登记

使用本技能目录的 `scripts/tasks.py`。WSL 示例：

```bash
python3 /home/karl/.codex/skills/scheduled-info-check/scripts/tasks.py list
python3 /home/karl/.codex/skills/scheduled-info-check/scripts/tasks.py create --input /tmp/info-check.json
python3 /home/karl/.codex/skills/scheduled-info-check/scripts/tasks.py create --input /tmp/info-check.json --apply --run-ready
```

Windows 使用 `python C:/Users/22194/.codex/skills/scheduled-info-check/scripts/tasks.py`。
脚本支持 `REMINDER_APP_HOME` 和 WSL 下的 `REMINDER_WINDOWS_PYTHON`。沙箱限制时申请宿主允许的重试，不绕过权限。

根据用户请求写 UTF-8 JSON 文件：

```json
{
  "title": "检查某机构正式招聘公告",
  "action": "query",
  "question": "所查官方来源有没有发布正式招聘公告？如有，请概括时间、岗位及入口。",
  "sources": ["https://example.com/official-notices"],
  "execute_at": "2026-10-30T10:00:00+08:00",
  "notify": true,
  "request_key": "本次会话请求的稳定唯一键"
}
```

示例网址和日期不能当作真实来源及时间。执行时间由工具换算，必须带时区；这是开始查询的时间，结果完成后立即发送。
现在执行时省略 execute_at。未给具体时刻且没有既定约定时简短确认，不能把实际考试/截止时间直接当成查询时刻。
sources 是 1–5 个能直接读取的官方网页、公告列表或公开文本/API 链接。用户没给链接时先用现有网页工具定位并核实，不编造来源。
需要登录、验证码或浏览器操作的来源暂不支持，必须说明限制。这里只检查指定来源，不能承诺全网监控。
可选 item_id 关联已知事项；先用 reminder-progress 查询原 ID。关联事项完成/取消后，其未执行任务和未发送结果通知也会停止。
默认补跑窗口为执行时间后 24 小时，可用 expires_at 指定更适合的带时区截止时间；电脑需在执行时开机联网。

省略 --apply 仅校验预览。--apply 保存任务，--run-ready 立即唤起就绪任务的执行器；未来任务由调度器派发。
同一请求重试复用原 JSON 和 request_key。成功登记不代表已经查询或发送，按响应中的 task.status 如实反馈。

## 结果和管理

结果区分“查到”“所查页面未发现”“暂不能确认”和“查询失败”，并包含来源和查询时间。
没有公告和查询失败不能混为一谈。用户要求查询后通知时默认每次都汇报，包括失败。
通知记录只代表平台接受发送，不追踪已读；发送结果不确定时进入待核对，不自动无限重发。

用户明确取消任务时：

```bash
python3 /home/karl/.codex/skills/scheduled-info-check/scripts/tasks.py cancel --task-id TASK_ID --apply
```

TASK_ID 必须来自真实查询结果。创建失败、执行失败、通知失败分别记录；不重复创建任务来处理通知失败。
