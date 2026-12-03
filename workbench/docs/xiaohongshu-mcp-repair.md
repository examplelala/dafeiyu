# 小红书 MCP 加载超时修复

2026-12-02，服务为 WSL 用户服务 `xiaohongshu-mcp.service`，地址
`http://127.0.0.1:18060/mcp`；不需要重启 Windows 工作台。

## 已确认的故障

- `/tmp` 是约 3.8 GiB 的内存文件系统，排查时已使用 98%，只余约 80 MiB。
  隔离 Chrome 复现 `ERR_INSUFFICIENT_RESOURCES` 后异常退出，内核记录 SIGTRAP。
- 原 `proxy.conf` 指向 `http://172.25.160.1:17897`，该端口连接超时。
  同时直连小红书首页可成功返回 HTTP 200。
- 保持原浏览器和登录 cookie，改用 Linux 磁盘上的专用临时目录并直连后，
  页面加载、登录检查和搜索均恢复。不是通过延长超时修复。

## 持久配置

配置源文件：`tools/xiaohongshu-mcp/runtime.conf`。安装为
`~/.config/systemd/user/xiaohongshu-mcp.service.d/runtime.conf` 后，执行：

```bash
systemctl --user daemon-reload
systemctl --user restart xiaohongshu-mcp
systemctl --user status xiaohongshu-mcp --no-pager
```

`CacheDirectory` 确保目录在服务启动前存在；`TMPDIR` 将 Chrome 临时文件放到
`~/.cache/xiaohongshu-mcp/tmp`，使用 Linux 磁盘而非 `/tmp` 内存盘。
`UnsetEnvironment` 在合并服务环境后移除旧代理变量，覆盖此前 `proxy.conf`。
原 cookie 和浏览器不变；不清理其他程序的临时文件。

## 验收与后续故障处理

`/health` 只证明 HTTP 服务存活。必须再实际调用 `check_login_status` 和
`search_feeds`，确认已登录且有搜索结果；不能把超时解释为没有笔记。

隔离实例首次验证：登录检查 8.57 秒；搜索“重庆工行 体检”7.78 秒。
正式实例通过已连接的 MCP 工具验收：登录检查 8.54 秒，已登录；同关键词搜索
6.53 秒，返回 20 条笔记，其中包含“重庆工商银行体检！本部科技岗是真科技吗？”。
实际服务进程环境仅保留新 `TMPDIR`，无上述代理变量；隔离测试实例已停止。

再次异常时先看日志、`df -h /tmp` 和服务的 `TMPDIR`，不要直接增加超时时间。
普通资料查询连续两次工具失败后，应切换公开来源并说明限制；服务维修另行处理，
不在查询任务中反复重启、开多个临时实例或轮换超时。

回滚本次配置：移走已安装的 `runtime.conf`，然后重新加载并重启此 MCP 服务。
旧配置仍保留，但会重新使用当前不可达的代理与已接近满载的 `/tmp`。
