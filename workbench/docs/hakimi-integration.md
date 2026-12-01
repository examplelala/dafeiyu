# 哈基米：Antigravity 双入口

哈基米与大小姐共用窗口实现。正式工作台仍在 Windows 8765，cc-connect 与原生 `agy` 在 WSL；网页只连接工作台，凭据留在后端。没有模型反代，也不经过 Claude Code。

工作台的私有 `input-secrets/local-windows/bridge.json` 保留原 `project`，新增 `assistants.hakimi = {enabled:true, project:"hakimi-web"}`。一个 Bridge WebSocket 复用原 `web` 适配器，逐条消息及 REST 请求按窗口归属选择项目；不要为两个助手各注册一个同名 `web` 适配器。窗口表增量添加 `agent_id`，旧记录默认为 `daxiaojie`。两个助手的列表、草稿、阅读位置、未读状态和审批各自保存。原大小姐 API 保留，哈基米窗口接口为 `/api/agents/hakimi/windows`。现有通知链接经窗口归属接口打开正确的助手。

哈基米使用独立 `hakimi-web` 项目；飞书机器人绑定独立 `hakimi` 项目。网页主通道读取该机器人的飞书会话，独立窗口单独保存上下文。飞书创建后需要向机器人发送消息；仅存在一个飞书会话时自动识别同步主通道。多个飞书会话时必须在忽略的 `input-secrets/hakimi/feishu.json` 明确设置 `chat_id`，不自动选择。未绑定时页面提示等待绑定，独立窗口可使用。

兼容补丁保存在 `tools/cc_antigravity_hakimi.patch`：透传 `--model`；从原生 `agy models` 发现模型；保存流式 conversation ID 以确保第二轮续聊；识别结构化失败；读取当前 CLI 的会话摘要数据库，并由 CLI 自己执行明确指定的会话删除。保留旧 JSONL 格式兼容。工作台窗口归档不会删除原生会话。

哈基米窗口先以首条消息命名；不调用大小姐的 Claude 标题读取或网关补生成流程。Antigravity 的模型、MCP、技能与账号由原生 CLI 管理；不会复制 Claude 登录凭据或假定其配置自动继承。共用项目目录意味着会话上下文分开，文件仍共享。

部署前必须核对 cc-connect 与 Windows 执行中任务，备份现有源码、程序、配置和数据库。测试服务只使用独立临时数据库。验证网页登录、两类聊天历史与 Manager 入口。保持现有 cc-connect 自编译安装方式，不安装 npm 官方版本覆盖本地补丁。

验证包含：真实两轮记忆、窗口上下文隔离、审批拒绝/允许、停止；两个助手的列表和 REST/消息项目路由、旧库迁移及 HTTP 归属拒绝；桌面和手机浏览器草稿隔离、刷新恢复、正确助手发送及共享全屏。运行证据位于忽略的 `worker-state/hakimi/`。

正式 systemd 服务没有 SSH 终端的代理环境。哈基米项目使用 `tools/antigravity_cli.sh` 启动原生 CLI，在缺少 HTTPS 代理时按当前 WSL 默认网关连接已有 Windows 7897 出网代理；不固定 WSL 网关 IP，也不修改其他助手或飞书的代理设置。这是出网配置，不提供模型 API 反代。

初始模型为已实际验证的 `gemini-3.8-flash-medium`；该模型于 2026-11-30 下线，`hakimi` 与 `hakimi-web` 已改配 `gemini-4-hydrogen-medium`（Medium 思考档，与原配置一致）。飞书主通道可通过 `/model` 查看并切换原生可用模型，网页独立窗口沿用该项目配置。

哈基米主视图和独立窗口的头部显示 Antigravity 周额度：工作台后端用同一 WSL 用户和 `tools/antigravity_cli.sh` 调用 `agy -p "/quota" --output-format json`，不消耗模型额度、不创建会话；结果缓存 120 秒。接口为 `/api/agents/hakimi/quota` 与 `/api/agents/hakimi/windows/quota`。

## 本次上线验证（2026-11-30）

- cc-connect 全套 `go test -p 2 -tags no_web ./...` 通过；Go 构建及测试目录放在 Linux 文件系统，避免 tmpfs 空间不足和 Windows 挂载盘权限位差异。
- 隔离真实 CLI：两轮记忆、不同窗口上下文隔离、审批拒绝/允许、停止均通过。
- 两助手同时显示的模拟浏览器：1440、390、320 像素下草稿隔离、刷新恢复、正确助手发送、共享全屏通过，页面无脚本错误；原大小姐窗口既有桌面/手机回归通过。
- 正式域名：真实两轮对话、设置修改、刷新恢复、登录后按窗口归属恢复到哈基米、1440/390 像素布局通过。原大小姐状态/消息、Codex/Claude 聊天记录、Manager 入口均返回 200，页面无脚本错误。留下一个「接入验收 · 哈基米」窗口；首次运行环境失败的验收窗口已归档，记录保留。
- 飞书新机器人已通过扫码创建，独立 `hakimi` 项目启动；当前平台显示默认名称「李胜琦的智能助手」。首次发消息后自动识别唯一主会话；尚未进行真实飞书消息收发验收。
- 用户明确选择先接聊天与多窗口。MCP 与工作技能未迁移，原生 MCP 空配置保持原样。
