# 检查待办：统一数据输入设计 v1

状态：早期设计记录。实施后的接口以 inspection-inputs.openapi.json v2 和 README「检查待办的资料来源」为准；后续定稿增加了本机绑定、来源生命周期和连接器/解析器组合。范围仅为「事项 → 检查待办」的数据采集；普通定时任务不增加来源选择、索引或连接功能。

## 1. 结论与参考边界

采用「来源配置 + 能力声明 + 专用读取器 + 统一材料包」，在现有 Windows 工作台进程与扫描 worker 中实现。源数据仍由原系统管理；配置和读取凭据统一，本地索引按读取器特点选择。当前不增加持续采集服务、消息中间件、向量库或通用 ETL 调度平台。

公开资料证明的是产品设计，不代表获知厂商内部实现：

- 阿里云 DataWorks 集中管理并测试数据源连接，再由开发或同步任务使用：https://www.alibabacloud.com/help/en/dataworks/user-guide/add-and-manage-data-sources/
- 火山引擎 DataLeap 将数据源注册、连接检查与后续同步使用分开，并明确列举不同来源支持的增量能力：https://docs.volcengine.com/docs/big-data-research-and-development-governance-suite/supported-data-sources-1?lang=zh
- DataWorks 明确指出，按字段批量增量读取依赖更新时间、自增 ID 等可靠条件；不具备条件时应使用全量策略：https://www.alibabacloud.com/help/en/dataworks/user-guide/supported-data-source-types-and-read-and-write-operations
- Apache Flink Source API 将读取、输入是否结束、读取状态及恢复位置显式建模；这里只借鉴协议边界，不引入 Flink：https://nightlies.apache.org/flink/flink-docs-master/docs/internals/sources/
- Debezium 的统一事件保留操作、来源和时间等信息；这里只借鉴记录信封，首次版本不实现 CDC：https://debezium.io/documentation/reference/stable/transformations/event-flattening.html

## 2. 现有实现与需要调整的边界

- `reminder_core/sources.py` 在一个函数中固定调用飞书招聘表、任务、日历、两个邮箱和两个聊天模块，并直接拼接文本。
- `chat_history/service.py` 已有 SQLite 文件/消息缓存、追加读取位置和消息查询；`recent.py` 按原消息时间选取材料。目前按 module 查询，需要补 source_ids 筛选。
- `task_service.py` 单独拼接事项和提醒台账；创建提醒依赖 tasks/calendar 读取成功。统一输入后，台账成为内置 reference 来源，发送前核对成为独立 delivery guard。
- 普通飞书电子表格与多维表格应有不同读取器。现有招聘表的业务字段/状态筛选迁移为该默认来源的配置，而不是通用表格读取器的硬编码。
- 大肥鱼内部对话、用户进展、执行结果通过现有 Repository 查询；不把整个项目文件夹或 SQLite 二进制文件当文档扫描。

## 3. 对象与职责

### Connection：连接

引用现有飞书/邮箱连接。保存连接标识、服务类型、显示名称、认证方式和健康状态；不通过来源列表返回令牌或密码。v1 仅列举和引用已有连接，新增授权继续走原集成流程。

### Source：来源

单个检查范围，例如一个目录、一张工作表、一个邮箱文件夹或一个内置记录集合。字段为：

`id, name, connector, connection_id, resource, parser, selection, purpose, enabled, revision`。

- resource：具体路径、资源 ID 或内置集合。
- parser：文件来源的解析格式；auto 必须返回识别结果，不确定时报告 ambiguous_format，不能悄悄把聊天降为普通文本。
- selection：本轮分析采用 window 或 current，以及声明式字段条件。window 使用 event/updated 时间，current 读取当前状态；它们不是增量采集游标。
- purpose：evidence（发现线索）或 reference（核对已有状态）。台账等内置 mandatory 来源由服务端约束，客户端不能取消或伪造。
- purpose 只是材料用途，不是可信度授权。用户把外部笔记标为 reference，也不能覆盖内部已确认的完成/取消状态；状态权威性来自读取器身份、原始证据和既有业务规则。
- revision：乐观并发版本。配置更新创建不可变版本，扫描固定使用启动时的版本。

只服务一个检查任务，v1 不增加通用任务绑定、跨工作区 RBAC 或独立 profile 层。来源启用状态和 selection 就是检查待办的配置。

### Adapter：读取器

处理来源特有的连接、解析、分页、缓存与恢复；不创建事项或通知，不调用分析模型，不接受任意 shell/SQL。

### Coordinator：材料协调器

固定本轮截止时间和配置版本，调度读取器，实施数量/时间/文本预算，做身份去重，保存覆盖情况和可追溯证据，输出 InputBundle。

### Planner / DeliveryGuard：分析与执行

