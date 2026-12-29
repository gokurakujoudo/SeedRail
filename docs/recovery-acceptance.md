# 同机恢复和停派验收

仅重启 Scheduler 时，保留原 Worker 进程。停止 Worker 会中止它监管的业务进程树。需要停整套服务时，先停派，等每台 Worker 的预约、进程和未确认回报都清空，再停 Worker。以下流程仅适用于同机、同版、同路径的 0.0.15 部署。

## 停派前准备

Windows 上强制终止 Scheduler 后，首次读取运行库版本偶尔会出现 `SQLITE_IOERR_TRUNCATE`。仅当这一步返回该错误码时，Scheduler 关闭连接，依次等待 30、80、200、500 和 1000 毫秒，用新连接重试。仍读到相同错误就停止启动并报告路径和错误码。如果等待期间原文件被移走，重连失败，不会创建空库。其他读写错误直接抛出。这个处理不重做建表、写入或派发，也不删除 SQLite 辅助文件。

按[本机服务配置](local-rpc.md)部署。在 Scheduler 的配置中增加 `maintenance_token`，使用单独生成的随机凭据，至少 16 个字符。不能与发布端、Management 或任一 Worker 共用。省略时 Scheduler 不注册维护接口。维护人员另存 `C:/SeedRail/maintenance.json`，只放 Scheduler 端口和该凭据。请用文件权限限定为本机运维账号可读，业务命令账号也应隔离。

```json
{"port":8400,"token":"<replace-with-maintenance-token>"}
```

维护操作只接受该凭据。Web 内建 admin、业务账号、发布端和节点的凭据都无权停派。下例假设已激活安装环境。先查询运行库标识 `source`，与部署记录核对。输出中的 `frame` 是上一次停派或恢复的生效帧号，未操作过时为 0。每次调度决定在同一笔数据库事务中提交，这个编号用来区分先后两次维护。

```powershell
$address = 'C:/SeedRail/maintenance.json'
seedrail-scheduler maintenance -o config $address -o action status
```

## 只读诊断与离线重放

0.0.15 增加 `seedrail-scheduler inspect`。四种模式各自只读取指定材料，`--dryrun` 只列将做的检查。网页没有这些维护入口。只读检查不会停派、恢复、向 Worker 下发命令或确认订阅。

### 核对连接与运行状态

以下命令在部署机器上运行。三个配置文件供比较。另一个独立的 `$address` 保存已核实的维护端口与凭据，不会把令牌发往被检查文件新填写的地址。

```powershell
seedrail-scheduler inspect -o mode settings -o scheduler scheduler.json -o worker worker.json -o management management.json -o peer $address
seedrail-scheduler inspect -o mode status -o peer $address
```

- `settings` 逐字段列出配置文件绝对路径、来源 `origin`、保存值 `saved`、缺省值 `default` 和能独立核实的现场值 `observed`。省略 `peer` 只比较文件。无法连接时不能断定进程已停。
- `status` 只调用本机 `GET /v1/maintenance/inspection`。核实版本、库标识、库格式、最后提交修订、帧数、实例数、执行数、待确认的订阅事件数、各节点观测和预约总数。一个事件如有两份订阅尚未确认，积压按两份计算。节点的 `pending` 来自上次心跳，`fresh=false` 时不能用它确认当前已经清空。查询成功与 `drained=true` 是两件事。

- `paused=true`、没有预约、所有节点均确认清空才会得到 `drained=true`。这只回答派发是否清空。按下方维护流程处理停写和备份，不能把查询成功当作允许关机或恢复派发。

阅读 `settings` 的结果时，先核对哪个文件供当前进程使用。文件比较不验证各服务配置的凭据是否匹配。

| 要核对的内容 | 判读方法 |
| --- | --- |
| Scheduler 的监听端口 | 比较 Scheduler 的 `port`、Worker 的 `scheduler_port` 和 Management 的 `scheduler.port`。例如依次为 8400、8409、8400 即有冲突。提供维护地址后，还会比对 Scheduler 当前监听端口和未超时的心跳报告的目标端口 |
| 节点名和反向端口 | Worker 的 `name` 必须是 Scheduler 的 `workers` 中的一个名字。把 `market` 改成未登记的 `market2` 时，即使三个目标端口全为 8400 也有冲突。按该名字核对 `workers[name].port` 和 Worker 的 `port`，两者应相同且与 Scheduler 端口不同。检查单个 Worker 时允许另有其他已登记节点 |
| 心跳与失联 | 可读文件省略 Worker 的 `interval` 或 Scheduler 的 `silence` 时，来源标为 `default`，分别为 5 秒和 15 秒。手工写入相同值仍标为 `file`。文件缺失、字段显式填空或取值非法时标为 `unknown`。二者作用不同，不要求数值相等 |
| 现场证据 | 当前心跳能核实 Worker 名称及其目标端口。维护清单还包括历史节点，只有旧记录不能证明该节点在线。没有加载依据的项目显示 `null`，包括心跳参数、Worker 的监听端口及 Management 的目标端口 |

