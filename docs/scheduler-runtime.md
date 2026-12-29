# SeedRail 调度引擎 · 0.0.15

Seed 表示根据业务日期和模板创建任务实例。Rail 表示实例沿着依赖关系、时间窗口和执行资源约束推进。Seeder 导出文件，调度宿主显式导入，也可以直接提交已解析的任务定义和模拟执行事件。`StepScheduler` 在内存中运行，`SQLiteScheduler` 支持同版重启恢复和[提交后事件钩子](scheduler-store.md)。两者共用同一套调度规则，调度器不会启动业务子进程。

## 任务状态总图

![任务实例与执行的状态、人工确认、中断、重跑和版本切换](task-state-transitions.svg)

[打开完整状态图](task-state-transitions.svg)。从 Seed 入口沿箭头追踪一次执行。连在活动执行边框上的出口对框内所有符合条件的状态生效。例如 Skip 适用于所有未派发的执行，包含 Paused。派发和接收时仍显示 Ready，确认启动后才进入 Running。

**一个任务在某个业务日的状态，由当前已激活版本最后创建的执行决定。** 等待中的新执行也立即生效。上一次成功、跳过或被废弃，都不会覆盖本次失败。旧版本和旧执行保留在历史中。

每个版本只在首次登记时检查 `skip_when`。为真时将第一条执行记为 Skipped，优先于 Paused 和时间检查。默认依赖接受 Success、ManuallySucceeded 或 Skipped。写了 `required` 时按相应组、单一状态或状态列表判断。

换版先等同批旧执行全部结束，再激活新版本并创建首次执行。级联重跑使用已登记的定义，由 Scheduler 重新检查依赖和时间。Force Rerun 直接就绪，跳过依赖和时间检查，且只运行一次。

## 单帧处理流程

![Scheduler 取出同刻事件，登记实例，依序处理回报、控制和计时器，按拓扑顺序求值并派发](scheduler-step-frame.svg)

[调度入口](../services/scheduler/src/seedrail_scheduler/runtime/scheduler_core.py)对同一帧的事件按类型分批，同类事件保持提交顺序。批量注册冲突只拒绝该批定义，已注册任务的事件继续处理。一次求值可能触发更多下游检查，全部稳定后才派发。当前帧新排入的同刻事件由下一帧处理。

## 退出码与运行时限

| 任务的 `expected_exit_codes` | 正常退出 0 | 正常退出 2 | 正常退出 7 |
| --- | --- | --- | --- |
| 省略、`None` 或 `[]` | Success | Success | Success |
| `[0]` | Success | Failure | Failure |
| `[0, 2]` | Success | Success | Failure |
| `[2]` | Failure | Success | Failure |

已有任务若只接受 0，需要显式配置 `[0]`。Scheduler 将空策略规范为 `None`，其余值去重、排序并冻结。即使不限制退出码，启动失败、执行异常和运行超时仍为 Error。正常退出始终保留实际退出码。Failure 和 Error 可以触发自动重试，Force Rerun 与被换版停止的执行除外。

`deadline` 限制启动时间，`timeout` 从实际启动起计算。模拟器用完成回报到达的逻辑时刻作为结束时间。恰好在超时边界收到完成回报时按退出码判断。若迟到的启动回报与完成回报同帧到达，也检查实际经过的时间。

## 在 Windows 上验证

从仓库根目录使用 conda 的 py314 创建项目 venv。已创建环境时可跳过第一条命令。

```powershell
conda run -n py314 python -m venv venv
.\venv\Scripts\python.exe -m pip install -e ./packages/contracts -e ./services/seeder -e "./services/scheduler[dev]"
.\venv\Scripts\python.exe -IB services/scheduler/tests/run_tests.py
```

测试统一通过 `run_tests.py` 启动。运行器使用 `lclang.cli`，由 Scheduler 的开发依赖提供。Scheduler 运行包仍可独立安装。每套测试使用独立的 Python `TemporaryDirectory`。运行器复制被测包和测试目录，让子进程在临时目录中运行，将缓存、覆盖率和临时安装留在其中。退出上下文时自动清理，命令失败也会触发清理。请勿在工作区直接运行 pytest。

