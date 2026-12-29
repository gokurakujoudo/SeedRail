# SeedRail 0.0.15 · 本机派发、心跳与故障恢复

首次部署见[0.0.15 本机验收](acceptance-0.0.15.md)。整套停机前先按[维护步骤](recovery-acceptance.md)停派并核清所有预约和回报。仅重启 Scheduler 时保留 Worker 及其进程树。

Scheduler 和 Worker 可以在同一台 Windows 主机上独立运行。Scheduler 停机时，Worker 继续监管已经接手的命令。Worker 退出时，Windows Job 停止该 Worker 的业务进程。Scheduler 仅在取得整棵进程树的结束证据后结算执行。

## 启动服务

使用项目的 Python 3.14 虚拟环境。在仓库根目录安装同版软件。单独部署时只需安装 contracts 和对应服务。

```powershell
.\venv\Scripts\python.exe -m pip install ./packages/contracts ./services/scheduler ./services/worker ./services/seeder
```

为 0.0.15 使用新目录。Scheduler 数据库的父目录必须已存在。不要覆盖旧版运行数据，也不要让复制出来的同一运行库同时对外派发。正常重启要复用原来的数据库及 Worker 目录。

下列三个 JSON 文件放在源码仓库外。替换示例占位符，为提交端和每个 Worker 分配不同的随机凭据，长度至少 16 个字符。提交权限允许在本机运行命令。限制配置、日志和数据库的读取权限。

**scheduler.json** 配置调度端口、运行库和获准接入的 Worker。地址固定为 `127.0.0.1`。

```json
{
  "port": 8400,
  "token": "<replace-publisher-secret>",
  "database": "C:/SeedRail/scheduler.sqlite",
  "silence": 15,
  "workers": {
    "market": {"port": 8401, "token": "<replace-market-secret>"}
  }
}
```

**worker.json** 配置本机执行目录、总槽位和心跳周期。可选的 `logs` 指定独立日志目录。

```json
{
  "name": "market",
  "root": "C:/SeedRail/market",
  "capacity": 2,
  "tags": ["pricing"],
  "interval": 5,
  "port": 8401,
  "token": "<replace-market-secret>",
  "scheduler_port": 8400
}
```

**publisher.json** 只需要 Scheduler 端口和提交凭据。

```json
{"port": 8400, "token": "<replace-publisher-secret>"}
```

分别在三个终端运行以下命令。前两个终端保持运行。第三个终端使用[已导出的 Seed 文件](seed-handoff.md)。将配置与 Seed 路径换成本机路径，命令的工作目录建议使用绝对路径。

```powershell
.\venv\Scripts\seedrail-scheduler.exe serve -o config C:/SeedRail/scheduler.json
.\venv\Scripts\seedrail-worker.exe serve -o config C:/SeedRail/worker.json
.\venv\Scripts\seedrail-seeder.exe submit -o config C:/SeedRail/publisher.json -o file C:/SeedRail/seed.json -o submission pricing-20260206-1
```

提交前可加 `--dryrun` 检查参数和文件。相同 `submission_id` 重传相同内容可查询当前回执，内容不同返回冲突。主动重放旧文件时使用新的提交 ID，Scheduler 与当前定义比较后决定是否创建新版本。服务不会扫描文件夹。

## 派发与改派

1. Scheduler 在同一 SQLite 事务提交输入、调度帧、执行、事件钩子、派发记录和发送意图。每个数据库只有一个服务写入者。数据库标识 `source` 和 `execution_id` 共同标识一次执行。
2. Scheduler 预留槽位，冻结任务版本、启动条件和首次派发的依赖证据。Worker 用本地事务登记命令后才能启动 Wrapper。同一绑定重传时返回原票据及最新事实。接单后执行仍为 Ready，实际启动后才为 Running。
3. 派发响应丢失时，原 Worker 的预约仍有效。Scheduler 按原绑定查询。查不到时只允许向原 Worker 重传，取消、换版和启动过期优先处理。即使心跳消失也不能直接把任务交给另一台 Worker。
4. 若 A 的日志盘故障且该命令从未受理，A 要先持久记录该绑定已失效。失效和接单由同一个 SQLite 写锁串行处理。普通满载、网络超时或无法写入失效记录都不能授权改派。
5. 收到失效证明后，Scheduler 可把 #41 从 A 改派给 B。执行 ID、重试额度和首次派发证据保持不变，只有 `dispatch_seq` 递增。即使上游随后被 Abolish，已派发的下游仍然继续。改派仍检查标签、容量和启动截止。人工放行保留原豁免。

