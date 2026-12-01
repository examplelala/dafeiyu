# 麦当劳附近牛肉优惠

正式计划 `mcd-nearby-beef` 使用工作台已有的 Windows 调度器，每天 10:50（UTC+8）静默检查。当前计划使用公共手机位置服务提供的最新有效坐标，范围 1500 米、最多 4 家门店；位置超过 6 小时或尚未授权同步时静默跳过，不退回学校位置。固定坐标模式仍可用于独立测试。定位能力及其他功能的复用方法见 [公共位置服务](user-location.md)。

`mcd_client.py` 读取忽略目录 `input-secrets/mcd-token.txt`，直接访问麦当劳官方 MCP；`mcd_check.py` 检查营业门店、菜单和实际套餐组成，按 `roundList` 选择牛肉主食，使用 `calculate-price` 核价。金额由分换算为元，零价或不完整核价不当成优惠。没有调用模型，不自动领券、下单或付款。

双吉等牛肉主食的套餐组合到店自取核价低于 24 元才是候选；支持完整套餐及 1+1 两件组合，通知明确列出组成，不把没有薯条的两件组合称为三件套。套餐起价可能是鸡肉档，不能直接按起价推荐牛肉；“海陆双全”名称也不能作为牛肉依据。当前实现只处理每轮选一件、至少两轮的明确搭配，多人套餐等复杂选法不猜测。

新出现的组合、持续存在期间进一步降价的组合，才通过已有小鱼通知通道推送。多个门店的相同搭配合并展示；无优惠、重复优惠以及故障不发送飞书或桌面通知，执行记录保留。只有门店菜单及候选核价完整成功时才更新该店的可用优惠状态；关店、网络错误不会当成优惠下架。去重状态 `mcd_deal_state` 与任务结果、可靠结果事件在同一 SQLite 事务中保存，取消任务或事务回滚不会消耗通知。发送沿用工作台持久投递记录；状态待核对的发送不会无限重发。

安装（Windows，幂等，不重复创建）：

```powershell
E:\Python3.10\python.exe F:\dafeiyu\workbench\tools\install_mcd.py --apply --phone-location --check
```

`--check` 会在执行记录中保存一次手动检查，不通知，也不消耗下一次定时检查的通知机会。网页“任务 → 定时任务”中可以查看计划、手动检查或删除计划；检查和发送情况在执行记录查看。程序关机或断网时不能保证按点执行，开机后的已有调度器会将漏过的时刻合并检查一次。

大小姐的 WSL Claude 用户配置已登记 `mcd-readonly`，执行 `python3 /mnt/f/dafeiyu/workbench/mcd_mcp.py`。该 stdio MCP 仅暴露门店、菜单、详情、核价、已有券、活动日历及营养的明确只读工具；Token 不写入 Claude 配置或仓库。当前位置由独立 `user-location` MCP 提供，麦当劳查询复用该工具。新启动的 Claude 进程加载配置；已运行的进程需要重新连接 MCP 或新开会话。WSL 脚本只提供按需 MCP 查询，不启动第二份正式工作台。

验证：

```bash
python3 -m unittest discover -s workbench/tests -p test_mcd.py -v
```

参考：[麦当劳官方接入说明](https://github.com/M-China/mcd-mcp-server)、[麦当劳开放平台](https://open.mcd.cn/mcp)。