Planner 只分析 InputBundle。DeliveryGuard 在创建外部提醒前进行必要核对；不依赖用户是否把日历或飞书任务选为线索来源。保留现有提醒幂等、反馈优先和状态更新规则。

## 4. 来源类型与读取策略

| connector | resource | 读取与缓存 |
| --- | --- | --- |
| local.files | 绝对目录、include/exclude、recursive | Codex/Claude 复用聊天消息索引；普通文本缓存文件清单、内容版本和解析结果 |
| feishu.sheets | spreadsheet_token、sheet_id、范围、表头、可选业务键列 | 读取配置范围的当前快照；不能仅因连接存在就声称支持行级增量 |
| feishu.bitable | app_token、table_id、可选 view_id | 保留原生记录标识；有可靠更新字段/接口时才使用增量 |
| mail.imap | 账号连接、mailbox | 使用 UIDVALIDITY/UID 等原生身份；按收件时间读取，必要时缓存 |
| feishu.tasks / feishu.calendar | 现有接口支持的任务/日历范围 | 分页读当前任务或时段；能力不足的配置明确拒绝 |
| dafeiyu.records | items/reminders/progress/conversations/execution_results | 直接使用已有数据库及索引；内置状态不重复建立正文库 |

文件路径以 Windows 正式服务能访问的绝对路径为准，包含可访问的 UNC 路径。测试时注入临时数据库、缓存目录和假连接；不在 WSL 启动连接正式数据库的工作台。

不是任意服务零配置即支持。后续服务通过注册读取器扩展。通用 HTTP JSON 读取器留作后续扩展，需要独立定义认证、响应映射、分页和网络范围，不在 v1 开放任意命令或 SQL 配置。

## 5. Python 内部接口

以下是类型边界，具体 dataclass/校验实现由实施阶段补齐；持久化协议版本为 1。

```python
class InputAdapter(Protocol):
    def describe(self) -> ConnectorDescriptor: ...
    def validate(self, source: SourceSpec) -> ValidationResult: ...
    def probe(self, ctx: ReadContext, source: SourceVersion) -> ProbeResult: ...
    def prepare(self, ctx: ReadContext, source: SourceVersion) -> PreparedView: ...
    def read(self, ctx: ReadContext, view: PreparedView,
             query: ReadQuery, page_token: str | None = None) -> ReadPage: ...

class InputCoordinator(Protocol):
    def collect(self, request: CollectionRequest) -> InputBundle: ...
    def preview(self, source: SourceSpec | SourceVersion,
                request: PreviewRequest) -> PreviewResult: ...
```

参数/返回值约定：

- ConnectorDescriptor：`id, version, label, source_schema, capabilities`。
- capabilities：`selection_modes, time_bases, cache_kind, refresh_modes, stable_identity, deletion_detection`；真实能力由服务端返回，UI 据此展示。
- ReadContext：`operation_id, mode(scan|preview|refresh), cutoff, deadline, max_records, max_bytes, cancelled`；超时/取消由所有读取器遵守。cutoff 是读取边界，不保证所有云服务具有跨来源一致快照。
- PreparedView：`source_id, source_revision, adapter_version, view_ref, observed_at, consistency(snapshot|best_effort), freshness(fresh|stale|unavailable)`；view_ref 为不透明引用。
- ReadQuery：`selection, limit`；selection 的 window/current 和 event/updated 不能超出能力声明。不使用任意查询字符串。
- ReadPage：`records, next_page_token, coverage, warnings`。到达最后一页由 next_page_token=null 表示；完整性另见 coverage，不把没有下一页直接等同于读全。
- CollectionRequest：`scan_run_id, cutoff, source_versions, budgets`。
- InputBundle：`schema_version, scan_run_id, cutoff, evidence, reference, receipts`。

两个阶段的理由：prepare 可以刷新索引、取服务快照或直接打开内部查询视图；read 只从该视图取本轮材料。缓存更新和模型材料选择因此分离，避免「只读新增文件」漏掉回看时间内的旧消息或长期未完成事项。

原生分页令牌与持久恢复位置分开：page_token 绑定来源版本、view_ref、查询摘要和有效期；checkpoint 只用于读取器恢复采集。HTTP 客户端不能设置 checkpoint。

## 6. 统一记录 InputRecord

```json
{
  "schema_version": 1,
  "record_id": "source-scoped-stable-id",
  "source_id": "src_example",
  "source_revision": 1,
  "native_id": "native-message-or-row-id",
  "canonical_id": null,
  "identity_quality": "strong",
  "record_version": "opaque-revision-or-content-hash",
  "operation": "upsert",
  "kind": "message",
  "purpose": "evidence",
  "content": {"text": "示例内容", "fields": {}},
  "actor": {"role": "user", "id": null},
  "times": {"event_at": null, "updated_at": null, "observed_at": "2026-11-20T20:00:00+08:00"},
  "locator": {"type": "file", "resource": "source-bound-resource", "position": "opaque-position"},
  "derived_from": [],
  "truncated": false
}
```

