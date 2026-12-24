# SeedRail 0.0.9 · 从任务模板到 Scheduler

已有运行中的 Scheduler 服务时，使用 [seedrail-seeder submit](local-rpc.md) 显式提交导出的文件。文件和 HTTP 提交使用相同的严格校验。下文保留进程内导入示例。

一次 Seed 只展开一个组在一个业务日期的任务。Seeder 将已求值的定义写入 UTF-8 JSON。持有 Scheduler 的宿主选定文件并显式导入。预览、导出和导入分别有独立的成功条件。

## 安装

在已创建的项目 venv 中按角色选择命令。两者可以装在同一台 Windows 主机，也可以各用独立环境。

```powershell
.\venv\Scripts\python.exe -m pip install ./packages/contracts ./services/seeder
.\venv\Scripts\python.exe -m pip install ./packages/contracts ./services/scheduler
```

Seeder 需要 Python 3.14 和 lclang 1.1.4。Scheduler 无需安装 lclang。开发环境和测试命令见[调度说明](scheduler-runtime.md)。

## 配置一个行情组

每个 `.lclcfg` 文件表示一个 Task Group Template。在配置仓库创建 `pricing.lclcfg`。下面的组定义两个任务。一个导入当日行情，另一个构造下个工作日的 Seeder 命令。示例中的业务程序由现场提供，调度模拟器不会启动它。

```text
__LCL_VERSION__: 1
task_group_template_id: "pricing"
task_group_id_template: f"{task_group_template_id}.{portfolio}"

parameters.portfolio.display_title: "投资组合"
parameters.portfolio.type: "str"
parameters.source.display_title: "行情源"
parameters.source.type: "str"
parameters.source.default: "exchange"

tasks.prices.task_instance_id_template: f"{task_group_id}.{task_id}"
tasks.prices.business_calendar: calendars.ALL_WEEKDAYS
tasks.prices.argv: ["import", source, portfolio, f"{as_of_date}"]
tasks.prices.not_before: at_time(as_of_date, "09:00+08:00")
tasks.prices.deadline: at_time(as_of_date, "10:00+08:00")
tasks.prices.timeout: duration(minutes=10)
tasks.prices.retries: 2
tasks.prices.retry_delay: duration(seconds=30)
tasks.prices.expected_exit_codes: [0, 2]

tasks.next_day_seeder.task_instance_id_template: f"{task_group_id}.{task_id}"
tasks.next_day_seeder.business_calendar: calendars.ALL_WEEKDAYS
next_date: (cal, d) -> cal.next_bd(d)
tasks.next_day_seeder.argv: seed_next(next_date(business_calendar, as_of_date), f"{task_group_id}-{next_date(business_calendar, as_of_date)}.json")
tasks.next_day_seeder.expected_exit_codes: [0]
```

顶层 `enabled` 默认为 `True`。将它设为布尔常量 `False` 后，Seeder 的 `seed` 命令检查组头，报告该组已禁用并以 0 退出。文件须能解析，但无需解析引用、提供组参数或求值任务。此时不会写出 Seed，原有同名文件保持不变。不要把旧文件当成本次产物。已有任务和下游记录不会改变。只暂停某一天的接续时，取消该日的 Seeder 任务实例即可。

组模板必须声明固定的 `task_group_template_id` 和表达式 `task_group_id_template`。Seeder 校验参数后，按组模板标识和参数求值一次，得到 `task_group_id`。本例传入组合 A 后，组模板 ID 为 `pricing`，组 ID 为 `pricing.A`。Seed 文件会保存这两个值。

Seeder 从 `tasks.<name>.<field>` 自动发现任务，示例中的 `task_id` 分别为 `prices` 和 `next_day_seeder`。每个任务都必须声明自己的 `task_instance_id_template`、`business_calendar` 和 `argv`。文件顶层不能设置共用的 `task_instance_id_template`。组级表达式（含 `task_group_id_template`）不能直接读取 `business_calendar` 或 `as_of_date`。组内可以定义函数，在任务字段里传入日历和日期。不要另写 `tasks` 数组或 `parameters` 字典。