- 加 `-o suite unit` 单跑单元测试。引擎语句和分支的覆盖率要求均为 100%，只统计单元测试的结果。
- 加 `-o suite integration` 回放跨模块业务流程。加 `-o suite quality` 检查模块、类型、函数命名结构、文件长度和英文 reStructuredText 文档字段。语义和英文表达由代码审核确认。
- 加 `-o wheel` 在临时目录内构建并安装包再运行测试。首次构建可能需要下载构建依赖。
- 在其他系统上使用同一 Python 命令，按平台调整 venv 解释器路径。

## 从一个业务场景读代码

先看 [组合估值集成测试](../services/scheduler/tests/integration/test_portfolio_valuation.py)。星期一计算基金净值需要上周五持仓成功，且交易所和供应商至少有一份行情成功。持仓失败后自动重试一次，重试耗尽后运营人员可以修正数据再重跑。

| 逻辑时间 | 输入 | 调度结果 |
| --- | --- | --- |
| 09:00 | 登记持仓、两份行情、估值和发布 | 三个上游占用执行槽位 |
| 09:01 | 交易所行情成功，持仓失败 | 估值仍为 WaitDependency，等待重试 |
| 09:02 | 供应商行情失败 | 交易所已满足 ANY |
| 09:06 | 持仓重试失败 | 估值保留 WaitDependency，记录 IMPOSSIBLE 和上游证据 |
| 09:20 修复分支 | 人工重跑成功，重复投递成功回报 | 仅派发一次估值，随后发布净值，保留实际采用的两次上游执行标识 |
| 10:05 超期分支 | 10:00 截止后才完成修复 | 估值已 Overdue，发布继续等待，两个任务都不派发 |

## 模块与测试

各服务与共享契约分别维护 `src` 和 `tests`，测试运行器在临时目录汇总。每个模块在对应包的 `tests/unit` 下有同路径的 `test_<模块名>.py`。业务数据和辅助函数放在 `tests/scenarios`，测试专用配置由 `tests/pyproject.toml` 维护。单元测试不依赖生产配置、模板版本库或本机业务数据。

| 子包 | 模块 | 负责内容 |
| --- | --- | --- |
| seedrail_contracts | task_definitions、dependency_order、seed_batches | 业务键、时间窗口、依赖表达式和重试策略 |
| domain | execution_records、worker_events、frame_events、status_events | 实例、执行尝试、事件、依赖证据和逐帧记录 |
| dependencies | instance_graph | 按批校验、拓扑排序、上下游索引和延迟绑定 |
| dependencies | dependency_evaluation | 独立计算整棵条件树的判定和证据 |
| runtime | execution_lifecycle | 事件队列、状态变更、关闭执行与重试 |
| runtime | worker_feedback | 接收、启动、退出码、异常和超期回报 |
| runtime | operator_controls、pause_controls、manual_runs | 人工运行、暂停、恢复、中断、取消、跳过、人工确认与废弃 |
| runtime | cascade_recovery | 核验级联选择、等待中断确认、批量重开或延长等待 |
| runtime | version_switch、seed_decisions | 校验文件、排队、请求停止旧执行、激活新版本及返回回执 |
| runtime | scheduler_core | 时钟推进、同刻事件合并、受影响任务求值和派发 |
| store | sqlite_scheduler、runtime_schema、journal_codec、frame_records | 输入日志、调度帧、状态索引、未确认派发和恢复 |
| store | hook_delivery | 提交后按订阅投递、逐条确认和失败重投 |

`StepScheduler.post_events` 接收带时区的事件。同刻待处理事件先合并，完成回报优先于同刻的超时。通过 `step_frame` 推进一步，`advance_clock` 推进至指定时间，`run_timeline` 运行到没有待处理事件。空闲区间不逐秒轮询。每个 `SchedulerFrame` 记录输入、变更、依赖判定、派发、容量、诊断和下一次唤醒时间。

`InstanceKey` 只含渲染后的 `task_instance_id` 与 `as_of_date`。模板版本不参与依赖匹配。每次尝试有独立的执行标识。下游只按逻辑实例和状态判定，执行标识用于追溯。命令只允许返回退出码和输出流日志。引擎在本阶段模拟退出码和执行错误，日志采集留给 Worker，业务数据不会经由依赖关系传递。

## 派发优先级

普通任务和 Seeder 的 `priority` 为 0–9999 的整数，缺省 3000。零是合法值。临时命令缺省 2000，可选 1000–8000。模板表达式先求值，输入和结果都不把布尔值、小数或字符串当作整数。

