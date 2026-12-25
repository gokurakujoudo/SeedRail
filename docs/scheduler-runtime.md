# SeedRail 调度引擎 · 0.0.11

Seed 表示根据业务日期和模板创建任务实例。Rail 表示实例沿着依赖关系、时间窗口和执行资源约束推进。Seeder 导出文件，调度宿主显式导入，也可以直接提交已解析的任务定义和模拟执行事件。`StepScheduler` 在内存中运行，`SQLiteScheduler` 支持同版重启恢复和[提交后事件钩子](scheduler-store.md)。两者共用同一套调度规则，调度器不会启动业务子进程。

## 任务状态总图

![任务实例与执行的状态、人工操作、重试和结果优先级](task-state-transitions.svg)

[打开完整状态图](task-state-transitions.svg)。从 Seed 入口沿箭头追踪一次执行。连在活动执行边框上的出口对框内所有符合条件的状态生效。例如 Skip 适用于所有未派发的执行，包含 Paused。派发和接收时仍显示 Ready，确认启动后才进入 Running。

每个版本只在首次登记时应用已求值的 `skip_when`。为真时当帧将首次执行记为 `Skipped`，优先于 `Paused` 和时间检查。分别发出执行与实例的状态事件，跨版本仍按最佳结果汇总。未派发下游按原依赖规则重新判断。默认接受 `Success` 或 `Skipped`，显式 `required` 只接受指定终态。Force Rerun 跳过这项检查，且只运行一次。

进入终态后，执行记录保留本次结果，实例按跨版本优先级显示。Force Rerun 从任意实例终态创建新执行。换版先等同批旧执行全部结束，再按新模板的初态创建首次执行。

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

三个包分别维护 `src` 和 `tests`，测试运行器在临时目录汇总。每个模块在对应包的 `tests/unit` 下有同路径的 `test_<模块名>.py`。业务数据和辅助函数放在 `tests/scenarios`，测试专用配置由 `tests/pyproject.toml` 维护。单元测试不依赖生产配置、模板版本库或本机业务数据。

| 子包 | 模块 | 负责内容 |
| --- | --- | --- |
| seedrail_contracts | task_definitions、dependency_order、seed_batches | 业务键、时间窗口、依赖表达式和重试策略 |
| domain | execution_records、worker_events、frame_events、status_events | 实例、执行尝试、事件、依赖证据和逐帧记录 |
| dependencies | instance_graph | 按批校验、拓扑排序、上下游索引和延迟绑定 |
| dependencies | dependency_evaluation | 独立计算整棵条件树的判定和证据 |
| runtime | execution_lifecycle | 事件队列、状态变更、关闭执行与重试 |
| runtime | worker_feedback | 接收、启动、退出码、异常和超期回报 |
| runtime | operator_controls、pause_controls、manual_runs | 人工运行、暂停、恢复、停止、跳过和废弃 |
| runtime | version_switch | 校验文件、排队、请求停止旧执行、激活新版本及返回回执 |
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

每个任务实例可以保留多条执行记录，同时最多一条未结束。首次执行从等待、Ready、派发到完成沿用同一 ID，实际派发后才占用 Worker 容量。只有自动重试和 Force Rerun 会为已有实例追加执行记录。执行 ID 的分配顺序与实际派发顺序可以不同。

1. 还有待执行或正在运行的尝试时，实例显示当前阶段，例如 Paused、WaitTime、WaitDependency、Ready 或 Running。此时 `result_id` 为空，依赖这个实例的条件返回 WAITING，包括显式要求 Failure 的条件。
2. 调度结束后，实例选择仍然有效且优先级最高的终态。同档取最近一次。优先级从高到低为有效的 Success、同档的 Abolished / Cancelled / Skipped、Failure、同档的 Error / Overdue。优先级相同只影响选取结果，依赖判断仍区分具体状态。
3. `best_result` 保留最佳历史结果，`phase` 记录最近一次执行阶段或废弃操作，`TaskInstance.state` 供下游判断。`TaskExecution.state` 记录本次执行自身的状态。派发前跳过、取消或超期也会关闭已有的执行，保留原 ID。已派发下游的执行证据保持不变。

[行情重跑用例](../services/scheduler/tests/integration/test_valuation_reruns.py) 中，首次执行成功，强制重跑期间下游等待。第二次执行失败后立即恢复首次成功的实例结果，快照任务使用第一次执行的证据。之后的成功更新只影响后续判断。