`conflict` 表示已有明确冲突，优先于材料缺失。缺必要字段、指定的维护查询失败或材料无效时返回 `unknown`。这两种情况退出码均非零。`consistent_files` 只说明所查字段齐全且未发现以上冲突，无法据此断定配置已生效或服务已连通。

### 核对同版备份

保留部署版本、原库 `source` 和停写点的 `history.revision`。修订包含输入和时钟记录，区别于维护 `frame`。先按照下方流程停写。若停机前又写入了记录，必须重新核实末次修订。库格式 6 本身无法区分 0.0.14 和 0.0.15，先用原安装清单核实版本。没有独立来源或无法证明停写时，不采用这份副本。

在已停写的**原库**生成清单。下例中，`$source`、`$revision` 来自已核对的停机记录，`$original` 和 `$copy` 分别为原文件与同一停机点的独立备份。清单放在受保护位置，和待检副本分开保管，不能由副本给自己补开。

```powershell
$record = seedrail-scheduler inspect -o mode reference -o database $original -o source $source -o revision $revision
if ($LASTEXITCODE -eq 0) { $record | Set-Content -LiteralPath $inventory -Encoding utf8 }
```

只在本次封存成功后核查副本。主文件及当时存在的 `-wal`、`-shm` 旁文件一起保存，逐个核对有无和内容摘要。不要先用 SQLite 打开备份来检查，打开可能改变旁文件。清单依赖独立保管，只用于本次一致性核验。

```powershell
seedrail-scheduler inspect -o mode snapshot -o database $copy -o reference $inventory
```

两种离线模式都先阻止并发写入，只对临时工作副本使用 SQLite。格式 5、应用标识不符、缺必要旁文件、库标识或修订不一致均中止。重放通过后列出最后决定帧、下一次唤醒、执行和预约数量、订阅确认位置。订阅按名称排序，仅返回位置。临时目录退出时清除。即使重放通过，也要另外检查 Management、Worker、业务日志和停机之后出现的外部结果。

## 用脚本启动本机三项服务

同一 Python 环境安装全部服务后，可用[本机脚本](../tools/local_services.py)管理一套 Scheduler、Management 和一个 Worker。保留同目录下的[进程核验模块](../tools/host_ownership.py)。将 `scheduler.json`、`management.json`、`worker.json` 和 `maintenance.json` 放在同一个受限目录。三项服务各用一个端口。建议业务命令、运行库和日志采用绝对路径。这个脚本以配置目录作为工作目录。

```powershell
$root = 'C:/SeedRail'
python -IB ./tools/local_services.py start -o root $root --dryrun
python -IB ./tools/local_services.py start -o root $root
```

预演只检查配置。实际启动后，三项服务在独立后台进程中运行，各自写入同名 `.log`。关闭启动终端不会发出停机请求。原运行库已停派时，启动脚本不会恢复派发。重复执行不会再启动已有进程。启动中断时，先检查日志、进程和端口，确认没有其他部署占用后重试，脚本只补启动缺失的服务。

每个进程都独占角色锁和本次启动的专用锁。`.owner` 包含角色、进程号、本次随机标记和配置摘要。补启动和发出每个停机请求前，脚本核对所有存活角色、专用锁、解释器路径、配置目录和四个文件的原始内容。即使只改了换行也要先恢复原文件。要改端口、换库或轮换凭据，先用原配置停稳整套服务。若已误换，保留现场并找回原配置，不能拿另一套库的清单关闭旧 Worker。

首次启动时，脚本把运行库标识保存到配置目录的 `scheduler.source`。请将它和两端的数据库一同备份。后续启动会核对该标识、Scheduler 库和在线服务。已登记过的 Worker 还要提供原执行库，库标识必须相同，启动计数不能比 Scheduler 上次登记的更小。缺库或标识不符时先找回原库，切勿删掉标识绕过检查。若连同标识和全部本机记录一起丢失，空目录无法证明此前运行过哪些任务。