同一帧内先接收完成和停止回报，处理人工操作、时间与依赖，再从所有可派发的 Ready 中按优先级降序预约。同值按逻辑键排列。若高优先级任务要求的标签无可用 Worker，其他空位可以分配给满足条件的任务。已预约的工作继续执行。每台 Worker 按提交的帧号和帧内顺序接收新派发，重启后同样遵守该顺序。不同 Worker 的实际进程启动顺序不作保证。

例如行情归档先取得执行 ID 41，优先级 1000。清算后取得 42，优先级 9000。两项同时满足启动条件，单个槽位先给 42。若同一台 Worker 有两个槽位，Scheduler 依次向它发送 42、41。见[顺序与恢复用例](../services/scheduler/tests/unit/rpc/test_priority_delivery.py)。

## 重试和任务实例状态

Seed 创建 `TaskInstance` 时同步创建第一条 `TaskExecution`。在当前版本中，调度器接收已解析的实例定义，整批校验通过后为每个新增实例分配执行 ID，随后检查时间和依赖。重复 Seed 使用相同的原始定义时不多建执行，明确勾选换版重跑的补登记除外，注册失败的批次不会留下孤立的执行记录。

同一逻辑键同时最多有一个活动执行。从等待、Ready、派发到完成沿用同一执行 ID，派发时预约 Worker 容量。自动重试、Force Rerun 和级联重开都会分配新 ID。版本内的执行序号从 1 开始。v0 的第 4 次执行早于 v1 的第 1 次，不能跨版本比较序号，也不能按回报到达时间选取结果。

| 要回答的问题 | 查询依据 | 周五行情例子 |
| --- | --- | --- |
| 当前可以放行哪些下游 | 当前实例 `state`，等于最近创建的执行的有效状态 | 首次成功，强制重跑失败，当前是 Failure |
| 实际发生过什么 | `TaskExecution.outcome`、退出码、时间和 `corrections` | 运维补好文件后人工确认，原始 Failure 和退出码仍可查 |
| 周一估值当时凭什么运行 | 首次派发冻结的上游版本、执行 ID、状态、条件和修正序号 | 依赖人工确认第 1 次修正。之后撤销确认不会改写该证据 |

等待或运行期间 `result_id` 为空。关闭后它指向本次执行，Interrupted 虽然已关闭，依赖仍未结算。自动重试会在同一帧把状态切到新执行的等待阶段。前次失败可触发单次运行告警，尚未派发的依赖 Failure 的任务仍要等待重试结果。

[行情重跑用例](../services/scheduler/tests/integration/test_valuation_reruns.py)里，首次成功后重跑失败，尚未派发的快照任务继续等行情。第三次运行成功才放行，快照使用第三次执行的证据。

## 人工运行与停止

Worker 已持久确认未受理后，执行会释放原预约并等待改派。此时仍保留首次派发的事实和依赖证据，允许取消，不能跳过。若发生普通任务换版，无论未受理证明先到还是换版请求先到，旧执行都记 `Error` 并记录换版原因。新版本生效后，旧记录只供追溯。

操作员通过逻辑实例键操作 `TaskInstance`。Scheduler 处理操作时，以实例当时的状态决定能否执行。同一帧先处理 Worker 回报，再按提交顺序处理人工操作。Worker 回报仍按 execution ID 定位，迟到的旧回报无法改变新执行。

例如，银行对账的第 1 次执行失败，操作员同时取消对账任务。失败回报会先关闭第 1 次执行并创建第 2 次自动重试。Cancel 随后取消第 2 次执行。两条记录分别为 Failure 和 Cancelled，实例状态为 Cancelled。即使同一帧内 Cancel 先到，结果也相同。

| 操作 | 适用条件 | 效果 |
| --- | --- | --- |
| Pause | Initialized、WaitTime 或 WaitDependency | 沿用当前执行并暂停自动调度，保留原时间和重试额度 |
| Resume | Paused | 转入 WaitTime，同帧按原时间和依赖继续判断 |
| Mark as Ready | Paused、WaitTime 或 WaitDependency，包括自动重试 | 直接 Ready，优先级不变时保留原执行和剩余重试次数。改变优先级时换版，重新获得模板重试额度 |
| Force Rerun | 任务实例已结束或已中断，无需派发历史 | 保留原执行，新建一条执行，忽略依赖和启动时间，直接进入 Ready，只运行一次，不自动重试 |
| Skip | 未派发且尚未结束 | 关闭当前执行并记为 Skipped，默认可满足依赖 |
| Interrupt | Running 且尚未请求停止 | 确认整棵进程树被中断后关闭执行，记 Interrupted，不自动重试。自然完成抢先发生时保留实际结果 |
| Mark as Success | 未成功且没有在途命令，包含等待、暂停、中断和已结束执行 | 运维填写外部处理说明，就地标记 ManuallySucceeded，不新建执行 |
| Abolish | Success 或 ManuallySucceeded | 将最新执行的有效状态改为 Abolished，保留原始结果和人工操作历史 |
| Cancel | 任意未结束的执行 | 未派发时直接关闭。已派发时等 Worker 确认停止后释放容量，保留历史记录 |