| 参数声明 | 含义 |
| --- | --- |
| `parameters.<name>.display_title` | 可选的非空显示名，省略时使用参数名。改名不改变参数键或执行定义。 |
| `parameters.<name>.type` | 必填。每个参数单独指定 `"str"`、`"bool"`、`"int"` 或 `"float"`。 |
| `parameters.<name>.default` | 可选，类型须匹配。省略时运行请求必须提供值。允许 `0`、`False` 或空字符串作为相应类型的默认值。 |

保留 `parameters.default`，禁止设置公共类型或公共默认值。固定命令可以完全省略参数声明。表达式直接使用参数名，例如 `source` 和 `portfolio`，运行时传值优先于各自的默认值。

每个任务的 `tasks.<name>.task_instance_id_template` 独立决定哪些参数参与 ID。即使两个任务使用相同的表达式，也要分别声明。本例生成 `pricing.A.prices` 和 `pricing.A.next_day_seeder`。逻辑键始终是 `(task_instance_id, as_of_date)`。任务 ID 表达式若省略组 ID，Scheduler 不会替它补上前缀。此例切换 portfolio 会产生不同逻辑任务。同一日期把 source 从 exchange 改为 backup 会改变命令，产生新版本。组内 Seeder Task 也携带有效参数，因此它的命令可能随之换版。未引用的参数变化不会单独触发换版。

- 命令行用 `-o parameters.<name> VALUE` 传参。对同一键传值多次时，lclang 采用最后一个值。值优先解析为 JSON 标量，普通文本保持字符串。数字形态的字符串需保留 JSON 双引号。不要把凭据直接写入参数，它们会出现在 Seed 文件中。
- 每个任务声明自己的 `business_calendar`。使用 LCL 原生对象，例如 `calendars.ALL_WEEKDAYS`（周一至周五）、`calendars.ALL_DAYS`（每天）或 `calendars.ALL_WEEKDAYS.minus(calendars.MONDAYS)`（周二至周五）。表达式不要加引号。快照记录求值结果的 `calendar_id`。休市日可以作为请求日期，具体取哪一天由表达式确定。
- [配置编辑器](config-editor.md)只接受原生日历和衍生表达式。独立 CLI 还支持具名日期表，例如 `calendar_tables: {"bonds":{"2026-12-17":"BusinessDay","2026-12-18":"Holiday"}}`，任务中用 `business_calendar: "bonds"` 引用。日期表每天都要标明类型，缺失或越界会报错。旧版的日期表字段 `calendars` 会遮住 LCL 同名命名空间，请将它改为 `calendar_tables`。旧模板中的 `"weekdays"`、`"all_days"` 分别改成不带引号的 `calendars.ALL_WEEKDAYS`、`calendars.ALL_DAYS`。
- `at_time` 合并日期和带偏移的时刻，导出统一使用 UTC。`duration` 接受 timedelta 的参数。任务字段还支持 `initial_state`、`tags`、`priority`、`env` 和 `cwd`。默认初态为 Initialized，可指定 Paused。省略、None 或空列表形式的期待退出码都会显示为 `null`，允许任意及时正常退出。
- `depends` 叶节点指定 `task_instance_id`、`as_of_date` 和可选的 `required` 终态。组合节点使用 `rule`、`children`，计数条件再给出 `n`。支持 ALL、ANY、AT_LEAST_N、EXACTLY_N。例如周一估值依赖上个工作日行情，可写为下方表达式。

```text
tasks.valuation.depends: {"task_instance_id":f"pricing.{portfolio}.prices", "as_of_date":business_calendar.prev_bd(as_of_date), "required":"Success"}
```

## 三个日历如何配合

[完整的 group_1 示例](../services/seeder/tests/scenarios/group_1.lclcfg)中，X 为周一至周五，Y 为周二至周五，Z 为周五。三个日历都由具体任务引用。Seeder 为每个任务绑定本次业务日期和该任务的日历，在导出时算出时间和跳过条件。Scheduler 读取已经算好的值。

- `next_day_seeder` 用 X 的 `next_bd` 选择下一批业务日期。12 月 18 日周五的命令导出 12 月 21 日周一的 Seed。手工指定日期仍可补 Seed 休市日。
- A 用 Y 的 `next_bd` 计算启动窗口。周五和周一两批 A 都在 12 月 22 日周二 09:00（UTC+8）开放，命令各自收到原业务日期。
- B 用 `tasks.B.skip_when: business_calendar.this_or_next_bd(as_of_date) != as_of_date` 跳过 Z 休市日。周五正常执行，周一在登记时跳过。若只允许当日启动，还要像示例一样配置 `deadline`。

