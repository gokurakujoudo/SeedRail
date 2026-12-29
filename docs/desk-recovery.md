# 值班交接时怎样核实一次执行

**先核对运行库和执行号，再读原来的日志。** 如果提交补登记后断线，先用原账号查原请求号。同一个号码在另一套运行库里可能代表另一份工作。这里按 0.0.15 同版本机部署说明，旧版服务不能假设具备同样的来源检查。

## 总览无法刷新

打开“系统总览 → 运行健康”。监控时间来自 Management 处理总览的时刻，配置时间来自该次目录与接续查询，调度时间来自 Scheduler 返回的观测。节点心跳、调度循环和任务完成有各自的时间，不能互相代替。

| 看到的事实 | 能确认什么 | 接下来查什么 |
| --- | --- | --- |
| 浏览器连接失败 | 这次请求未取得可用响应。原画面已过期 | 在部署机器上核对服务进程、监听端口和现有服务日志。恢复后先重新核对账号和运行库 |
| 本机已另行确认 Management 停机 | 经它提交的人工操作和新接续会受阻 | 查原请求是否已受理。Scheduler 与 Worker 可以继续工作，不能据此重跑或释放预约 |
| Scheduler 查询失败或循环记录超过 30 秒 | 页面缺少当前派发进度的可靠依据 | 核对调度进程及最近提交记录，再查目标执行。30 秒是总览的显示提醒，不能当成 Worker 心跳失效或任务超时 |
| 缺少配置观测 | 这次无法确认接续情况 | 恢复后核对编排详情。没有接续查看权时也不会展示全局数量 |
| Worker 已断开 | 不能向该节点正常新派发。原预约须独立核实 | 在可见节点中打开原节点，检查当前派发、执行号与结束回报。返回总览保留打开时的运行库和业务日范围。节点列表按节点本身的范围展示 |

停派、清空及同版重放分别按[维护与恢复流程](recovery-acceptance.md)办理。网页和以下脚本均不使用维护凭据。

## 配置模拟里的接入说明

在“配置 → 检查并预览 → 运行模拟”展开“接入说明”。同名行情程序在不同节点可能使用不同数据源。先看当前主线版本、任务名与这一天求出的节点标签，再查对应的别名、负责团队、手册编号和修订。例如伦敦和波士顿两组部署都运行 `import`，要求 `UK` 的任务只显示 `UK` 对应的声明。它只说明预期约定，实际连通性、凭据和读取内容仍须由业务负责人核实。

部署人员可把经核对的公开声明放入 Management 配置的可选数组 `access_notes`。下方是数组中一项的格式示意，部署时使用同一配置库的真实标识。账号需同时有模板目录和手册目录的配置查看权。服务从启动时的配置加载，不提供网页编辑、文件探测或自动更新。声明只用于解释模拟结果，不影响放行、重试和接续。

```json
{
  "template": "pricing",
  "version": "填写已审核的主线版本标识",
  "folder_id": "填写模板目录标识",
  "task": "prices",
  "tags": ["UK"],
  "alias": "LondonQuotes",
  "team": "London Market Data",
  "manual": "Pricing",
  "revision": 4,
  "manual_folder": "填写手册授权目录标识",
  "verify": "feed"
}
```

- `version` 是版本标识，不能用主线序号、同名文件、支线或当前激活版本代替。两个目录字段使用目录 ID，根目录写空字符串。`tags` 是这项任务要求的完整非空标签集合。节点额外具备的标签不会为任务匹配另一份声明。
- `alias`、`team`、`manual` 只填已审核的公开名称。不要录入密码、地址、密钥或环境变量。`revision` 是正整数。`verify` 只能选择 `feed`（业务日和数据源）、`mapping`（标签与别名映射）、`release`（部署版本）。均为人工核对说明，页面不会执行命令。
- 未配置、未合并的支线、无适用标签、目录变动、手册不可见、无唯一可见匹配等情形统一显示“预期来源未知”。如果同一套标签可能对应多个实际来源，部署人员不要任选一个填入。不可见声明的编号、别名及存在与否均不返回。此处不能作为历史执行当时读取了哪份资料的证据。

## 脚本只接 Management

以下片段在同一个 PowerShell 会话中使用 [Management 本机 API](management-api.md) 的 `$api` 与 `$headers`。`$api` 含 `/v1`，授权头使用当前操作者的个人令牌。不要把令牌放在 URL、运行记录或截图中。网页会话、个人令牌、进程间凭据和维护凭据分别管理。没有权限时停止读取并重新核对授权。

