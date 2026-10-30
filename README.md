# 大肥鱼

一个仓库，两个运行时；8765 工作台与桌面小鱼（DSH-PET）在同一个进程层面协作。

```
F:\dafeiyu\
├─ workbench\          大肥鱼工作台，http://127.0.0.1:8765
├─ companion\          小鱼本体：桌面宠物(8767) + 适配层 + 启动器
├─ tools\              Windows 切换/重指脚本
└─ docs\               架构与迁移说明
```

## 各自负责什么

| 目录 | 内容 | 对外入口 |
|---|---|---|
| `workbench/` | `serve.py`、`static/`（工作台 + “和小鱼聊聊”页）、`reminder_core/`、事项/AI 持续执行/定时任务、`reminder.sqlite3` | `127.0.0.1:8765` |
| `companion/` | `launcher.py`、DSH-PET 0.3.8 原版运行时（`runtime/`、`electron/`）、`service.py` / `events.py` / `model_proxy.py` / `feishu_chat.py`、聊天记忆 | 桌面宠物 `127.0.0.1:8767` |
| `tools/` | `Repoint-Windows.ps1`（计划任务/快捷方式改指向）、`启动小鱼.bat` | — |

两者如何合体：`workbench/reminder_core/fish_link.py` 把隔壁的 `..\companion` 作为私有包
`_workbench_fish` 载入 8765 进程，因此 `/api/fish/*`、`/fish-model/*` 都只由一个监听端口提供；
桌宠本身仍是独立进程（8767）。`companion/common.py` 反向通过 `ROOT.parent/'workbench'`
找到工作台，两边都不再写死绝对路径；把 `workbench/` 与 `companion/` 连同父目录整体改名/搬家后
仍能互相找到（例外：`workbench/skill/` 下两个独立 skill 脚本的默认路径，见迁移说明）。

模型网关是独立的 WorkBuddy Manager（WSL 内 `127.0.0.1:17864`），小鱼通过
`companion/model_proxy.py` 调用它，仓库里不包含它的代码和数据。

## 启动

双击桌面“小鱼”快捷方式（指向 `companion/launcher.py`），启动器会依次拉起
WorkBuddy 网关、8765 工作台、8767 桌宠，并复用已经健康的服务。

只想开工作台：

```powershell
cd F:\dafeiyu\workbench
python serve.py
```

## 测试

```powershell
cd F:\dafeiyu\workbench
python -m unittest discover -s tests -v
```

测试使用临时数据库和模拟进程，不调用模型、不发飞书消息。

## 数据与密钥（已在 .gitignore 中排除）

- 工作台数据：`workbench/reminder.sqlite3`、`workbench/auto-state/`、`workbench/backups/`
- 小鱼数据：`companion/data/`（`pet-home/dsh-pet/memory.json` 聊天记忆、`events.sqlite3`、`bridge.key`）
- 密钥：`workbench/manager.key`、`workbench/remote-access.key`、`companion/data/bridge.key`

备份只做文件级恢复，不要用旧备份覆盖新的业务数据库。

## 已知的历史遗留

- `workbench/static/fish.html` 与 `companion/static/chat.html` 是聊天页的旧副本；
  当前 `/fish` 实际返回 `workbench/static/index.html`（聊天已并入工作台的 tab）。
- `workbench/launch-console.ps1` 是早期只开工作台的入口，日常请用桌面“小鱼”快捷方式。
- 复制/移动整个仓库后，桌宠第一次启动可能报 `Cannot securely load standalone AI settings`；
  Windows ACL 继承导致的，`companion/launcher.py` 启动前会按当前用户 SID 自动收紧该文件权限。
