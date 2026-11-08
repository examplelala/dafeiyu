# 运行与部署

- 正式大肥鱼工作台只运行在 Windows，入口是 `F:\dafeiyu\workbench\serve.py`，端口 8765；桌面小鱼留在 Windows 的 8767。
- WSL 用于开发、测试及已有模型网关等独立工具。不要在 WSL 启动连接正式 `workbench/reminder.sqlite3` 的第二份工作台。需要测试服务时，使用独立临时数据库。
- 固定域名隧道由 Windows 工作台启动和关闭，配置与凭据位于忽略的 `workbench/public-access/`。公网修改应验证域名登录、聊天记录及 WorkBuddy Manager 入口，不输出凭据。
- 重启正式服务前核对进程身份和执行中任务；保留已有未提交修改。Windows 小鱼启动器和工作台快捷方式均复用同一个工作台。