## 人工运行与停止

Worker 已持久确认未受理后，执行会释放原预约并等待改派。此时仍保留首次派发的事实和依赖证据，允许取消，不能跳过。若发生普通任务换版，无论未受理证明先到还是换版请求先到，旧执行都记 `Error` 并记录换版原因。这样新版执行的 `Failure` 能成为实例结果。

操作员通过逻辑实例键操作 `TaskInstance`。Scheduler 处理操作时，以实例当时的状态决定能否执行。同一帧先处理 Worker 回报，再按提交顺序处理人工操作。Worker 回报仍按 execution ID 定位，迟到的旧回报无法改变新执行。

例如，银行对账的第 1 次执行失败，操作员同时取消对账任务。失败回报会先关闭第 1 次执行并创建第 2 次自动重试。Cancel 随后取消第 2 次执行。两条记录分别为 Failure 和 Cancelled，实例状态为 Cancelled。即使同一帧内 Cancel 先到，结果也相同。

| 操作 | 适用条件 | 效果 |
| --- | --- | --- |
| Pause | Initialized、WaitTime 或 WaitDependency | 沿用当前执行并暂停自动调度，保留原时间和重试额度 |
| Resume | Paused | 转入 WaitTime，同帧按原时间和依赖继续判断 |
| Mark as Ready | Paused、WaitTime 或 WaitDependency，包括自动重试 | 直接 Ready，优先级不变时保留原执行和剩余重试次数。改变优先级时换版，重新获得模板重试额度 |
| Force Rerun | 任务实例处于任意终态，无需派发历史 | 保留原执行，新建一条执行，忽略依赖和启动时间，直接进入 Ready，只运行一次，不自动重试 |
| Skip | 未派发且尚未结束 | 关闭当前执行并记为 Skipped，默认可满足依赖 |
| Abolish | 实例当前为 Success | 撤销该实例跨所有版本截至当前的全部成功结果，保留每次执行的原状态，实例变为 Abolished |
| Cancel | 任意未结束的执行 | 未派发时直接关闭。已派发时等 Worker 确认停止后释放容量，保留历史记录 |

### 暂停与恢复

`TaskSpec.initial_state` 默认是 Initialized，也可以设为 Paused。两种初态都会创建第一次执行。若与登记同帧提交 Pause，可在首次时间检查前暂停 Initialized。Paused 不是终态，不能 Force Rerun，不占 Worker 容量。原时间到达、上游成功或 Worker 上线都不会自动解除暂停。

例如银行对账在 09:00 失败，第二条执行原定 09:05 重试，最晚 09:10 启动。09:01 暂停后，各种操作的效果如下。

| 操作 | 结果 |
| --- | --- |
| 09:03 Resume | 同一条执行回到 WaitTime，仍等到 09:05 |
| 09:06 Resume | 先进入 WaitTime，同帧检查依赖，条件满足且有容量即可派发 |
| 09:11 仍未恢复 | 保持 Paused，原截止计时器不会终止执行 |
| 09:11 Resume | 第二条执行进入 Overdue，实例仍采用第一次的 Failure |
| 09:11 Mark as Ready | 第二条执行直接 Ready，绕过启动窗口和依赖 |
| 暂停中 Cancel 或 Skip | 关闭当前执行，分别记录 Cancelled 或 Skipped |

[暂停回放](../services/scheduler/tests/unit/runtime/test_pause_controls.py)覆盖暂停和恢复时保留或重建计时器的两种情况。

### 手工调整优先级与版本比较

直接放行和强制重跑可以填写新的优先级。留空或填入当前值沿用当前版本。调整值须在相应任务类型的范围内，仅作用于这个逻辑实例和业务日。强制重跑时即使换版也只运行一次。普通放行调整优先级时，旧等待执行记 Abolished，旧暂停执行记 Error，均不重试。新版本创建第 1 次执行，直接进入 Ready，使用完整模板重试额度。模板的初态与 `skip_when` 不会重新生效。跨版本结果仍一起汇总，例如旧 Abolished 可以高于新 Failure。

