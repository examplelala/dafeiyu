# 美团外卖与大众点评查询

当前 MCP 版本为 0.4.0。正式实例只在 Windows 运行，监听 `127.0.0.1:18080/mcp`；不另起 WSL 服务。两平台共用进程，各自持有独立登录配置和串行队列，可并行查询。只读取正常网页及其自身收到的数据，不直接重放私有接口，不购买、领券或核销。美团查询可能切换账号当前收货地址。

## 模块职责

| 层 | 文件 | 职责 |
|---|---|---|
| MCP 传输 | `tools/meituan-mcp/server.js` | 注册工具、JSON-RPC、HTTP、健康检查和脱敏诊断日志 |
| 配置 | `tools/meituan-mcp/config.js` | 浏览器配置、环境变量；版本只读取 `package.json` |
| 浏览器运行时 | `tools/meituan-mcp/browser.js` | 按需创建自有浏览器、观察请求、执行查询；平台响应解析通过回调注入 |
| 平台适配 | `tools/meituan-mcp/platforms/{meituan,dianping}.js` | 各平台导航、页面解析、参数与工具定义；互不导入 |
| 公共机制 | `reliability.js`、`lifecycle.js`、`data.js` | 校验、排队与冷却、超时、资源回收、数据投影 |
| 工作台工具 | `workbench/app/food_tools.py` | 工具契约、位置选择、MCP 调用与结构化裁剪；由 `external_tools.py` 注册 |
| 查询编排 | `workbench/app/food_service.py` | 双平台并行、分店详情串行、失败保留、清理、发布与统一汇总 |
| 展示 | `workbench/app/food_views.py`、`workbench/static/food-results.html` | 白名单投影和固定模板，不承担查询逻辑 |
| CLI | `workbench/tools/food_query.py`、`food_explore.py` | JSON 输入输出、WSL → Windows 委托；不再承载批量业务流程 |

## 调用入口

模型工具为 `nearby_food` 和 `dianping_deals`。没有原生工具时使用共用 CLI，WSL 自动委托 Windows Python：

```bash
python3 /mnt/f/dafeiyu/workbench/tools/food_query.py <<'JSON'
{"tool":"dianping_deals","arguments":{"operation":"nearby","city_id":251,"keyword":"自助餐","limit":6}}
JSON
```

美团 `nearby/search/menu/reviews` 共用位置规则：显式坐标优先，否则有效手机定位、电脑定位，均不可用时返回 `needs_location` 及更新链接。指定 `location_source=phone/computer` 时不悄悄换设备。菜单和评论沿用搜索的分店 `poi_id` 和 `location.requested`；完整分店名必须唯一匹配，不能只凭关键词自动选第一家。

点评 `nearby` 为城市关键词搜索，必须明确 `city_id`；不传关键词默认“美食”。已核实映射在 `tools/meituan-mcp/cities.json`（达州 251、成都 8），未知城市不猜。`shop` 沿用搜索返回的 HTTPS `shop_url`。

批量查询并自动生成持久展示：

```bash
python3 /mnt/f/dafeiyu/workbench/tools/food_explore.py <<'JSON'
{"city_name":"达州","food_keyword":"拌饭","deal_keyword":"自助餐","limit":6,"menu_limit":1,"deal_limit":1}
JSON
```

只传所需平台的关键词即可。详情默认各 1 家、最多各 2 家，设为 0 只搜索。团购优先读取有团购标记的候选，未标记不代表没有。两平台在 Windows 内并行；同平台详情沿用搜索的 ID、坐标。搜索失败不继续读详情；详情失败停止该平台后续详情，保留已取得列表和失败门店信息。关闭异常也保留数据。`ok` 表示请求是否均取得有效结果；`status=partial` 也可能是菜单等结果本身不完整。回执分开报告尝试数、读取成功数、有实际券或套餐的门店数，不把请求成功当作数据完整。

## 运行与资源回收

使用 Windows `tools/meituan-mcp/manage.ps1 -Action start|stop|restart|status` 或对应 bat。脚本核对监听端口、PID 文件及进程身份，有查询执行时拒绝重启。工作台无需为 MCP 重启；工作台 Python 模块的更新在正式服务下次安全重启后生效。