**限制配置目录的写权限**，包括 `scheduler.source`、`.owner`、`.host`、`.lock` 和停机标记。脚本仅管理自己在此目录启动的服务，不按名称或进程号结束进程。已手工启动的服务仍由原负责人管理。各服务和任务默认继承启动账号的 Windows 权限，请在可信的本机环境运行。见[运行库替换演练](../services/scheduler/tests/integration/test_local_services.py)和[执行库核验](../services/scheduler/tests/integration/test_local_worker_identity.py)。

Worker 在写入中途异常退出时，SQLite 可能需要在首次读取前回滚未提交的内容。脚本只打开已登记的原文件，允许 SQLite 完成回滚后再核对身份，缺库时不会创建替代库。请保留同目录下的数据库辅助文件。

## 判断能否恢复派发

没有在跑的任务，还需要确认每个 Worker 都已对账且能够接单。比如日志盘写满后，即使队列已空，`wait` 仍会报告未核清，`resume` 也会拒绝。修复磁盘并人工恢复 Worker 接单后，等新心跳确认，再用原停派帧核验。直接使用维护接口时，`frame` 必须是 JSON 整数。

当调度循环同时发现多个会话失联时，Scheduler 先撤销这些节点的可用容量，再处理延迟的定时事件。已经预约的执行仍归原 Worker。若心跳写入失败，该会话失效，Worker 需要重新登记。如果连回滚重读也失败，Scheduler 会在处理后续请求和定时事件前重新读完已提交的记录，继续排除失效会话。见[心跳和存储连续故障测试](../services/scheduler/tests/unit/rpc/test_failed_heartbeat.py)。

## 停整套服务

1. 暂停外部提交和配置编辑，保留 Management、Scheduler、Worker 与 Seeder 接续所需的连接。将示例中的标识换成核验过的值。

   ```powershell
   $source = '<verified-source>'
   seedrail-scheduler maintenance -o config $address -o action pause -o source $source
   ```

2. 检查 `paused=true` 和 `frame`。在停派生效前已提交的指令可能在停派后才启动。Scheduler 继续按原绑定交付、接收结果并核对停止请求。停派期间新登记的执行仍会排队，已撤销绑定的执行不会改派。最晚启动、执行超时和重试等待照常计时。重复停派返回原停派帧。
3. 用返回的停派帧轮询。例如停派帧为 146。

   ```powershell
   $pauseFrame = 146
   seedrail-scheduler maintenance -o config $address -o action wait -o source $source -o frame $pauseFrame -o timeout 120
   ```

   `wait` 默认等 30 秒，设 0 只检查一次。退出码 0 且 `drained=true` 表示已核清。超时返回非零和最后一次清单，不杀进程、不延长时限、不自动恢复。超时或连接失败时保留停派。若停派请求本身丢失响应，用 `status` 查实际结果。

| 清单 | 值班员核对什么 |
| --- | --- |
| `bindings` | 每条按 `source`、`execution_id`、`dispatch_seq`、Worker 查原单。Ready 且 `accepted_at` 为空也可能已被受理。Running 需要整树结束证据。`stop` 非空表示仍待停止确认。 |
| `workers` | 核对 `store_id`、启动次数 `boot` 和启动代次 `generation`。`connected=false` 含掉线或新会话尚未核对。`fresh=false` 表示还需停派或最后一条回报之后的心跳。 |
| `active`、`pending`、`unconfirmed` | 分别是活动绑定、待确认总数和待确认绑定。每项依次给出运行库、执行 ID、派发序号。掉线时仅供核对上一次清单。报告每页最多 128 条，要等全部确认。 |
| `blocked=true` 或 `clear=false` | 检查节点存储和进程状态。日志或记录故障先排障，再以该节点凭据调用 `POST /v1/workers/refresh`。再次核实心跳、预约与回报。不要删库、改记录或借另一节点重复执行。 |

