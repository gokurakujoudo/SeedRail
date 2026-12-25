# SeedRail 0.0.12 本机 Worker 与 Process Wrapper

本阶段可以在 Windows 10 x64 和 Python 3.14 上独立运行真实命令。宿主通过 `LocalWorker` 提交、查询和停止执行。Worker 使用自己的目录和 SQLite 文件，可以与 Scheduler 同机运行。启动[本机通信服务](local-rpc.md)后，Worker 会向 Scheduler 注册、发送心跳并补报结果。当前 Monitor 的接收端是本地回调。

## 如何运行

在仓库根目录用项目虚拟环境安装 `packages/contracts` 和 `services/worker`。两个包同为 0.0.12。Worker 的运行依赖中没有 Scheduler 或 Seeder。

```powershell
.\venv\Scripts\python.exe -m pip install ./packages/contracts ./services/worker
```

以下示例在独立的 Python 宿主内运行。每次启动 Worker 都要指向它自己的持久目录。重复运行示例会查询已经登记的同一笔执行。新一笔执行应由 Scheduler 分配新 ID。

```python
import sys
import time
from datetime import date, timedelta
from pathlib import Path

from seedrail_contracts.task_definitions import InstanceKey
from seedrail_contracts.worker_dispatch import DispatchRequest
from seedrail_worker.local_worker import LocalWorker

order = DispatchRequest(
    source="pricing-book",
    execution_id=41,
    key=InstanceKey("quotes.A", date(2026, 2, 9)),
    version=0,
    attempt=1,
    worker="east",
    argv=(sys.executable, "-c", "print('quotes loaded')"),
    timeout=timedelta(seconds=30),
)
with LocalWorker(Path("east-data"), "east", 2, monitor=print) as worker:
    receipt = worker.submit_request(order)
    while True:
        report = worker.query_execution(order.source, order.execution_id)
        if report and report.finished_at:
            print(report.reason, report.exit_code)
            print((worker.logs / receipt.ticket / "stdout").read_bytes())
            break
        time.sleep(0.1)
```

`LocalWorker` 在宿主存活期间持有目录锁和各个执行的外层 Job。退出上下文会清理本 Worker 名下仍在运行的业务。实际部署时 Worker 和 Scheduler 应由独立进程托管。Scheduler 单独退出不会触发 Worker 清理。

## 从接单到结算

1. [共享请求](../packages/contracts/src/seedrail_contracts/worker_dispatch.py)按来源运行库和执行 ID 去重，携带业务日期、逻辑任务 ID、版本、尝试序号和冻结命令。来源标识由宿主提供，应跨重启稳定。相同身份和请求返回既有进度或结果。变更参数后沿用旧执行 ID 会被拒绝。
2. [Worker](../services/worker/src/seedrail_worker/local_worker.py)检查目的地、故障状态、并发容量，以及该来源的同一逻辑任务是否已有在途执行。满载时拒绝新请求。确认未受理的请求可由上层重新安排。连接中断、结果不明时先查询，不能据此推断命令没有执行。
3. [执行池](../services/worker/src/seedrail_worker/wrapper_pool.py)先提交本地预约，再为该槽位创建独立外层 Job，启动一个 Wrapper。内部入口使用 `lclang.cli` 注册的 `wrap -o ticket ...`。入口只接收本地票据，Worker 已经保存了全部命令参数。票据只能领取一次。
4. [Wrapper](../services/worker/src/seedrail_worker/process_wrapper.py)在启动前检查停止请求与截止时间。当前检查以调用系统创建进程前的 UTC 采样为准。等于截止时间允许启动。人工放行绕过启动窗口，仍按单调时钟执行运行超时。业务命令以参数数组启动。Windows 批处理文件有额外的解释器规则，本版拒绝直接提交 .cmd 和 .bat。
5. 主命令返回后，普通后代仍可能继续写数据。Wrapper 保存主进程退出码，等受管进程全部退出并收完两路日志，才提交一次结果。主命令退出和整树结束的时间是 Wrapper 在本机观测的时刻，检查间隔约为 10 毫秒，系统调度可能延长采样间隔。完成后才允许新尝试占用槽位。
6. Worker 只报告执行事实。Scheduler 负责按最新执行更新实例状态、成功判定、自动重试、换版及事件钩子。已派发的下游保留原证据。事件通知不充当进程停止确认。