| 入口 | 谁能用 | 会改变什么 |
| --- | --- | --- |
| `GET /v1/executions/{id}/logs` | 对原登记目录有相应正式或临时执行读取权的人 | 记录日志读取审计，不发送执行命令 |
| `POST /v1/seeders/history` | 对本批登记范围有正式执行权的人 | 不带确认值时做预览。带确认值和选择提交时可能新增任务、换版并请求停止旧执行 |
| `GET /v1/operations?action=seed&request_id=…` | 原提交人，按当前仍可见的范围返回 | 只查回执，不重新提交登记 |

### 按原字节位置续读

首次从已核实的执行记录保存 `$source`（运行库）、`$executionId`（执行号）、`$stream`（`stdout` 或 `stderr`）。每条流分别保存游标，第一次 `$offset` 为 0。重新连接仍使用这四个值。下段只读一块。只有下游已妥善保存字节，才持久化下一位置。

```powershell
$sourceQuery = [uri]::EscapeDataString($source)
$uri = "$api/executions/$executionId/logs?stream=$stream&source=$sourceQuery&offset=$offset&limit=65536"
$part = Invoke-RestMethod -Method Get -Uri $uri -Headers $headers -ErrorAction Stop
if ($part.source -cne $source -or $part.execution_id -ne $executionId -or $part.stream -cne $stream) {
    throw '日志来源变化，停止拼接'
}
$bytes = [Convert]::FromBase64String($part.data)
if ($part.next_offset -ne ($offset + $bytes.Length)) {
    throw '日志偏移不连续'
}
```

先解码每块 Base64，再拼接原始字节。UTF-8 中文字符可能横跨两块，不能按显示字符数增加偏移。服务按字节限制块大小，默认 65536，最多 262144。原 `source` 从 0.0.15 起还会在 Management 核权后与当前运行库比对。旧脚本省略它时，只能核对当次请求内部的来源。

| 响应 | 处理 |
| --- | --- |
| `ended=false` 且本块为空 | 这次没有新字节。保留原位置，稍后仍按同一来源读取 |
| `ended=true` | 停止续读。`complete=false` 时明确标记日志不完整 |
| `409 awaiting_worker_record`、`503 worker_offline` | 建档或连接尚待核实，保留原游标。Worker 刚接单、程序还未启动时，从零开始读的文件可能尚未创建 |
| `404 worker_record_missing`、`stream_unavailable` | 本次没有可读证据，停止连续请求并查原 Worker |
| `416 log_offset_beyond_end` | 旧位置已越界，单独重新核实原文件，不能把新片段接在旧字节后 |
| `409 runtime_changed`、401、403、来源缺失 | 停止读取，不切换到同号执行继续拼接。撤权后清除受限画面 |

### 补登记响应丢失

按[历史补登记](historical-seeds.md)先生成唯一请求号，和版本、业务日、参数、选中任务、预览范围及原运行库一起留存。首次预览不传 `confirmation`。确认前核对全部日期和待停项，再由操作者决定是否提交。确认必须使用同一请求号、原输入、返回的确认值和明确选择。不得给旧的预览自动补上确认值。

假设周五和周一同时补登记，周五的旧执行仍占有预约。已按确认后断线，用原来的 `$requestId` 查以下列表。`/operations/{id}` 查的是人工操作，不用于此处的补登记批次。

```powershell
$idQuery = [uri]::EscapeDataString($requestId)
$history = Invoke-RestMethod -Method Get -Headers $headers -ErrorAction Stop `
    -Uri "$api/operations?action=seed&request_id=$idQuery"
$records = @($history.items | Where-Object {
    $_.kind -eq 'seed' -and $_.request_id -ceq $requestId -and $_.source -ceq $source
})
if ($history.partial -or $records.Count -ne 1) {
    throw '无法确认原批次，停止提交并查登记历史'
}
$records[0] | Select-Object request_id, status, days, version
```

核对原运行库、业务日、主线序号、任务和选择。`pending` 表示结果待核实，`waiting` 表示仍在排队或等旧执行停妥。`registered` 表示已登记，业务运行结果另查。`unchanged` 表示沿用原定义，`rejected` 表示登记被拒。若目录权限发生变化，列表中的日期或任务可能不完整。回执缺失、内容不全或来源不明时保留原号，由值班员核实，不能自动再发一次确认，也不能换号重投。