### 暂停与恢复

`TaskSpec.initial_state` 默认是 Initialized，也可以设为 Paused。两种初态都会创建第一次执行。若与登记同帧提交 Pause，可在首次时间检查前暂停 Initialized。Paused 不是终态，不能 Force Rerun，不占 Worker 容量。原时间到达、上游成功或 Worker 上线都不会自动解除暂停。

例如银行对账在 09:00 失败，第二条执行原定 09:05 重试，最晚 09:10 启动。09:01 暂停后，各种操作的效果如下。

| 操作 | 结果 |
| --- | --- |
| 09:03 Resume | 同一条执行回到 WaitTime，仍等到 09:05 |
| 09:06 Resume | 先进入 WaitTime，同帧检查依赖，条件满足且有容量即可派发 |
| 09:11 仍未恢复 | 保持 Paused，原截止计时器不会终止执行 |
| 09:11 Resume | 第二条执行和实例都为 Overdue，第一次的 Failure 留在历史 |
| 09:11 Mark as Ready | 第二条执行直接 Ready，绕过启动窗口和依赖 |
| 暂停中 Cancel 或 Skip | 关闭当前执行，分别记录 Cancelled 或 Skipped |

[暂停回放](../services/scheduler/tests/unit/runtime/test_pause_controls.py)覆盖暂停和恢复时保留或重建计时器的两种情况。

### 手工调整优先级与版本比较

直接放行和强制重跑可以填写新的优先级。留空或填入当前值沿用当前版本。调整值须在相应任务类型的范围内，仅作用于这个逻辑实例和业务日。强制重跑时即使换版也只运行一次。普通放行调整优先级时，旧等待执行记 Abolished，旧暂停执行记 Error，均不重试。新版本创建第 1 次执行，直接进入 Ready，使用完整模板重试额度。模板的初态与 `skip_when` 不会重新生效。旧执行的 Abolished 不影响新一版的 Failure。

假设 v0 登记时优先级为 3000，手工调至 8000 得到 v1。自动重试或再次不填值的手动操作均沿用 8000。普通 Seed 比较原始登记定义，原模板仍为 3000 时保持 v1 和在途预约。若模板本身改为 8000，仍能识别注册定义的变化。自动 Seeder 保留已人工干预的任务，手工 Seed 可明确选择换版。Seeder 的接续请求携带派发的执行 ID，原业务日、目标日期和授权仍需一致。

任务详情里可以选择两个可读的实例版本比较冻结定义。左右可交换，默认只看差异。执行记录不混入定义。每版分别按登记时的目录和当前授权过滤，临时命令的历史仅提供非敏感优先级摘要。回执可核对原优先级、此次生效值和本次执行剩余的重试次数。见[历史与授权用例](../services/scheduler/tests/unit/rpc/test_priority_history.py)。

### 手动放行与强制重跑

例如，第一次执行失败后，第二次执行原定五分钟后重试。操作员可以在等待期间用 Mark as Ready 提前放行第二次执行。如果五分钟到期后它仍在等上游，也可以直接放行。原定时器不再触发，已用重试次数保持不变。

Force Rerun 适用于 Success、ManuallySucceeded、Failure、Error、Overdue、Cancelled、Skipped、Abolished 和 Interrupted。即使没有 Worker 接到过任务，操作员也能在任务进入终态后强制重跑。例如，任务在派发前已超期，强制重跑会保留第一条 Overdue 记录并创建第二条 Ready 执行。

等待自动重试、排队等待 Worker、已派发未确认和运行中都禁止再开一条执行。需要提前替换时，先停止旧执行。当前模拟器将 Cancel 视作停止已确认。[本机 Worker](worker-process-wrapper.md)将停止请求和停止确认分开。真实派发时，需要等确认后再释放 Scheduler 容量。