## 恢复和结果

| 场景 | 处理方式 |
| --- | --- |
| 心跳中断 | 默认每 5 秒上报，状态变化及时上报。按接收端单调时钟计算，15 秒无有效心跳便关闭该 Worker 的新派发。保留原预约，其他 Worker 独立恢复 |
| 重启或换库 | 核对持久库标识、启动代次、会话和心跳序号。重新注册后先核对执行清单。同名空库、旧会话和遗漏已受理执行的快照都不能恢复容量 |
| Scheduler 重启 | 无网络副作用地重放帧，先禁用历史在线快照，再逐台对账。已受理、运行和等待停止的执行都要核对 |
| Worker 重启 | 复用原目录并核对 Windows Job。保留已写入的终态。无完整结果且确认树已停止才报告 lost，记 Error，按模板决定是否重试 |
| 结果确认丢失 | Worker 递增执行报告修订号，持续重投未确认的累计事实。Scheduler 提交后才确认，同一修订不会再触发下游、重试或事件 |
| 取消与自然完成竞争 | 已派发的取消只写停止意图，先自然退出时保留结果。主命令退出后仍有子进程，若取消实际终止了剩余进程则为 Cancelled |
| 日志写入失败 | 已接单的受影响命令停树，确认后记 Error。Worker 停接并上报原因。人工排障后调用更新接口，实际写入检查通过才恢复 |

正常退出才匹配冻结版本的期待退出码。日志故障、超时、进程丢失和启动错误均为 Error，换版停止为 Error 且不重试。重试等待期从整树实际结束时刻计算。09:00 失败，间隔 5 分钟，09:10 补报时可立即按原条件调度。若原窗口已过则不可补跑。对不能安全重复写入的命令，请关闭模板自动重试。

## HTTP 接口

所有路径以 `/v1` 开头。请求使用 `Authorization: Bearer <token>`。业务去重依据提交 ID 或执行绑定与修订号。请求头 `X-Request-ID` 仅用于排查。

| 接收方与凭据 | 方法和路径 | 用途 |
| --- | --- | --- |
| Scheduler · 提交端 | POST /seeds?submission_id=…，GET /seeds/{submission_id} | 显式提交、查询逐任务回执。回执不代表业务命令完成 |
| Scheduler · 提交端 | GET /executions/{eid} | 分别返回执行状态、任务实例当前状态及 Worker 证据 |
| Scheduler · 提交端 | GET /executions/{eid}/logs?stream=stdout&offset=0&limit=65536 | 转发至原 Worker。可选择 stderr。返回 Base64 原始字节、下一偏移、结束及完整标志，单次上限 262144 字节 |
| Scheduler · 指定 Worker | POST /workers/register，/workers/heartbeat，/reports | 注册、续期、提交累计报告并按票据确认修订 |
| Worker · 对应 Worker | POST /dispatches，/dispatches/withdraw，/executions/query，/executions/stop | 按当前会话和原绑定接单、撤销未受理指令、逐笔对账或请求停止 |
| Worker · 对应 Worker | GET /executions/{eid}/logs | 校验来源、会话和绑定，从该票据登记的原始目录读取 |
| Worker · 对应 Worker | POST /workers/refresh | 人工触发日志和执行库写入检查，无请求体。检查返回的 reason，非空时仍停接 |

本版用于同机同版部署，不支持旧库迁移和跨主机协议。Management 可提供[本机 Web 监控台](web-monitor.md)。普通操作员通过 [Management API](management-api.md) 使用个人令牌。启用时在 Scheduler 配置中单独设置 `management_token`，保留发布端与 Worker 的服务凭据。参见[双进程恢复测试](../services/scheduler/tests/integration/test_loopback_recovery.py)、[丢包与停接测试](../services/scheduler/tests/unit/rpc/test_rpc_delivery.py)和[调度时间线](../services/scheduler/tests/unit/runtime/test_live_feedback.py)。

人工中断使用现有 Worker 停止与核对通道，原因单独记录为 `interrupt`。保留原预约直至确认停止。抢先自然结束以真实结果为准。参见[级联重跑](cascade-recovery.md)。