4. 只有全部核清后才能停机。脚本启动的部署执行下面的命令。脚本再次核对回执，并对照本机 Worker 的库标识和启动次数。关闭 Scheduler 后，脚本独占原库的服务锁，复查持久化的停派帧和 Worker 本地记录。Worker 在退出前还会自行检查准入标志、故障、未完成执行和未确认回报。若有人同时恢复派发，脚本保留 Worker 和 Management。此时重新启动缺失的服务，核对业务结果后再安排维护。

   ```powershell
   python -IB ./tools/local_services.py stop -o root $root -o source $source -o frame $pauseFrame
   ```

   每个进程最多等待 30 秒。超时或控制脚本中断时，原进程可能还在退出。若仍有当前进程的 `<角色>.stop.<随机标记>`，脚本拒绝补启动或再次停机。检查该角色的日志、原进程和端口，等它退出并释放锁后再用原配置补启动，重新核对停派和清单。不要删除标记或改写进程记录来强行启动。若 Worker 自检发现仍有工作或存储异常，它会拒绝本次请求并保留服务，排障后按原流程重新核清。

   手工启停时，核清后停止各项服务，确保此时没有其他人操作恢复。核实原进程、子进程和端口均已释放。若仍有未知执行，保持原服务可对账，找业务负责人核实外部写入。平台只能去重同一绑定，无法替外部系统保证业务副作用只发生一次。

## 同版还原和明确恢复

仅重启 Scheduler 时用原配置和原库启动即可。运行中的命令继续，重启后各节点分别对账。失联节点的预约仍由它持有，已核清的其他节点可以承接无关任务。若重启前停派，重启后仍停派。

整套还原采用离线副本。停稳后在同一停机点保存 Scheduler、所有 Worker 和 Management 的完整数据目录，包括 SQLite 及可能存在的 WAL 文件、执行日志、准入标志、配置和所需凭据。另记安装版本、绝对路径、账号权限、端口、运行库、节点标识和停派帧。封存时记录文件清单和校验值，限制副本访问。不要只复制主数据库文件。

运维人员须人工核实旧实例已退出、备份来源一致、文件完整、路径与服务账号匹配，以及备份之后是否有业务写入。已登记的 Seeder 命令引用原解释器、包路径和本机连接。若路径变化、存在新写入或无法确认，保持停派，先核实外部结果。不能同时启动两份同源运行库。

1. 保留当前数据的独立副本。在原机原路径还原整套数据，按原配置启动 Scheduler。先核实 `source`、`paused=true` 和原停派帧。恢复 Management、账号和 Worker，暂不开放外部提交。检查服务身份、旧日志、历史回执和接续日期。
2. 再运行同一条 `wait`，核对节点持久库标识不变、重启代次更新且所有节点已核清。旧帧、错库或未核清都不能恢复。只有运维人员确认无误后才运行下面的命令。

   ```powershell
   seedrail-scheduler maintenance -o config $address -o action resume -o source $source -o frame $pauseFrame
   ```

3. 核实 `paused=false`、新的生效帧和原执行 ID。仍在时限内的任务和 Seeder 按正常条件继续。不要重建已经受理的请求。响应丢失时先查询状态或原请求回执。确认危险操作未被受理后，重新预览并由有权人员确认。

## 接口和故障复测

以维护凭据请求本机 Scheduler。用 `GET /v1/maintenance` 查询状态。用 `POST /v1/maintenance` 提交 JSON，如 `{"action":"pause","source":"<verified-source>"}`。`wait` 和 `resume` 还需要整数 `frame`。每次 `wait` 请求只返回一次观察，命令行负责轮询。未配置维护凭据时接口不存在。凭据错误返回 401，运行库变化、停派帧过期、尚未核清时拒绝恢复，返回 409。

下表链接指向可重跑的测试。真实命令把启动标记另写一份，独立核对进程次数。步进试验使用固定的业务时刻，进程试验在写事务、回执或进程事件处中断。表中没有用真实业务数据，也没有通过调系统时间来制造故障。