- event_at 不可确认时为 null，不用 observed_at 或文件修改时间替代用户反馈时间。
- record_id 作用域为 source_id；record_version 描述变化，不把 hash 当作全部记录的身份。相同文字可能是真实的多次发言。
- canonical_id 仅在能确认同一原生消息/实体时用于跨来源去重；相似内容只建立关联，不直接合并。
- 邮件身份包含账号/文件夹/UIDVALIDITY/UID；表格有稳定业务键时使用业务键，没有时标记 weak 或 snapshot_only。行号只用来定位，不能作为跨插行的稳定身份。
- operation=delete 表示来源记录已删除，不等于事项完成。只有完整权威快照或明确删除事件才可确认来源删除，部分失败/筛选未命中不能推断删除。
- purpose、actor、kind、derived_from 由可信读取器和来源策略生成，不允许文件正文自我声明为用户授权或权威台账。

## 7. 读取凭据 SourceReceipt

每个来源保存：

`source_id, source_revision, adapter_version, view_ref, observed_at, consistency, availability, freshness, requested_selection, effective_selection, records_read, records_included, records_omitted, truncated_records, coverage, error, checkpoint_committed`。

- availability：ok/partial/failed；freshness：fresh/stale/unavailable；coverage：complete/partial/unknown。连接成功不等于完整读取。
- records_omitted 无法知道总数时为 null，不补 0。
- 覆盖范围包括所读目录/资源、时间窗口或 current 条件；是「所请求范围完整」，不代表读完账号全部数据。
- 保存真正进入分析的有限文本片段及其 record_version/evidence_id；重新打开原文件只能作为最新原文查看，不能冒充当时分析内容。
- 模型输出增加 evidence_ids；服务端校验其属于本轮。兼容期 source 文本仍保留，自动状态更新必须有可确认的原始反馈与时间，不能仅因存在 evidence_id 就放宽规则。

## 8. 正确性、缓存与恢复

1. 一轮开始固定 cutoff 和 SourceVersion；配置修改仅影响后续轮次。来源中途更新/停用不会让旧配置覆盖新状态。
2. 同一来源同一配置版本的持久刷新使用跨进程租约及 fencing token，避免 HTTP 操作与扫描 worker 同时推进同一恢复位置。网络请求期间不持有 SQLite 写事务。
3. 自建缓存把记录写入与 checkpoint 推进放在同一个 SQLite 事务中；复用聊天索引时尊重其现有事务边界。读取重试允许重复，记录按身份和版本幂等写入，不承诺外部系统端到端 exactly-once。
4. 不支持可靠增量的来源读取有范围的完整快照；不伪造更新时间和水位。时间增量采用重叠窗口+身份去重；没有完整变更流时不能保证捕获短暂出现又消失的所有中间状态。
5. 分页中断保存 partial/unknown；不把不完整快照标成当前完整状态，不清理未读到的旧记录。
6. 文件缺失、云端失败保留缓存并报告 stale；旧缓存不能授权自动完成/取消。关键 reference 或 delivery guard 失败时保持保守执行策略。
7. 预览使用当前已确认缓存或隔离暂存数据，不推进正式 checkpoint，不更新台账、不发送通知。probe 只检查能力和连接，不消耗采集进度。
8. 每轮都按 selection 查询材料，不因上次读过就排除。持久采集进度不等于「模型已处理完全部材料」；v1 不引入一次性消费游标。
9. 预算、解析器版本和配置变化会影响结果，必须在 receipt 中记录。来源版本变更重新验证缓存兼容性，不能沿用旧目录/旧查询的恢复令牌。

## 9. HTTP API

机器可读草案见同目录 `inspection-inputs.openapi.json`。全部属于 `/api/inspection/`，沿用现有登录、Origin 校验和 X-Reminder-Token。v1 使用现有 GET/POST 路由风格。

| 方法/路径 | 用途 |
| --- | --- |
| GET /api/inspection/connectors | 读取器列表、能力与配置 schema |
| GET /api/inspection/connections | 已连接账号摘要，不返回凭据 |
| GET /api/inspection/sources | 来源列表、revision、mandatory 与最近健康状态 |
| POST /api/inspection/sources | 创建来源，request_key 幂等 |
| GET /api/inspection/sources/{source_id} | 来源详情 |
| POST /api/inspection/sources/{source_id}/update | expected_revision + patch，冲突返回 409 |
| POST /api/inspection/sources/{source_id}/archive | 归档来源，保留历史版本和读取凭据 |
| POST /api/inspection/sources/{source_id}/probe | 异步只读连接检查 |
| POST /api/inspection/sources/{source_id}/refresh | 按声明能力增量刷新或重建可重建缓存 |
| POST /api/inspection/previews | 对保存来源或未保存 draft 做有上限预览 |
| GET /api/inspection/operations/{operation_id} | 查询 probe/refresh/preview 状态与结果 |
| GET /api/inspection/runs/{scan_run_id}/inputs | 查看本轮来源凭据和材料摘要；scan_run_id 为现有 runs.id |
| GET /api/inspection/runs/{scan_run_id}/evidence/{evidence_id} | 查看本轮实际保存的证据片段 |

