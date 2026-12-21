# SeedRail 0.0.1 调度引擎

Seed 表示根据业务日期和模板创建任务实例。Rail 表示实例沿着依赖关系、时间窗口和执行资源约束推进。0.0.1 先实现后半段，输入是已解析的任务定义和模拟执行事件。所有状态保存在内存里，调度器不会启动子进程。

## 任务状态转移图

[完整状态图（离线 HTML，支持分图打印）](task-state-transitions.html)分为等待与派发、七种终态与人工停止、人工运行与重试三幅图。下面的总图用实线表示自动调度，用虚线表示人工操作。方框中的 Ready 分成派发前后两处，方便判断何时可以跳过、废弃和重新检查依赖。

```mermaid
flowchart TD
    Seed([Seed 创建首次执行]) --> I[Initialized]
    I --> T{检查启动窗口}
    T -->|尚早| W[WaitTime]
    W -->|到点| T
    T -->|窗口内| D{检查依赖}
    D -->|WAITING 或 IMPOSSIBLE| P[WaitDependency]
    P -->|上游变化| T
    D -->|SATISFIED| Q[Ready · 未派发]
    Q -->|普通执行的上游变化| T
    W -. Mark as Ready .-> Q
    P -. Mark as Ready .-> Q
    Q -->|标签匹配且有容量| A[Ready · 已派发]
    A -->|确认启动| R[Running]
    R -->|退出码为 0| S[Success]
    R -->|退出码非 0| F[Failure]
    R -->|运行异常或超时| E[Error]
    A -->|启动异常| E
    T -->|已超期| O[Overdue]
    A -->|已超期且确认未启动| O
    F -->|还有额度| N[新建自动重试执行]
    E -->|还有额度| N
    N --> W
    subgraph Manual[按任务实例当前状态执行人工操作]
        U[任意未结束执行] -. Cancel .-> C[Cancelled]
        B[未派发且未结束] -. Skip .-> K[Skipped]
        B -. Abolish .-> H[Abolished]
        Z[实例为任意终态] -. Force Rerun .-> X[新建执行并恢复重试额度]
    end
    X --> Q
```