| 编号 | 中断点和核对结果 |
| --- | --- |
| F1 | [派发提交前后](../services/scheduler/tests/integration/test_maintenance_recovery.py)让 Scheduler 在写入指令时或已提交但尚未发送时退出。前者没有回执、预约、快照或启动，重新提交后启动一次。后者恢复原 ID 和指令，最终只有一份首次派发记录。 |
| F2 | [受理屏障](../services/scheduler/tests/integration/test_receipt_boundaries.py)分别卡在 Wrapper 启动前后。丢失确认时重启 Scheduler，保留原绑定和票据，只启动一次。[撤销证明](../services/scheduler/tests/unit/rpc/test_rpc_delivery.py)与[改派前取消、超期](../services/scheduler/tests/integration/test_recovery_timeline.py)核对同一执行和快照，只有改派会增加绑定序号。 |
| F3 | [独立节点和 129 条回报](../services/scheduler/tests/integration/test_receipt_boundaries.py)确认备用节点可运行无关命令。另一次测试登记 129 条未启动即取消的持久记录，跨过 128 条窗口。逐票核对确认修订、取消事件、容量和零启动。[分页断言](../services/scheduler/tests/unit/rpc/test_maintenance_control.py)核对 128 加 1 的顺序。 |
| F4 | [中止 Worker](../services/scheduler/tests/integration/test_loopback_recovery.py)和[中止 Wrapper](../services/scheduler/tests/integration/test_recovery_ownership.py)核对 Windows Job、原票据、Error、重试次数和新 ID。[主命令提前退出](../services/worker/tests/unit/test_process_wrapper.py)验证存活的子进程仍受超时约束。 |
| F5 | [真实命令结束后投递停止](../services/scheduler/tests/integration/test_recovery_ownership.py)保留自然结果。[确实中断](../services/scheduler/tests/unit/rpc/test_interrupt_transfer.py)和[级联竞争](../services/scheduler/tests/unit/runtime/test_cascade_batch.py)核对 Interrupted 不重试、自然完成要求重确认。[旧停止请求](../services/worker/tests/unit/test_local_worker.py)按旧票据处理。 |
| F6 | [延迟回报](../services/scheduler/tests/integration/test_recovery_timeline.py)在 08:59 记录启动后终止进程。09:00 的失败到 09:10 才送达。5 分钟间隔已过，09:10 截止的重试立即派发，09:09 截止则超期。重复回报不生成第二次失败通知。强制重跑即使还有重试额度也只跑一次。 |
| F7 | [日志写满和终态写失败](../services/scheduler/tests/integration/test_recovery_ownership.py)核对停树、故障心跳、原预约和人工刷新。终态无法写入期间保持未知。确认树已停止且完整结果无法找回时记 lost 和 Error，不能推断原命令有无外部写入。 |
| F8 | [两项换版](../services/scheduler/tests/integration/test_recovery_timeline.py)在两个停止确认之间重启，保留旧图和原回执，无关任务可运行。[撤权试验](../services/management/tests/unit/monitor/test_recovery_actions.py)确认原用户不能再查或发起操作，已受理的停止仍收尾。 |
| F9 | [丢失选择性登记和审批合并响应](../services/scheduler/tests/integration/test_recovery_requests.py)核对只登记选中项，合并前回滚保留支线，合并后主线、审批轮次、激活、支线删除和审计只生效一次。[接续重投](../services/management/tests/unit/seeding/test_seed_delivery.py)与[已有 Seeder](../services/scheduler/tests/unit/rpc/test_seed_decisions.py)验证已有任务不重复创建。 |
| F10 | [事件确认前退出](../services/scheduler/tests/integration/test_interrupted_frame.py)将实际收到的事件 ID 另存，再核对重启后重投的 ID。[订阅隔离](../services/scheduler/tests/unit/store/test_hook_delivery.py)和[实例、执行事件](../services/scheduler/tests/unit/domain/test_status_events.py)分别检查失败隔离和状态顺序。接收方应按来源库和事件 ID 去重。 |
| F11 | [停派和同路径还原](../services/scheduler/tests/integration/test_maintenance_recovery.py)先交付已提交的周五命令，超时后重启仍停派。离线还原 Scheduler 和 Worker 后读回旧日志，明确恢复后周一估值才启动。[三服务启停](../services/scheduler/tests/integration/test_local_services.py)另核对端口冲突、重复启动、未清空或旧帧拒停和原停派状态。调换配置或进程记录后拒停，恢复原配置后长任务只执行一次。Worker 已接到停机请求但尚未退出时拒绝补启动。 |

在项目根目录用以下入口复测。各服务的测试和配置会复制到 Python 临时目录。单元测试包括分支覆盖统计。日常集成回放跨模块业务，恢复套件负责上述独立进程。预期被拒绝的启停命令在测试进程里运行相同的 CLI，核对非零退出码且没有尝试创建服务进程。正常启停保留独立解释器。脚本演练验证本机进程和数据库边界，无法替运维核实真实外部系统的写入。

```powershell
.\venv\Scripts\python.exe -IB services/scheduler/tests/run_tests.py -o suite unit
.\venv\Scripts\python.exe -IB services/scheduler/tests/run_tests.py -o suite integration
.\venv\Scripts\python.exe -IB services/scheduler/tests/run_tests.py -o suite recovery
```