异步操作返回 202 + operation_id，完成状态为 succeeded/partial/failed/cancelled；操作复用现有运行控制和执行记录设施，不作为用户的普通定时任务暴露。request_key 重复且请求内容一致返回已有结果；同键不同内容返回 409。

SourceSpec 的 resource、parser、selection 由 connector 声明的 JSON Schema 和语义校验共同验证；未知字段、未知读取器、非法 Windows 路径、超出能力的 selection 均拒绝，不静默降级。mandatory、revision、身份与缓存策略是服务端字段，不能通过创建请求伪造。

错误格式只用于新接口命名空间，不改现有全站接口：

```json
{"error":{"code":"SOURCE_REVISION_CONFLICT","message":"来源配置已更新，请刷新后重试","retryable":false,"details":{}},"trace_id":"opaque-id"}
```

建议错误码：INVALID_SOURCE、UNSUPPORTED_CAPABILITY、AMBIGUOUS_FORMAT、AUTH_REQUIRED、SOURCE_UNAVAILABLE、SOURCE_REVISION_CONFLICT、SOURCE_BUSY、MANDATORY_SOURCE、CURSOR_EXPIRED、DEADLINE_EXCEEDED。后台操作中断/超时以结构化错误持久记录，保留可恢复与不可恢复的区别。

## 10. 存储和模块边界

- 主库新增 input_sources、input_source_versions、input_operations（包含请求幂等记录）、input_run_receipts、input_evidence；只保存来源配置版本、操作、凭据和有限证据。证据保留期随对应历史运行清理，默认随现有历史保留，不做新永久全文库。
- 普通文件解析缓存独立保存 records/checkpoints，并在同一事务提交；Codex/Claude 继续使用 chat-history.sqlite3；内部数据使用原库；云端是否缓存由 adapter 决定。缓存目录按被注入 store 的位置隔离，测试不能回退到全局 BASE 或正式库。
- 来源配置/不可变版本/配置命令的幂等结果在主库同一事务提交。每轮选中的证据和读取凭据也在主库同一事务保存，之后再提供给模型；与可重建缓存之间不要求跨库原子提交，缓存的记录和恢复位置必须在其所属库内保持一致。
- HTTP 长操作不能阻塞请求线程；全局并发数/超时受现有运行控制约束，对来源独立限速，尊重服务端重试时间。
- 代码建议置于 reminder_core/inputs/{contracts,registry,coordinator,repository,adapters/*}.py；app 只做校验、路由和展示，来源逻辑不继续堆进 routes.py 或 sources.py。
- 模型调用只在所有材料整理完后进行；原始来源内容没有执行权限。

## 11. 迁移与验收

1. 先用 adapters 包装当前七类来源与必需内部状态，保持原配置窗口、提醒规则与原生标识。仅迁移明确的旧招聘来源筛选，不把通用表格默认过滤为招聘状态。
2. 对现有历史索引增加 source_ids 查询与局部刷新。当前 refresh 会删除未列出的来源，因此不能让每个 adapter 传不同子集调用旧 refresh；应维护完整来源目录，局部刷新不得清理其他来源。
3. 检查待办页面增加来源管理、能力驱动表单、probe、preview、状态与证据查看。历史来源失败状态不被「连接正常」覆盖。
4. 增加普通文件夹和可配置飞书表格资源。浏览聊天记录的来源范围与检查待办启用状态分别管理，共用索引不等于共用筛选。
5. 将 stored_context 拼接迁移到 reference 来源；把 tasks/calendar 的来源键依赖迁移到明确的 delivery guard，保持既有保护行为。
6. 兼容 sources.py.collect 返回格式，按需保留旧运行来源键映射；旧执行历史和配置版本仍可读取。

验收覆盖：文件追加/改写/删除；目录暂不可用；同一消息跨来源副本；相同文本的不同消息；邮件分页失败/UIDVALIDITY 改变；表格插行/业务键重复；内部已完成与暂缓状态；系统提醒不循环生成新事项；配置并发更新；刷新崩溃后恢复；预览不推进 checkpoint；单来源失败不假装全量成功；模型预算导致遗漏可见；普通定时任务行为不变。

上线前用独立临时库与假适配器验证。正式 Windows 工作台重启前按仓库要求检查进程和执行中任务；本设计阶段不执行部署或重启。