`skip_when` 默认为 `False`，必须求值为布尔值。为 `True` 时，仍完整校验任务、命令和依赖图。Scheduler 激活该版本时创建首次执行并当帧记为 `Skipped`，优先于 `Paused`，不占 Worker 槽位。省略 `required` 的下游接受此结果，显式要求 `Success` 的下游仍等待。人工 Force Rerun 和后续重试都不会再检查该条件。重新导入同一定义不会重复跳过。

`seed_next(day, output)` 的第二个参数是下一批 Seed 文件的路径。路径相对于执行该命令的工作目录。文件包含目标业务日期、组标识、参数和每个任务已求值的定义。生成命令、执行命令导出文件、显式提交文件是三步。仅完成导出时 Scheduler 还没有登记新任务。

## 预览与导出

Seeder 通过 `lclang.cli` 注册 `seed` 子命令。显式传入业务日 `--as-of YYYYMMDD`（简写 `-a`），用 `-o`（`--override`）指定模板、参数和输出文件。请在文件所在目录调用已安装的命令。以下示例假设项目 venv 已激活。

```powershell
seedrail-seeder seed --as-of 20261218 -o template pricing.lclcfg -o parameters.portfolio A
seedrail-seeder seed --as-of 20261218 -o template pricing.lclcfg -o parameters.portfolio A -o output friday.json
```

不指定输出或加 `--dryrun` 时只预览 JSON。加入 `-o parameters.source backup` 可切换行情源。导出时先写同目录临时文件，关闭后再替换目标。目标父目录需要存在。错误返回非零退出码。成功只表示文件交付完成。输出中的 `seed_id` 用于追溯，重复导入时仍会重新比较定义。

若使用之前的开发版，请按新语法更新模板，再生成 Seed 文件。

周五的 `next_day_seeder` 命令带上原模板的绝对路径、参数和周一的业务日期。执行这条命令才会生成周一的文件。模板和输出路径需要在执行端可访问。维护期间可以延后执行，恢复后才运行的任务应留足时间窗口。历史补 Seed 仍使用相同入口。

## 显式导入

```python
from datetime import UTC, datetime
from pathlib import Path

from seedrail_scheduler.runtime.scheduler_core import StepScheduler

scheduler = StepScheduler()
at = datetime(2026, 12, 18, 1, tzinfo=UTC)
rejection = scheduler.import_seed(Path("friday.json"), at)
if rejection is not None:
    print(rejection.reason)
else:
    for frame in scheduler.advance_clock(at):
        print(frame.receipts, frame.stop_requests)
```

文件无法读取或结构不合法时立即返回拒绝回执，调度时钟不动。成功入队返回 None，实际登记以帧内的逐键回执为准。文件读取后再改动不会改变已入队的内容。一次导入不会删除文件中没出现的其他任务。

| 回执 | 含义 |
| --- | --- |
| added / unchanged / replaced | 新增 v0、定义不变、已激活新版 |
| waiting_for_stop | 已冻结新版，等同批所有需替换的旧执行结束 |
| queued | 前次换版未完成，轮到时重新比较 |
| rejected | 批内声明冲突、文件错误或候选图成环，未部分注册 |

宿主应处理 `frame.stop_requests` 中的执行 ID。只有确认执行已停止，才能提交 `ExecutionSuperseded(execution_id)`。正常结束则按原 Worker 协议报告。宿主从后续帧读取最终回执。上述 `StepScheduler` 示例只在当前进程中保留状态。需要重启恢复时，请用 [SQLiteScheduler](scheduler-store.md) 显式导入。

依赖关系调整应在没有任务运行的维护窗口完成，从尚未 Seed 的新业务日生效。历史业务日期保留原依赖。命令纠错和旧文件重放遵循[跨版本汇总和停止规则](task-template-seeder-design.md)。

完整回放见[跨日导入](../services/scheduler/tests/integration/test_seed_handoff.py)、[跨版本废弃](../services/scheduler/tests/integration/test_version_history.py)及[等待停止与重放](../services/scheduler/tests/unit/runtime/test_version_switch.py)。