点评默认无窗口查询。需要人工登录或验证时，在 Windows 启动服务的环境设置 `DIANPING_HEADLESS=false`，空闲时重启；人工完成后清除此变量再重启恢复后台模式，不自动切换模式反复试。美团仍显示窗口。独立查询空闲 15 秒后关闭自有上下文，批量结束主动请求 `POST /browsers/close`；活动或排队请求会延后关闭。不按进程名或启动时间关闭用户 Chrome，不清理登录目录。

`GET /health` 不启动浏览器，返回版本、队列、浏览器状态和最近操作结果。其他配置变量：`MEITUAN_CHROME`、`MEITUAN_MT_PROFILE`、`MEITUAN_DP_PROFILE`、`MEITUAN_PLAYWRIGHT_MODULE`、`MEITUAN_MCP_PORT`、`MEITUAN_MCP_PIDFILE`、`MEITUAN_BROWSER_IDLE_MS`；WSL 的 Windows Python 路径由 `FISH_WINDOWS_PYTHON` 覆盖。

## 数据与失败边界

- 美团核验实际收货地址，偏差超过 1200 米或无法确认时返回 `location_mismatch`。附近首页列表曾返回 403，但关键词搜索可独立工作，不能把两者混为一谈。
- 商品展示价、人均、团购价、账号优惠与结算价分开。用户反馈朝家瓦舍实付 15 元，而网页商品显示 25.8 元；当前不能据网页菜单还原账号券后的实付价。
- 已通过正常钱包页面人工读到账号红包和商家券。菜单券字段为空不能推断账号没券；钱包读取、商品适用条件匹配及最终结算价尚未封装为常规 MCP 能力。
- 菜单与美团评价仅代表已加载内容，保留 `completeness/truncated`、已取得数和实际交付数。美团评论默认最多 20 条，不输出评价者账号；不把部分评论当成全部口碑。点评评论正文尚未接通。
- 点评能后台按城市、品类或店名搜索，团购详情有时能读到券及套餐，有时要求人工验证。未读取到团购区域返回 `partial`，不能说没有团购。
- 半径筛选仍需另行核实公开门店位置、在本地计算直线距离；尚未集成为通用自动半径工具，也不保证周边搜全。不同分店、旧名称匹配不清时不混用位置或价格。2026-12-01 自助餐实查：点评返回 15 家候选，7 家匹配位置，其中 5 家在定位的直线 5 公里内；这不是完整周边名录。
- 只有 `status=empty` 才表示已确认无结果。登录、人工验证、平台限制、网络和解析失败按 `error_code` 区分，不伪装成空列表，不推断账号封禁。
- 同平台最多 3 个请求，进行中的同查询合并；排队计入最长 60 秒预算。限制与登录/验证错误对相应操作冷却 60 秒，不重载、不换代理/IP/账号绕过。超时关闭自己的页面，等清理完成才执行下一请求。
- 日志仅记录路径、状态与耗时，不含 Cookie、令牌或原始响应。运行数据和临时探针留在被忽略的 `.local/`，不作为正式入口。展示仅为快照，采用字段白名单，不输出精确用户坐标；页面筛选只作用于本次取得的数据。

## 验证

离线回归使用隔离模拟网页及临时数据，不访问真实平台或登录配置：

```powershell
node --test F:\dafeiyu\tools\meituan-mcp\test\*.test.js F:\dafeiyu\tools\meituan-mcp\test\browser.cjs
E:\Python3.10\python.exe -m unittest discover -s F:\dafeiyu\workbench\tests -p test_food*.py -v
```

`workbench/tools/check_food.py` 默认只读健康检查；真实查询须显式 `--live`，需要可靠城市 ID 与有效位置。任一所测操作失败返回非零，不把部分成功报为全通过。真实平台状态随时间变化，离线回归不能替代当前登录与平台可用性检查。

0.4.0 收尾验证（2026-12-01）：27 项 MCP/隔离浏览器测试及 29 项食品工具、编排、展示和跨目录 CLI 测试通过，另通过外部工具注册、Skill 与 MCP 客户端相关回归。Windows Python 3.10 已复核（仅 WSL 专用用例跳过）。正式服务加载后，双平台各搜索 2 家约 10.8 秒完成，未请求详情，生成通用展示并确认两套自有浏览器关闭。工作台重启前后本地域名 Host 登录、首页、聊天记录与 Manager 入口检查正常；未据此声称完成外网链路验证。