假设 v0 登记时优先级为 3000，手工调至 8000 得到 v1。自动重试或再次不填值的手动操作均沿用 8000。普通 Seed 比较原始登记定义，原模板仍为 3000 时保持 v1 和在途预约。若模板本身改为 8000，即使恰好与当前调优值相同，也会换版。明确指定的补登记换版另行处理。Seeder 的接续请求携带派发的执行 ID，原业务日、目标日期和授权仍需一致。

任务详情里可以选择两个可读的实例版本比较冻结定义。左右可交换，默认只看差异。执行记录不混入定义。每版分别按登记时的目录和当前授权过滤，临时命令的历史仅提供非敏感优先级摘要。回执可核对原优先级、此次生效值和本次执行剩余的重试次数。见[历史与授权用例](../services/scheduler/tests/unit/rpc/test_priority_history.py)。

### 手动放行与强制重跑

例如，第一次执行失败后，第二次执行原定五分钟后重试。操作员可以在等待期间用 Mark as Ready 提前放行第二次执行。如果五分钟到期后它仍在等上游，也可以直接放行。原定时器不再触发，已用重试次数保持不变。

Force Rerun 适用于 Success、Failure、Error、Overdue、Cancelled、Skipped 和 Abolished。即使没有 Worker 接到过任务，操作员也能在任务进入终态后强制重跑。例如，任务在派发前已超期，强制重跑会保留第一条 Overdue 记录并创建第二条 Ready 执行。

等待自动重试、排队等待 Worker、已派发未确认和运行中都禁止再开一条执行。需要提前替换时，先停止旧执行。当前模拟器将 Cancel 视作停止已确认。[本机 Worker](worker-process-wrapper.md)将停止请求和停止确认分开。真实派发时，需要等确认后再释放 Scheduler 容量。

两种人工运行只对本次执行跳过依赖、最早启动时间和最晚启动时间。执行记录保留人工操作类型，依赖证据为空。Worker 标签、容量、优先级和运行超时照常生效。Mark as Ready 若失败并触发自动重试，新的尝试重新检查原时间窗口和依赖。Force Rerun 在 Failure、Error 或 Worker 异常退出后均不自动重试。

例如，行情导入允许自动重试 2 次。初次执行和 2 次重试均失败后，每次 Force Rerun 仅再执行 1 次。连续强制重跑两轮，若均未调整优先级，同一版本有 5 条执行记录。

[人工估值集成测试](../services/scheduler/tests/integration/test_manual_valuation.py) 从行情缺失且尚未到点开始，验证提前放行、重复请求被拒绝、停止确认、截止后强制重跑、等待 Worker 恢复、旧回报迟到和最终发布。

## 整批换版和停止确认

`ExecutionSuperseded(execution_id)` 表示旧执行已因新版覆盖而停止。它是调度器内部的停止确认，使用执行 ID 定位。未派发且未暂停的执行记 Abolished，**Paused 即使未派发也记 Error**。已派发的执行须确认停止后记 Error。记录包含英文原因 `superseded by a new task instance version`、执行 ID 和任务键。任何换版停止都不重试。若同一帧已收到有效的自然完成回报，保留完成结果，仍不重试。重复确认不会修改历史。

`frame.stop_requests` 列出本帧需要向执行端请求停止的执行 ID。同帧已自然结束的执行不再发出请求。已派发的旧执行在确认之前占用容量，暂停其计时器并禁止重试。若未收到有效完成或停止确认，Scheduler 不主动推断它已停止。

同批新增和变更在所有旧执行结束后一起激活，创建首次执行，重新检查未派发的普通下游。等待期间每个被替换的上游均返回 WAITING，即使它已经自然完成。ANY 仍可使用另一份行情。已明确返回 `unchanged` 的任务不再占用换版名额，可以独立处理。无关批次照常登记，涉及待切换键的普通新文件排队，轮到时与当时的定义比较。需要操作者确认的[历史补登记](historical-seeds.md)如遇冲突，则要求重新预览。

`scheduler.versions[key]` 按版本保留原定义、来源、执行 ID 和结果。当前版本继承此前最佳有效结果。每次关闭执行时按处理顺序更新结果，同档采用后处理的结果。下游证据的 `task_instance_version` 指向采用的版本。换版关闭一条执行不会撤销此前的成功。

## 废弃和历史证据

