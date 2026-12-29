# SeedRail 0.0.14 · Scheduler 持久化与事件钩子

运行库格式 6 增加[首派候选记录](dispatch-review.md#落库与复现)与[停派控制](recovery-acceptance.md)。0.0.14 使用新建目录。恢复只使用同版同一停机点的运行库，不将旧记录猜测为新快照。

Scheduler 可以在两个调度帧之间停止。用同一版本重新打开同一个 SQLite 文件后，任务、执行 ID、待处理输入、定时器、依赖证据和订阅进度都会恢复。已经提交的派发不会再作为新派发返回。

`StepScheduler` 保留纯内存模式，适合高速模拟。`SQLiteScheduler` 复用它的决策逻辑，在本机持久化。两者都通过 `SchedulerFrame.notifications` 提供有序事件。SQLite 模式还支持按订阅记录确认位置。

## 一次失败触发哪些事件

假设行情导入只接受退出码 0，第一次执行返回 2，还有一次自动重试机会，等待间隔为零，时间与依赖条件都满足。下表展示同一帧里事件的实际顺序。

| 顺序 | 主题 | 执行 ID | 变化或业务含义 |
| --- | --- | --- | --- |
| 1 | `execution.status_changed` | 1 | Running → Failure，保留退出码 2 |
| 2 | `instance.run_failed` | 1 | `run_failed`，本次运行失败。实例尚未进入失败终态 |
| 3 | `execution.created` | 2 | 新执行进入 Initialized |
| 4 | `execution.status_changed` | 2 | Initialized → WaitTime |
| 5 | `instance.status_changed` | 2 | Running → WaitTime，`action` 为 `automatic_retry_started` |
| 6 | `execution.status_changed` | 2 | WaitTime → Ready |
| 7 | `instance.status_changed` | 2 | WaitTime → Ready |

实例订阅者同时选择 `instance.run_failed` 和 `instance.status_changed`，就能读到失败、自动重试和重新就绪。首次创建逻辑任务还会产生 `instance.created`。执行订阅者按执行 ID 跟踪每一步，派发和接收不会额外生成 Ready → Ready。重复完成回报不会产生新事件。

`before`、`after` 描述相应对象的状态。失败通知只记录失败前的状态和本次结果，`after` 为空。`outcome` 和 `exit_code` 属于本次结束的执行，可能与实例最终显示不同。例如周五行情返回 2 且无重试，原始结果为 Failure。业务在外部修复后，人工确认将同一执行和实例都改为 ManuallySucceeded，原始结果及退出码保留。随后强制重跑失败，最新执行和实例都显示 Failure。系统因换版而停止执行会保留其终态，只有实际运行失败才发失败通知。换版期间自然结束的执行照常记录。

### 人工修正与中断如何留痕

人工确认和 Abolish 在同一执行上追加 `corrections`。每项包含操作者、时间、原因和前后状态。两次操作都会发布执行与实例的状态变化。已派发下游的 `inputs` 冻结当时的执行 ID、版本、状态、依赖条件和 `correction_count`，可以定位当时采用的人工确认。重放不会把后来的撤销套到旧派发上。

中断申请只记录停止意图并保留槽位。Worker 确认实际中断后记录 Interrupted，不触发 `instance.run_failed` 或自动重试。级联批次、停止确认和后继执行的分配顺序随输入和帧一起持久化。若 Scheduler 在确认期间重启，先恢复等待中的批次和预约，再对账。整批已生效时，查询原回执即可，不重新分配执行 ID。

## 运行与订阅示例

安装方法见[调度引擎](scheduler-runtime.md)。以下代码在一个临时目录中模拟一次重试，关闭数据库，再从第二个会话读取已提交的事件。实际运行时使用数据目录中的固定路径。

```python
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from seedrail_contracts.task_definitions import InstanceKey, TaskSpec
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished, ExecutionStarted, WorkerSnapshot,
)
from seedrail_scheduler.domain.status_events import HookTopic
from seedrail_scheduler.store.hook_delivery import HookSubscription
from seedrail_scheduler.store.sqlite_scheduler import SQLiteScheduler

at = datetime(2026, 12, 21, 9, tzinfo=UTC)
key = InstanceKey("pricing.A.prices", at.date())
messages = []
monitor = HookSubscription(
    "pricing-monitor", messages.append,
    frozenset({HookTopic.INSTANCE_FAILED_RUN, HookTopic.INSTANCE_CHANGED}),
)
with TemporaryDirectory() as directory:
    path = Path(directory) / "scheduler.db"
    with SQLiteScheduler(path) as scheduler:
        scheduler.post_events(
            at, WorkerSnapshot("market", 1),
            TaskSpec(key, expected_exit_codes=[0], retries=1),
        )
        first = scheduler.step_frame().dispatches[0]
        scheduler.post_events(at, ExecutionStarted(first.execution_id))
        scheduler.step_frame()
        scheduler.hooks.deliver_pending(monitor)
        messages.clear()
        scheduler.post_events(at, ExecutionFinished(first.execution_id, 2))
        scheduler.step_frame()

    with SQLiteScheduler(path) as recovered:
        report = recovered.hooks.deliver_pending(monitor)
        assert report["pricing-monitor"].acknowledged == 3
        for message in messages:
            event = message.event
            print(message.event_id, event.action, event.execution_id, event.after)
        assert not recovered.run_timeline()
        assert recovered.list_pending_dispatches()[0].execution_id == 2
```

### 投递与确认

- 每条 `HookMessage` 带有库内唯一的 `event_id`、提交帧的 `frame_id`、逻辑时刻 `at` 和不可变的 `event`。同一时刻可以有多帧，不能用时间代替事件 ID。
- 宿主显式调用 `deliver_pending`。新订阅从现有历史的第一条匹配事件开始，默认每个订阅一次最多读取 100 条。重启后重新绑定同名处理函数，保留主题集合。更换主题集合需要新名称。
- 回调正常返回后才确认。若回调抛出异常，本次轮询停止该订阅，从返回报告读取失败事件 ID 和原因。其他订阅继续。下次轮询从未确认的事件重投。
- 回调已生效但确认前中断时，恢复后会再次收到同一 ID。订阅方应将本地去重记录与自身业务写入一起提交。跨库汇总时还要区分来源库。
- 调度事务内不执行回调。当前提供同步、本地、主动拉取接口。回调应快速完成，耗时操作交给独立处理器。回调卡住会拖延本轮轮询。不要递归调用投递接口。订阅者需要干预调度时，通过正常事件入口提交后续请求。

### 后续模块怎样使用

Monitor 可以按实例事件更新展示，告警可以按单次失败记录退出码，审计可以保留执行历史。时间窗口、依赖、版本切换、自动重试和 Worker 槽位仍由 Scheduler 在帧内决定。Worker 和通信层按运行库、执行 ID 和派发序号核对命令，事件钩子的投递进度不代替 Worker 的接收确认。

## 一次提交和一次恢复

1. `post_events` 保存输入类型、业务内容、提交顺序和投递时刻，先验证可重新读取再提交。显式导入保存已解析的 Seed，删除原文件不影响重启。
2. `step_frame` 在一个写事务中计算并保存帧、任务版本、依赖、执行、派发和事件。提交后才返回这帧的新派发。写入失败会回滚，并从已提交历史重建内存状态。
3. `advance_clock` 按帧提交，空闲时钟推进也有记录。调用中断后，先核对已提交的派发，再继续处理剩余输入。
4. 重启时依序重放已提交输入、帧边界和空闲时间，逐帧核对决策及下次唤醒时间。重放不调用订阅者，不重发历史命令。历史缺口或帧决策不一致时拒绝继续。
5. `list_pending_dispatches()` 按原帧和帧内顺序返回还没有接收、启动或结束确认的派发。宿主先按原执行 ID 核对。已接收或运行中的记录保存在 `executions`，仍占用槽位。单凭重启或未确认不能判定命令尚未启动。

| 数据表或视图 | 保存内容 |
| --- | --- |
| `runtime_log`、`scheduler_frames` | 恢复所需的输入、帧决定和时钟记录，视图只展示帧 |
| `task_versions`、`dependency_edges` | 按逻辑键和版本保留实例、最新状态、定义、依赖以及未解析的上游键 |
| `task_executions`、`dispatch_intents` | 各次执行的原始结果、修正记录、实际放行证据和等待确认的派发 |
| `hook_events`、`hook_offsets` | 与帧一起提交的通知及各订阅独立确认的位置 |

### 运行边界

每个本机运行库由一个 Scheduler 宿主管理，使用 SQLite WAL 与 FULL 同步模式。每次写调度日志前核对已知修订号，拒绝过期写入。拒绝打开其他应用的数据库和未知版本，不会自动清空数据。数据文件会保留命令参数和环境变量，需限制目录访问权限。

本阶段使用同版全量重放，恢复时间与历史长度有关。暂未提供日志压缩、跨版本迁移、多机协调、网络推送或订阅后台服务。0.0.14 的[本机通信服务](local-rpc.md)使用版本 6 的 Scheduler 运行库。服务以同一事务记录输入和帧，持久化提交回执、派发历史与执行证据。重启后先禁用旧在线快照，再逐台对账。已接单执行不再出现在待派发列表，恢复时仍须查询。

## 验收依据

- [跨帧恢复](../services/scheduler/tests/integration/test_scheduler_recovery.py)逐帧比较内存与 SQLite 的状态、依赖图、历史、派发、时钟和事件。
- [进程中断](../services/scheduler/tests/integration/test_interrupted_frame.py)在事务提交前、提交后以及回调确认前让子进程直接退出。
- [独立投递](../services/scheduler/tests/unit/store/test_hook_delivery.py)验证单订阅失败、确认写入失败、重投、过滤和订阅进度。
- [版本证据](../services/scheduler/tests/unit/store/test_frame_records.py)核对 SQL 历史和已派发下游的证据。
- [状态事件](../services/scheduler/tests/unit/domain/test_status_events.py)对照同帧重试、废弃后重跑、换版时的真实失败。

[Management](management-api.md) 的人工操作回执和临时任务归属随调度帧一同提交。重启后按原操作人和请求 ID 查回执。管理端的个人令牌、预览和审计保存在独立数据库。0.0.14 使用新建的 Scheduler 运行库，不能直接沿用 0.0.13 数据库。
