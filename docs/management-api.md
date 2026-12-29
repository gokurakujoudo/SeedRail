# SeedRail 0.0.15 · Management 本机 API

新增只读接口 `GET /v1/executions/{eid}/dispatch`。详见[调用参数、首派证据与分页](dispatch-review.md#只读接口)。生产运行授权仍按任务登记的目录核对，配置查看权限不授予执行复盘权限。

配置评审可用 `POST /v1/config/explain_release` [核对两版放行条件](release-rules.md#只读接口)。这个只读接口按当前用户能看到的评审结果解释退出码和依赖，不修改正式检查或审批票。

操作员可以查询等待原因、预览并提交独立的临时任务、查看执行历史、读取获授权的日志，并对逻辑任务实例执行人工操作。Management 停机时，Scheduler 和 Worker 仍可继续工作。需要账号登录和操作页面时，请按[Web 监控台](web-monitor.md)构建带静态资源的 Management 安装包。下文的源码安装只提供 API。单文件版本、模拟和支线编辑见[配置编辑器](config-editor.md)。[配置 PR](config-reviews.md) 支持行评论、正式检查、共享情景、审批与合并。主线生效版本在配置页管理，任务详情和跨日查询见[运行监控](runtime-grid.md)。

## 启用并发放个人令牌

1. 按[本机服务说明](local-rpc.md)安装同版组件。升级时为 0.0.15 另建目录，Scheduler 运行库格式为 6，不迁移旧库。正常重启复用同一组数据库和 Worker 目录。
2. 启动 Scheduler 前，在 `scheduler.json` 顶层增加 `management_token`，使用独立的随机值，至少 16 个字符。不能复用发布端或任何 Worker 的凭据。省略该项时管理接口关闭。
3. 在仓库外创建 `C:/SeedRail/management.json`，将下方占位符替换为同一个管理服务凭据。数据库的父目录应已存在。所有服务只监听 `127.0.0.1`。

```json
{
  "port": 8402,
  "database": "C:/SeedRail/management.sqlite",
  "scheduler": {"port": 8400, "token": "<replace-management-secret>"}
}
```

本机管理者在仓库根目录执行下列命令。用 `access` 发放令牌会替换该用户的整组权限和令牌。明文只在发放时显示一次，旧令牌立即失效。相同的 `principal` 保留原任务归属，不要把旧用户名分配给另一个人。撤销时将权限列表换成 `revoke`，这只撤销令牌，保留 Web 权限。

```powershell
.\venv\Scripts\python.exe -m pip install ./packages/contracts ./services/management
$cfg = 'C:/SeedRail/management.json'
.\venv\Scripts\seedrail-management.exe access -o config $cfg -o principal alice -o rights 'task_execute,one_off_task_execute'
.\venv\Scripts\seedrail-management.exe serve -o config $cfg
```

| 权限 | 允许的操作 |
| --- | --- |
| `task_group_config_view` | 阅读本目录和子目录中的配置、版本、PR 与模拟结果，按需试算 |
| `task_group_config_edit` | 含配置查看。新建或导入组、创建支线、改删自己的支线、提交和更新自己的 PR，达标后可合并自己的 PR |
| `task_group_config_approval` | 含配置查看。审批他人 PR、合并已达标的 PR、管理策略、选择任一 main 或停用 |
| `task_view` | 正式实例、状态、Grid 及所属 Worker。根目录授权还可查看全局 Worker |
| `task_execute` | 含正式任务查看。查询执行定义、业务 argv、日志和 Seed 记录，执行人工操作和手工 Seed |
| `one_off_task_execute` | 创建临时任务、查看和操作同一授权范围的临时任务、查看其日志 |
| `audit` | 全局只读，含账号授权、审计记录、配置、正式命令、临时任务和原始日志 |

前六项按文件夹 ID 授予，父目录授权覆盖自身和子目录，多条授权取并集。文件夹与模板在创建时确定归属，之后仅允许原地重命名文件夹。CLI 使用 `task_view@目录ID`，不带 `@目录ID` 即授权 Task Group Root。可在“账号授权”中按目录选择。Web 管理接口 `POST /v1/accounts` 用 `create` 开通新账号，用 `password` 重置已有账号密码。重名创建返回 `409 account_exists`。目录删除后，Web 只能保留或缩减原有直接授权，不能追加授权。只授予 `audit` 不允许写入或运行。内建账号 `admin` 只能管理其他账号及授权，不能修改自己的凭据或获得业务权限。由本机管理员通过 `account -o principal admin -o action password -o config $cfg` 初始化或恢复密码。

临时任务预览带 `folder_id`，根目录用空字符串。可选目录由 `GET /v1/one-off-folders` 返回。未提交的预览只限本人，登记后由同范围的执行人员共同操作，任何人都不能从历史取回完整临时命令。正式与临时任务的日志分别随对应执行权授权。环境变量值、平台凭据和内部启动命令不会进入任务详情。

脚本使用个人令牌，浏览器使用服务器会话，两者共用同一身份和权限。服务凭据、运行库、预览原文、命令环境和原始日志应由操作系统限制访问。业务命令可以把敏感内容直接写到日志中。

## 管理员核对授权

浏览器先用 `GET /v1/accounts` 读取账号、全部目录和直接授权。内建管理员和全局审计可查看。每个账号的 `has_password`、`has_token` 只说明是否已配置，`revision` 随该账号的操作和目录树的变化而更新。已停用账号仍可显示保存的直接授权。

1. 选中目录只改变核对位置。勾选直接权限后，由管理员点击核对，向 `POST /v1/accounts/preview` 发送 `user`、`revision`、`folder_id`。根目录为 `""`。`user` 包含目标 `principal`、根目录 `rights` 和按目录 ID 列出的完整 `folders`。即使清空也要传空对象。其他身份不能预演或保存。
2. `before`、`after` 按能力列出该目录的全部授予来源。`changes` 给出所有现存目录实际增加或失去的能力，`total` 计入根目录。只在 `complete=true` 且账号、目录和草稿均未改变时继续。例如撤掉 UK 直接查看后，父级已有执行权仍能读正式日志。再撤掉父级执行权，UK 和 US 都可能受影响。已移除目录仅可保留或减少原直接授权。同名新目录不沿用旧 ID。历史任务仍按登记路径重新核权。
3. 确认后，同一管理员标签页向 `POST /v1/accounts` 发送完全相同的提案，另带 `action="grant"` 和本次 `confirmation`。服务在写事务内重新读取账号和目录。缺少预演或不匹配时返回 `409 preview_required`，他人先保存等变化会返回 `409 account_changed`。重读后重新核对，禁止使用原确认覆盖新授权。0.0.15 以前直接发起的授权保存请求也需先预演。

| 操作 | 对凭据和已有任务的影响 |
| --- | --- |
| 新建或重置密码 | 需首次改密。重置注销原网页会话，保留已发个人令牌和直接授权 |
| 仅撤销令牌 | 原令牌不可再用，保留网页会话和直接授权。本机重新签发令牌会替换整组授权 |
| 停用后再启用 | 停用注销网页会话并撤销令牌，保留直接授权。再次启用不恢复旧会话和令牌 |
| 保存授权 | 凭据保留，后续读取与提交按新权限核对。已受理的业务不会因以上操作停止 |

改密、撤令牌、启停各自确认，不会带入未提交的授权草稿。网页断线时标明最近观测并禁写。重新核对身份或授权后要重新读取，未提交的草稿可能丢失。明确拒绝时移除受限内容，先处理权限，再重新核对。

## 现场创建一次持仓核对

在另一个 PowerShell 7 窗口执行。示例用本机 Python 打印核对编号，创建后保持暂停。每次有意新建或发起新动作时生成新请求 ID。网络中断时保留原来的请求体和 ID。

```powershell
$api = 'http://127.0.0.1:8402/v1'
$headers = @{Authorization = 'Bearer ' + (Read-Host 'Personal API token' -MaskInput)}
$post = @{Headers = $headers; Method = 'Post'; ContentType = 'application/json'}
$task = @{
  as_of_date = '2026-02-06'
  argv = @((Resolve-Path .\venv\Scripts\python.exe).Path, '-IB', '-c', "print('Holdings A')")
  initial_state = 'Paused'
  expected_exit_codes = @(0)
}
$preview = Invoke-RestMethod @post -Uri "$api/temporary-tasks/preview" -Body ($task | ConvertTo-Json)
$preview.definition
```

预览只保存快照，不创建执行或占用槽位。检查命令、时间、依赖、重试、标签和退出码。临时输入使用已求值的 JSON 字段，支持 `depends`、`tags`、`priority`、`not_before`、`deadline`、`timeout`、`retries`、`retry_delay`、`cwd` 和 `env`。需要表达式求值的正式模板走 [Seeder](seed-handoff.md)。环境值在预览中隐藏。省略、设为 null 或留空列表的 `expected_exit_codes` 都允许时限内正常退出时返回任意退出码。

检查通过后，用原预览 ID 确认。服务分配独立逻辑键，版本从 0 开始，创建首次执行。默认初态是 Initialized，默认不重试。临时任务与正式任务共用队列和容量，不生成次日任务，也不写入配置仓库。

```powershell
$confirm = @{preview_id = $preview.preview_id; request_id = [guid]::NewGuid().ToString()}
$row = Invoke-RestMethod @post -Uri "$api/temporary-tasks" -Body ($confirm | ConvertTo-Json)
$row
```

确认回执为 `accepted` 且仍为 Paused 后，发送恢复请求。调用者只提供逻辑键和看到的定义版本。Scheduler 在调度帧内检查权限边界、版本和状态。跨版本拒绝并提示刷新，同版自动重试已开始时作用于当前执行。

```powershell
$action = @{
  request_id = [guid]::NewGuid().ToString()
  key = $row.key
  expected_version = $row.version
  action = 'resume'
  reason = 'Verify Friday holdings'
}
$result = Invoke-RestMethod @post -Uri "$api/operations" -Body ($action | ConvertTo-Json)
Invoke-RestMethod -Headers $headers -Uri "$api/operations/$($action.request_id)"
```

## 读懂结果

以下路径均以 `/v1` 开头，请求头为 `Authorization: Bearer <个人令牌>`。实例和执行查询分别给出调度库来源、帧修订号和观测时间。只读查询不会推进调度或刷新心跳。

| GET 路径 | 查询方法与结果 |
| --- | --- |
| `/instances` | 按 `as_of_date` 或含首尾的 `start`、`end` 以及 `group`、`state` 筛选。`offset` 和 `limit` 默认按实例分页，每页默认 50 条，最多 200 条。`tree=true` 时先筛选，再按整组分页。`total` 为实例数，`group_total` 为组数，`items` 按组和任务 ID 升序排列，同一任务下按业务日期倒序排列 |
| `/instances/detail` | 传 `task_instance_id` 和 `as_of_date`。区分活动执行、最近执行、原始结果与修正、候选依赖、实际放行证据和当前可用动作 |
| `/grid` | `group` 与 `anchor` 二选一，可指定 `start`、`end` 和 `limit`。未指定两端时，`center` 和 `center_id` 一起指定中心实例，前后各取五个业务日。`range_start` 和 `range_end` 返回实际筛选范围。截止日明确时，`forecasts` 单列尚未登记的预计方格，`projected` 区分推算和直接来源，`blocked_by` 标出中断源，`forecasts_truncated` 提示推算不完整。动态查询的 `expand` 是按点击顺序排列的 JSON 数组，每项包含 `key` 和 `direction`（`upstream` 或 `downstream`）。每格的 `parents` 合并当前候选 `candidate_parents` 和实际派发使用的 `evidence_parents`，均按权限过滤。`inputs` 最多列出最近 50 条可查的证据明细，不影响连线。`expandable` 列出可展开的方向，`masked` 标识无权进入详情的相邻任务，`restricted` 提示有受限关系，`truncated` 表示未返回全部格子 |
| `/executions`、`/executions/{id}` | 前者传同一对逻辑键字段。后者以全局 `execution_id` 查询单次执行、派发历史、进程树结果和当前实例状态。`execution_number` 是该版本内从 1 开始的执行序号。曾经的成功不会掩盖新执行失败。仅可读旧版本时，旧执行仍保留原结果，当前 `instance_state` 返回空值 |
| `/workers` | 指定 `name` 查看当前派发和历史，每页 50 条，`offset` 只计可见历史。局部授权只展示相关节点、心跳和可见任务。全局视图分开看连接、最近心跳、标签、总容量、实际占用、预约、可新派数量和停接原因。失联时保留本进程最后一次心跳，可新派为 0 |
| `/executions/{id}/logs` | 指定 `stream=stdout` 或 `stderr`。从字节 `offset` 起读，`limit` 默认 65536，最大 262144。逐块解码 Base64 的 `data` 后按 `next_offset` 续读，拼接字节再解码文本。Worker 尚无记录时，在途执行返回 `409 awaiting_worker_record`，已结束的执行返回 `404 worker_record_missing`。Worker 已接单、程序尚未启动且尚无终报时，从 0 开始读未创建的日志也返回 409。已启动、已有终报或从非零位置续读时文件缺失，返回 `404 stream_unavailable`。遇到 404 停止轮询 |
| `/operations/{request_id}` | 仅查询本人的请求。保留原始回执，另给出目标执行的最新事实。`can_reconfirm` 表示原目录的当前授权是否允许重新确认未受理的请求 |
| `/audit` | 按 `principal`、`request_id`、`task_instance_id`、`as_of_date`、`execution_id`、`execution_number` 过滤。倒序最多 100 条，用上一页最小 `seq` 作为 `before` 继续查询 |

`GET /grid` 省略 `part` 或传 `part=all` 时返回完整结果。需要先显示已读数据时，用同一组筛选和分页参数并行查询三部分。

| 参数 | 返回内容 |
| --- | --- |
| `part=current` | 中心日的全部实例，加上其他日期仍有活动执行的实例。无中心日时使用本页起点中最新的业务日 |
| `part=history` | 其余已登记的实例，以及本页全部登记批次 `batches` 和完整性提示 `batches_incomplete` |
| `part=plan` | `forecasts` 和 `forecasts_truncated`。若预计依赖会补充已登记实例或改变其连线，`items` 会一并返回相关实例 |

只合并 `source`、`revision` 和 `access_stamp` 都相同的响应。先按任务实例 ID 和业务日合并当前和历史的 `items`，再用计划返回的 `items` 补充或更新同一逻辑键。预计格单独显示。`total` 是本次响应的已登记格数，分批读取时不能累加。任务组分页以 `registered_total` 和 `next_page` 为准。未指定截止日且未指定中心实例时，或使用 `before` 翻页时，可省略计划请求。

脚本续读 `GET /v1/executions/{id}/logs` 时，传入第一段响应的 `source` 和 `next_offset` 对应的 `offset`。省略 `source` 时仍查询当前运行库。Management 先核对当前读取权，再核对原运行库，并将授权时的 Scheduler 运行库标识传入日志请求。具体步骤见[值班交接](desk-recovery.md)。中途换库时返回 `409 runtime_changed`，不会通过相同的执行编号访问新库。日志暂时没有新字节时 `ended=false`。若 `ended=true` 且 `complete=false`，现有字节已经读完，但日志不完整。未派发、Worker 尚无记录、文件缺失、偏移越界和原 Worker 失联会返回不同错误。审计记录获准读取的流和范围，不复制日志正文。

Worker 节点页每 4 秒更新。停止当前业务执行时，向 `POST /v1/operations` 发送 `cancel`，带上原 `expected_source`、`expected_version` 和 `guarded_binding` 中的 `worker`、`execution_id`、`dispatch_seq`。目标已结束、改派或正在停止时，旧按钮不会取消新的执行。任务详情的取消仍作用于当前版本的实例。授权按每条派发所属的原目录判定，临时任务单独检查。

刷新时，若同一行换成另一条执行或同一次执行的新派发，停止按钮不会继承原按钮的键盘焦点。只有 `cancel` 可携带 `guarded_binding`。收到 `stopping` 后，页面每 4 秒按原请求 ID 查询回执，直到原执行结束。此时页面显示实际终态，期间不会重发停止指令。

在任务详情中直接放行、强制一次、人工标记成功或废弃成功结果时，Web 除了核对来源和版本，还向 `POST /v1/operations` 传入所见的 `expected_execution_id`、`expected_state` 和 `expected_correction`。即使版本相同，只要最近执行、有效状态或修正次数变了，旧确认就不能沿用。中断核对执行 ID。普通取消仍针对同一版本的当前活动执行。

临时任务优先级默认 2000，可选 1000 至 8000。正式任务和 Seeder 默认 3000，可选 0 至 9999。直接放行或强制一次可传入 `priority`。与当前有效值不同时换版，留空沿用有效值。核对回执中的 `previous_priority`、`priority` 和 `remaining_retries`。强制一次创建新执行，失败后无自动重试。参见[调度规则](scheduler-runtime.md)和[历史补登记](historical-seeds.md)。

正式 Seed 和离线发布不能覆盖已有临时任务。若模板生成的逻辑键与临时任务重合，接续预览将冲突项标为 `blocked`，提交时拒绝整批。

## 超时、重传和取消

- Management 先确认目标运行库并写入请求与审计，再发命令。无法完成前置检查时不发送。Scheduler 把人工回执与帧放入同一事务。相同用户、相同请求 ID 和相同内容只生效一次，换内容会冲突。业务拒绝同样保留回执，检查 `status` 和 `reason`。
- `pending_lookup` 表示请求已登记，结果未知。服务每 5 秒只查回执。若原运行库确认没有记录，会返回 `confirmation_required`。人工核对后才可用原请求体加 `reconfirm=true` 再次提交。运行库来源改变时不能凭新库缺少记录判断旧操作未执行。
- 写入后若收到 `403 grants_changed`，调度器可能已经受理。重新核验身份和权限，在原运行库查回执。若权限已变，页面仅保留核对提醒，不带出旧任务和请求号。
- `stopping` 表示 Scheduler 已请求停止，容量仍保留。查回执的 `execution` 和审计的 `stop_resolved` 确认原执行最终结果。若业务命令已先自然结束，保留自然结果。取消生效记 Cancelled，中断生效记 Interrupted。若查询前已经人工修正，`state` 是修正后的有效状态，`outcome` 和 `exit_code` 保留 Worker 的实际结果。
- 详见[调度规则](scheduler-runtime.md)、[真实持仓核对测试](../services/management/tests/integration/test_holdings_desk.py)和[中断恢复测试](../services/management/tests/unit/monitor/test_desk_actions.py)。

## 级联申请与我的请求

在 `POST /v1/cascades/preview` 传入起点 `key`、可选的起点日期段 `start` 和 `end`，以及追踪终点 `until`。仅返回当前目录执行权可见的普通任务。向 `POST /v1/cascades/run` 提交相同范围、预览返回的 `token`、唯一 `request_id` 及 `items`。每行的 `id` 是执行 ID，`paused` 请求暂停，`extend` 请求延期。延期可统一指定正整数 `minutes` 或含时区的绝对时刻 `target`。

预览的 `inputs` 记录当前下游派发时实际采用的上游版本、执行和修正序号。`current_actual` 表明哪些证据仍对应上游当前结果。`actual` 汇总有权查看的历史采用关系。回执的 `choice` 按确认时的状态决定，等待停止或需要重新核对时不会把原地延期写成新建执行。

`deadline_passed` 和 `invalid_deadline` 表示未受理，请调整截止或暂停后重新确认。`stale_recovery` 要求重新预览。若请求发出后连接中断，先按请求 ID 查询，避免重复操作。已受理的批次继续执行。撤权后再次提交同一请求也要重新检查每一项的执行权，缺少任意一项返回 HTTP 403。

`GET /v1/cascades` 只查询本人的回执。访问 `GET /v1/operations` 可查看当前仍有权阅读的个人操作、手工登记和级联申请。支持 `q`、`request_id`、`action`、`status`、`as_of_date`、提交时间区间 `[start,end)`、`sort`、`order`、`offset` 和 `limit`。Scheduler 暂时不可用时 `partial` 提示回执不完整。参见[操作案例](cascade-recovery.md)。
