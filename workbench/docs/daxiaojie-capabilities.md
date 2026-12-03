# 大小姐能力目录（第一版）

大小姐聊天页右侧操作区提供「大小姐的能力」按钮，与窗口操作、全屏按钮放在一起。手机同步主通道和独立窗口使用同一个只读弹窗；小鱼、白龙和文本箱不显示入口。首页用带图标的小块展示全部服务，桌面三列、手机两列；点击后进入该服务的能力列表，通过「全部能力」返回，键盘焦点回到原服务。每次重新打开弹窗回到总览，接入说明默认收起。支持 Esc 关闭、点击遮罩关闭、失败重试，沿用现有工作台登录。

`workbench/agent-capabilities.json` 是这份展示目录的数据源，前端通过只读 `GET /api/agents/daxiaojie/capabilities` 加载。此接口与已有的任务执行注册表 `/api/capabilities` 分开。展示分组只引用独立能力条目，不决定执行入口或 Skill 的文件位置。每个条目有稳定 `id`、名称、说明和来源；同一来源可支持不同分组里的多项能力。

目录是人工核对的接入说明，并非实时健康检查。`reviewed_on` 是目录核对日期，不代表登录、权限或某次执行的验证时间。标注“已登记”的 MCP 可能尚未被旧会话加载；CLI 可按需调用，也不代表模型已取得对应操作规则。尚未注入大小姐的提醒和求职自动同步规则明确标注，不能将 Codex 或小鱼侧具备的能力当成大小姐已加载。

本版只展示，不调用外部服务、申请权限、执行写操作、迁移软链接、注册 MCP 或修改模型提示。新增能力时维护这份目录及核对日期即可；具体规则仍由原 Skill 和执行入口维护。第三方插件未核实时不预置占位分类。

验证：

```bash
python3 -m unittest discover -s workbench/tests -p test_agent_capabilities.py -v
LOCAL_WINDOWS_CAPABILITIES_ONLY=1 node workbench/tests/local_windows_ui.cjs
```

UI 检查使用请求拦截与测试数据，不向真实助手或飞书发送消息；浏览器模块和 Chrome 路径可通过现有 `PLAYWRIGHT_MODULE`、`CHROME_PATH` 环境变量指定。

飞书、网易邮箱、小红书、高德、麦当劳使用对应官方网站提供的图标。原始文件及来源、校验值在 `static/vendor/capability-icons/`；修改素材后运行 `python3 workbench/tools/build_capability_icons.py` 更新页面内的图标资源。图标随现有 JS 一起交付，以本地 Blob 图片展示，符合既有 CSP，无运行时官网/CDN 请求；图片加载异常时退回线条图标。通用能力和包含多个服务的分组保留通用图标。