| report.reason | 含义和后续 Scheduler 处理 |
| --- | --- |
| 空值 | 仍占槽。started_at 有值表示业务已启动 |
| exit | 按主命令退出码判定。期待码省略、空值或空列表时，及时自然退出均成功。配置非空时仅匹配才成功 |
| expired | 未启动且已过截止时间，记 Overdue |
| cancel | 取消实际阻止启动或终止剩余进程，记 Cancelled |
| supersede | 换版实际停止已派发执行，记 Error，禁止重试 |
| timeout、launch、logs、lost | 分别表示运行超时、启动失败、日志故障、执行宿主丢失。确认后记 Error，按任务配置处理重试 |

操作员面向任务实例。Scheduler 选定具体执行后，向 Worker 发送 `request_stop(order)` 或 `request_stop(order, "supersede")`。调用返回的进度可能仍在运行。停止指令先到时保存终止记录，迟到的派发不能启动。整树自然完成在先时沿用原结果。主进程返回 0 后若仍有后代被取消，结果是 cancel。自动重试和 Force Rerun 使用新执行 ID。对外写入且重复执行存在风险的任务应在配置中关闭自动重试。

## 进程与故障边界

[系统适配代码](../services/worker/src/seedrail_worker/windows_jobs.py)在创建进程时指定 [Windows Job 列表](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute)。每个槽位的外层 Job 由 Worker 独占。Wrapper 在内部再持有一个只包含业务进程树的 Job。两层都采用[最后句柄关闭时终止成员](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)的设置。命令只继承输入输出句柄。单槽异常不会清理其他槽位。

Worker 重启后按持久票据核对原 Job。确认没有活动成员后，未留下完整结果的执行记为 lost。已提交的结果保留。Windows 无法查询进程时，不提前认定已停止。PID 仅用于诊断。通过外部服务代理另行启动的进程可能不属于本 Job，本阶段不保证此类工作的清理，也没有 Linux 进程监管实现。

`worker.sqlite` 包含命令和环境覆盖值，必须限制目录访问权限。默认在 `logs/<ticket>/stdout` 和 `stderr` 保存原始字节，可按字节偏移续读。日志也可能包含业务程序输出的敏感数据。可用 `logs=` 指向单独的日志卷。暂未实现日志轮换或历史压缩。

## 日志故障和人工恢复

- 打开、写入或刷新日志失败时，Wrapper 停止受影响的树，记录 logs。Worker 保持在线，停止接新任务，其他槽位独立处理。SQLite 故障时还会尝试改写预留的单字节标记。若介质完全不可写，最后一次诊断可能无法落盘，须核对原执行。
- `read_health()` 提供容量、占用、可派发数、故障原因和时间。健康回调在单独线程中运行，检测到变化即发布，默认每 5 秒同步完整快照。接收端可按启动代次和代次内序号识别旧消息。回调异常记录在 `monitor_error`，下一周期继续发送。回调应及时返回。
- 操作员清理磁盘后主动调用 `refresh_status()`。日志实际写入、刷新和本地记录更新成功后才开放接单。定时上报、清理磁盘和重启都不会解除已记录的停接。该操作不会重跑失败任务。

## 验收

统一使用 `services/scheduler/tests/run_tests.py`。默认在 Python 临时目录运行源码套件，添加 `-o wheel` 验证安装包。所有业务示例、命令和测试配置由 tests 提供。

- [Worker 突然退出](../services/worker/tests/integration/test_worker_recovery.py)检查持续写入的进程停止、恢复后的执行记录和重复派发。
- [双槽交易日](../services/worker/tests/integration/test_exchange_session.py)检查强制结束一个 Wrapper、另一个任务继续执行、换版前后的容量。
- [独立运行](../services/worker/tests/integration/test_independent_worker.py)只提供 Worker 和共享契约，检查退出码和原始日志。
- [状态与容量](../services/worker/tests/unit/test_local_worker.py)、[双路输出](../services/worker/tests/unit/test_output_streams.py)及[终止竞争](../services/worker/tests/unit/test_stop_races.py)覆盖并发重投、受理前停止、故障注入、人工恢复与时限边界。