两种人工运行只对本次执行跳过依赖、最早启动时间和最晚启动时间。执行记录保留人工操作类型，依赖证据为空。Worker 标签、容量、优先级和运行超时照常生效。Mark as Ready 若失败并触发自动重试，新的尝试重新检查原时间窗口和依赖。Force Rerun 在 Failure、Error 或 Worker 异常退出后均不自动重试。

例如，行情导入允许自动重试 2 次。初次执行和 2 次重试均失败后，每次 Force Rerun 仅再执行 1 次。连续强制重跑两轮，若均未调整优先级，同一版本有 5 条执行记录。

[人工估值集成测试](../services/scheduler/tests/integration/test_manual_valuation.py) 从行情缺失且尚未到点开始，验证提前放行、重复请求被拒绝、停止确认、截止后强制重跑、等待 Worker 恢复、旧回报迟到和最终发布。

## 整批换版和停止确认

`ExecutionSuperseded(execution_id)` 表示旧执行已因新版覆盖而停止。它是调度器内部的停止确认，使用执行 ID 定位。未派发且未暂停的执行记 Abolished，**Paused 即使未派发也记 Error**。已派发的执行须确认停止后记 Error。记录包含英文原因 `superseded by a new task instance version`、执行 ID 和任务键。任何换版停止都不重试。若同一帧已收到有效的自然完成回报，保留完成结果，仍不重试。重复确认不会修改历史。

`frame.stop_requests` 列出本帧需要向执行端请求停止的执行 ID。同帧已自然结束的执行不再发出请求。已派发的旧执行在确认之前占用容量，暂停其计时器并禁止重试。若未收到有效完成或停止确认，Scheduler 不主动推断它已停止。

同批新增和变更在所有旧执行结束后一起激活，创建首次执行，重新检查未派发的普通下游。等待期间每个被替换的上游均返回 WAITING，即使它已经自然完成。ANY 仍可使用另一份行情。已明确返回 `unchanged` 的任务不再占用换版名额，可以独立处理。无关批次照常登记，涉及待切换键的普通新文件排队，轮到时与当时的定义比较。需要操作者确认的[历史补登记](historical-seeds.md)如遇冲突，则要求重新预览。

`scheduler.versions[key]` 按版本保留定义、来源、执行 ID 和每版最新状态。新版本不继承旧结果。下游证据的 `task_instance_version` 指向首次放行时实际采用的版本。

## 人工修正和历史证据

值班员在外部修好数据后，可用所属目录的执行权限确认成功。必须填写说明。已派发且结果未知时先确认命令已停止并完成对账，不能把 Worker 失联当作停止。重新确认时核对版本、执行 ID、有效状态和修正序号，防止旧操作覆盖后来的一次重试或修正。

下表跟踪同一条行情导入执行。它只跑过一次，退出码始终保留为 2。若操作员确认了尚未启动的等待任务，原始结果、启动时间和退出码均留空。

| 操作 | 有效状态 | 新满足的依赖 |
| --- | --- | --- |
| 导入命令返回 2，要求 0 且没有自动重试 | Failure | Failure、FailureGroup |
| 外部补齐行情，填写处理说明并确认 | ManuallySucceeded | 默认依赖、SuccessGroup、ManuallySucceeded |
| 发现文件仍有问题，单独 Abolish | Abolished | FailureGroup、Abolished |
| Force Rerun 创建下一次执行 | Ready | 暂无，等待这次执行 |
| 新执行返回 0 | Success | 默认依赖、SuccessGroup、Success |

修正操作更改同一次执行的有效状态，保存操作者、时间、说明和前后状态，不伪造 Worker 回报。未派发的普通下游重新判断。唯一来源被废弃时，原先排队的 Ready 回到 WaitDependency。ANY 可改用其他有效来源。已派发下游的证据和操作保持不变。见[行情撤回](../services/scheduler/tests/integration/test_price_withdrawal.py)和[跨重启修正](../services/scheduler/tests/integration/test_scheduler_recovery.py)。

如果停止请求发出后，命令先自然失败，随后值班员在 Management 查询停止回执前人工补数，停止审计同时记录原始 Failure、退出码和当前 ManuallySucceeded。回执与 Worker 停止提示也区分这两个结果。操作受理后若操作者在响应返回前被撤权，已受理的动作继续，Management 不再把结果返回给该操作者。