普通执行在 WaitTime、WaitDependency 或未派发的 Ready 期间超过截止时间，直接进入 Overdue。Mark as Ready 和 Force Rerun 对本次执行跳过整个启动窗口和依赖检查。自动重试重新检查这两项。只有当前执行结束且没有新执行等待或运行时，实例才显示[历史最佳终态](#重试和任务实例状态)。

## 在 Windows 上验证

从仓库根目录使用 conda 的 py314 创建项目 venv。已创建环境时可跳过第一条命令。

```powershell
conda run -n py314 python -m venv venv
.\venv\Scripts\python.exe -m pip install -e "./services/scheduler[dev]"
.\venv\Scripts\python.exe -IB services/scheduler/tests/run_tests.py
```

测试统一通过 `run_tests.py` 启动。每套测试使用独立的 Python `TemporaryDirectory`。运行器复制被测包和测试目录，让子进程在临时目录中运行，将缓存、覆盖率和临时安装留在其中。退出上下文时自动清理，命令失败也会触发清理。请勿在工作区直接运行 pytest。

- 加 `--suite unit` 单跑单元测试。引擎语句和分支的覆盖率要求均为 100%，只统计单元测试的结果。
- 加 `--suite integration` 回放跨模块业务流程。加 `--suite quality` 检查模块、类型、函数命名结构、文件长度和英文 reStructuredText 文档字段。语义和英文表达由代码审核确认。
- 加 `--wheel` 在临时目录内构建并安装包再运行测试。首次构建可能需要下载构建依赖。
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

源码位于 `services/scheduler/src/seedrail_scheduler`。每个模块在 `services/scheduler/tests/unit` 下有同路径的 `test_<模块名>.py`。业务数据和辅助函数放在 `tests/scenarios`，测试专用配置由 `tests/pyproject.toml` 维护。单元测试不依赖生产配置、Git 配置仓库或本机业务数据。

| 子包 | 模块 | 负责内容 |
| --- | --- | --- |
| domain | task_definitions | 业务键、时间窗口、依赖表达式和重试策略 |
| domain | execution_records、frame_events | 实例、执行尝试、事件、依赖证据和逐帧记录 |
| dependencies | instance_graph | 按批校验、拓扑排序、上下游索引和延迟绑定 |
| dependencies | dependency_evaluation | 独立计算整棵条件树的判定和证据 |
| runtime | execution_lifecycle | 事件队列、状态变更、执行回报和重试 |
| runtime | operator_controls | 人工运行、停止、跳过和废弃 |
| runtime | scheduler_core | 时钟推进、同刻事件合并、受影响任务求值和派发 |

`StepScheduler.post_events` 接收带时区的事件。同刻待处理事件先合并，完成回报优先于同刻的超时。通过 `step_frame` 推进一步，`advance_clock` 推进至指定时间，`run_timeline` 运行到没有待处理事件。空闲区间不逐秒轮询。每个 `SchedulerFrame` 记录输入、变更、依赖判定、派发、容量、诊断和下一次唤醒时间。

`InstanceKey` 由任务组、任务、业务日期和排序后的业务维度构成。模板版本不参与依赖匹配。每次尝试有独立的执行标识。下游只按逻辑实例和状态判定，执行标识用于追溯。命令只允许返回退出码和输出流日志。引擎在本阶段模拟退出码和执行错误，日志采集留给 Worker，业务数据不会经由依赖关系传递。

## 重试和任务实例状态

Seed 创建 `TaskInstance` 时同步创建第一条 `TaskExecution`。在 0.0.1 中，调度器接收已解析的实例定义，整批校验通过后为每个新增实例分配执行 ID，随后检查时间和依赖。重复 Seed 不会多建执行，注册失败的批次不会留下孤立的执行记录。

每个任务实例可以保留多条执行记录，同时最多一条未结束。首次执行从等待、Ready、派发到完成沿用同一 ID，实际派发后才占用 Worker 容量。只有自动重试和 Force Rerun 会为已有实例追加执行记录。执行 ID 的分配顺序与实际派发顺序可以不同。

1. 还有待执行或正在运行的尝试时，实例显示当前阶段，例如 WaitTime、WaitDependency、Ready 或 Running。此时 `result_id` 为空，依赖这个实例的条件返回 WAITING，包括显式要求 Failure 的条件。
2. 调度结束后，实例选择历史中优先级最高的终态。同档取最近一次。优先级从高到低为 Success、Cancelled 与 Skipped、Failure 与 Error 与 Overdue 与 Abolished。优先级相同只影响选取结果，依赖判断仍区分具体状态。
3. `best_result` 保留最佳历史结果，`phase` 记录当前调度阶段，`TaskInstance.state` 供下游判断。`TaskExecution.state` 记录本次执行自身的状态。派发前跳过、取消或超期也会关闭已有的执行，保留原 ID。已派发下游的执行证据保持不变。

[行情重跑用例](../services/scheduler/tests/integration/test_valuation_reruns.py) 中，第一次执行成功，第二次重跑失败，第三次自动重试也失败。重跑和重试期间下游一直等待。第三次结束后实例恢复 Success，快照任务使用第一次执行的证据。之后的成功更新只影响后续判断。

## 人工运行与停止

操作员通过逻辑实例键操作 `TaskInstance`。Scheduler 处理操作时，以实例当时的状态决定能否执行。同一帧先处理 Worker 回报，再按提交顺序处理人工操作。Worker 回报仍按 execution ID 定位，迟到的旧回报无法改变新执行。

例如，银行对账的第 1 次执行失败，操作员同时取消对账任务。失败回报会先关闭第 1 次执行并创建第 2 次自动重试。Cancel 随后取消第 2 次执行。两条记录分别为 Failure 和 Cancelled，实例状态为 Cancelled。即使同一帧内 Cancel 先到，结果也相同。

| 操作 | 适用条件 | 效果 |
| --- | --- | --- |
| Mark as Ready | 当前执行处于 WaitTime 或 WaitDependency，包括自动重试 | 将原执行标记为 Ready，跳过依赖和启动时间检查，保留执行 ID、创建时间、尝试序号和已用重试次数 |
| Force Rerun | 任务实例处于任意终态，无需派发历史 | 保留原执行，新建一条执行，忽略依赖和启动时间，直接进入 Ready，恢复完整的自动重试次数 |
| Cancel | 等待、派发中或运行中 | 关闭当前执行并释放已占用的容量，保留历史记录 |

例如，第一次执行失败后，第二次执行原定五分钟后重试。操作员可以在等待期间用 Mark as Ready 提前放行第二次执行。如果五分钟到期后它仍在等上游，也可以直接放行。原定时器不再触发，已用重试次数保持不变。

Force Rerun 适用于 Success、Failure、Error、Overdue、Cancelled、Skipped 和 Abolished。即使没有 Worker 接到过任务，操作员也能在任务进入终态后强制重跑。例如，任务在派发前已超期，强制重跑会保留第一条 Overdue 记录并创建第二条 Ready 执行。

等待自动重试、排队等待 Worker、已派发未确认和运行中都禁止再开一条执行。需要提前替换时，先停止旧执行。当前内存模拟器将 Cancel 视作停止已确认，真实 Worker 的停止握手留待后续阶段。

两种人工运行只对本次执行跳过依赖、最早启动时间和最晚启动时间。执行记录保留人工操作类型，依赖证据为空。Worker 标签、容量、优先级和运行超时照常生效。若本次失败触发自动重试，新的尝试重新检查原时间窗口和依赖。

例如，行情导入允许自动重试 2 次。初次执行和 2 次重试均失败后，每次 Force Rerun 都可以再执行 1 次并最多重试 2 次。连续强制重跑两轮，最多会留下 9 条执行记录，序号从 1 连续增长到 9。

[人工估值集成测试](../services/scheduler/tests/integration/test_manual_valuation.py) 从行情缺失且尚未到点开始，验证提前放行、重复请求被拒绝、停止确认、截止后强制重跑、等待 Worker 恢复、旧回报迟到和最终发布。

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

## 0.0.2 的输入边界

Seeder 每次接收 `as_of_date`、Task Group 模板和运行时键值参数。组模板声明可用的参数键，组内 Task 可以引用。每个 Task 模板单独配置 `business_calendar`，所有日期时间参数均为基于业务日期和该日历的 lclang 表达式。组层不设置默认日历。

各任务组通过自己的 Seeder Task 定义后续生成规则。它依据当日运行实例构造下一次所需业务日期的命令。维护期间可以暂停，Scheduler 重启后再执行。Management 也可指定业务日期直接发起 Seed。0.0.1 的[日历交接用例](../services/scheduler/tests/integration/test_calendar_handoff.py)只验证已解析的时间和命令，表达式求值与生成逻辑在下一阶段实现。