Abolish 只在实例当前显示 Success 时可用，包括最后一次尝试失败、较早的成功仍然有效的情况。Scheduler 记录废弃覆盖到的尝试序号 `abolished_through`，清除对旧成功记录的引用。该操作不创建执行，不改写原退出码，也不会撤销已派发的下游。重复废弃会被拒绝。

未派发的普通下游重新判断依赖。若唯一成功来源被废弃，Ready 回到 WaitDependency，记录 IMPOSSIBLE。若 ANY 仍有其他有效来源，则使用新的证据。已派发但尚未启动的下游照常继续。详见[行情撤回回放](../services/scheduler/tests/integration/test_price_withdrawal.py)。

| 场景 | 执行结果 | 实例对外状态 |
| --- | --- | --- |
| 两次成功后 Abolish | 两条 Success 原样保留 | Abolished |
| 强制重跑，正在执行 | Running | Running |
| 强制重跑失败，无自动重试 | Failure | Abolished |
| 再次重跑后主动取消 | Cancelled | Cancelled，同档取最新 |
| 再次重跑成功 | Success | Success，使用新执行的证据 |

如果银行先返回业务失败，重试因连接异常结束，实例仍为 Failure，依赖 Failure 的下游引用第一次执行。只有 Error 与 Overdue 竞争时，取较新的结果。详见[银行对账回放](../services/scheduler/tests/unit/runtime/test_execution_lifecycle.py)。

### 为事件钩子区分两个对象

当前 `SchedulerFrame.completed` 保存本帧关闭的执行，`changes` 保存实例的可见状态变化。`notifications` 记录逐次变化。事件钩子可分别订阅 `execution.status_changed` 和 `instance.status_changed`。前者按执行 ID 区分，后者按实例唯一键区分。两者独立比较各自的前后状态，不能从一类事件推导另一类。

例如重跑失败时，执行由 Running 变为 Failure，实例可同时由 Running 回到 Abolished。执行失败告警应订阅执行事件。依赖实例 Failure 的任务此时不放行。单独 Abolish 只改变实例状态。SQLite 模式下可以在帧提交后按订阅独立投递，具体示例见[持久化与事件钩子](scheduler-store.md)。

## 依赖判定

默认成功或跳过均可满足叶节点，指定目标状态时精确匹配。待绑定、执行中和可自动重试的上游仍有机会满足条件。

| 规则 | SATISFIED | WAITING | IMPOSSIBLE |
| --- | --- | --- | --- |
| ALL | 全部满足 | 尚有等待项且无失败项 | 有条件已无法满足 |
| ANY | 至少一项满足 | 尚无满足项，仍有候选 | 所有候选都无法满足 |
| AT_LEAST_N | 已达 N 项 | 当前不足，剩余候选足够 | 即使全部剩余候选满足也不足 N |
| EXACTLY_N | 全部叶节点已终止且恰好 N 项满足 | 仍有叶节点未终止 | 全部叶节点已终止且数量不符 |

拓扑顺序只决定检查顺序。ANY 可以在第二份行情仍运行时放行。EXACTLY_N 要等所有叶节点终止，同时成功的两份行情不会短暂触发单一来源告警。IMPOSSIBLE 保留等待状态，在关联上游变化或超过截止时间时重新处理。

启动窗口两端都包含等号。派发时预留容量，收到实际启动回报才进入 Running。派发后跨过截止时间且尚未收到启动回报时先请求核对，直到确认未启动才判为 Overdue。模拟取消事件表示执行端确认已停止。

[本机服务](local-rpc.md)将人工取消记录为停止请求。只有 Worker 确认整棵进程树结束，Scheduler 才释放容量并结算。失联期间保留原执行。若 Worker 持久确认从未受理且原指令已失效，可沿用原执行 ID 和首次派发证据改派。已派发下游始终保留首次证据，后续 Abolish 不撤回这次放行。自动重试的起点取 Worker 记录的实际结束时刻。

## 文件交接

参见 [Task Template 和 Seeder 使用说明](seed-handoff.md)及[设计与验收](task-template-seeder-design.md)。依赖关系调整安排在不运行任务的维护窗口，在新业务日首次 Seed 时生效。已经 Seed 的旧日期沿用原依赖。

[Management API](management-api.md) 按逻辑键和预期版本提交人工操作。同一版本内操作当前执行，版本不符时拒绝并提示刷新。