### 级联重跑与中断

从起点开始，逐层选择要一起修复的下游。未选节点沿用原调度，例如自己的最晚启动已过时仍会 Overdue。选择使用原定义的级联重跑时，可将有限截止增加一段时长，或统一延长到更晚的时刻。无限期的任务维持原状。批次不会改变运行超时。

- 仍在等待的任务保留执行 ID、原最早启动、重试时刻和已用次数，可暂停。已结束或已中断的任务会新建执行，依赖和时间重新检查，也可从暂停开始。
- 对运行中的任务，先申请中断，等 Worker 确认。只有所有选中项准备好才一起生效。若有命令抢先自然结束，保留真实结果，不自动重开整批。刷新后再次核对。
- [真实中断回放](../services/scheduler/tests/unit/rpc/test_interrupt_transfer.py)中，周五行情中断后，周一估值等待。外部修复并确认后估值可继续。若估值已过期，必须另行重开。

### 两类状态事件

`execution.status_changed` 跟踪具体执行，`instance.status_changed` 跟踪逻辑任务。人工确认和撤销确认都会发出这两类变化，但不会在 `SchedulerFrame.completed` 伪造新的执行结束。一次失败引发自动重试时，执行事件记录原来的 Failure，实例事件记录进入新执行的 WaitTime。详见[持久化与事件钩子](scheduler-store.md)。

## 依赖判定

`required` 在一个依赖条目内指定可接受的结果。列表中任一状态命中，该条目只计一次。组名独立填写，不能混进具体状态列表。空列表、未知状态和未结算状态会被拒绝。模板写法改变但接受的状态集合相同时，不触发定义换版。

| `required` | 放行条件 |
| --- | --- |
| 省略或 `None` | Success、ManuallySucceeded 或 Skipped |
| `"SuccessGroup"` | Success 或 ManuallySucceeded |
| `"FailureGroup"` | Failure、Error、Overdue 或 Abolished |
| `"Success"` 或其他单一终态 | 只匹配该有效状态 |
| `["Failure", "Error"]` | 仅 Failure 或 Error |

Cancelled 和 Skipped 单列，均不触发失败组。Interrupted 既不算失败也不算已结算，依赖它的条件继续等待。

| 规则 | SATISFIED | WAITING | IMPOSSIBLE |
| --- | --- | --- | --- |
| ALL | 全部满足 | 尚有等待项且无失败项 | 有条件已无法满足 |
| ANY | 至少一项满足 | 尚无满足项，仍有候选 | 所有候选都无法满足 |
| AT_LEAST_N | 已达 N 项 | 当前不足，剩余候选足够 | 即使全部剩余候选满足也不足 N |
| EXACTLY_N | 全部叶节点已结算且恰好 N 项满足 | 仍有叶节点未结算 | 全部叶节点已结算且数量不符 |

拓扑顺序只决定检查顺序。ANY 可以在第二份行情仍运行时放行。EXACTLY_N 要等所有叶节点结算，同时成功的两份行情不会短暂触发单一来源告警。IMPOSSIBLE 保留等待状态，在关联上游变化或超过截止时间时重新处理。

启动窗口两端都包含等号。派发时预留容量，收到实际启动回报才进入 Running。派发后跨过截止时间且尚未收到启动回报时先请求核对，直到确认未启动才判为 Overdue。模拟取消事件表示执行端确认已停止。

[本机服务](local-rpc.md)将人工取消记录为停止请求。只有 Worker 确认整棵进程树结束，Scheduler 才释放容量并结算。失联期间保留原执行。若 Worker 持久确认从未受理且原指令已失效，可沿用原执行 ID 和首次派发证据改派。已派发下游始终保留首次证据，后续 Abolish 不撤回这次放行。自动重试的起点取 Worker 记录的实际结束时刻。

## 文件交接

参见 [Task Template 和 Seeder 使用说明](seed-handoff.md)及[设计与验收](task-template-seeder-design.md)。依赖关系调整安排在不运行任务的维护窗口，在新业务日首次 Seed 时生效。已经 Seed 的旧日期沿用原依赖。

[Management API](management-api.md) 按逻辑键和预期版本提交人工操作。普通操作作用于同版当前执行。中断需指定运行中的执行 ID，人工确认和废弃还核对状态及修正序号。观察已过期时拒绝并提示刷新。
