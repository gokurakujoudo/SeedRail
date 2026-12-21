# SeedRail 0.0.2 · 从任务模板到 Scheduler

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
task_group_id: "pricing"
task_instance_id_template: f"{task_group_id}.{task_id}.{portfolio}"

parameters.portfolio.display_title: "投资组合"
parameters.portfolio.type: "str"
parameters.source.display_title: "行情源"
parameters.source.type: "str"
parameters.source.default: "exchange"

tasks.prices.business_calendar: "weekdays"
tasks.prices.argv: ["import", source, portfolio, f"{as_of_date}"]
tasks.prices.not_before: at_time(as_of_date, "09:00+08:00")
tasks.prices.deadline: at_time(as_of_date, "10:00+08:00")
tasks.prices.timeout: duration(minutes=10)
tasks.prices.retries: 2
tasks.prices.retry_delay: duration(seconds=30)
tasks.prices.expected_exit_codes: [0, 2]

tasks.roll.business_calendar: "weekdays"
next_date: business_calendar.next_bd(as_of_date)
tasks.roll.argv: seed_next(next_date, f"prices-{next_date}.json")
tasks.roll.expected_exit_codes: [0]
```

Seeder 从 `tasks.<name>.<field>` 自动发现任务，示例中的 `task_id` 分别为 `prices` 和 `roll`。每个任务都要声明自己的 `business_calendar` 和 `argv`。组级辅助表达式（如 `next_date`）仍可供任务使用。不要另写 `tasks` 数组或 `parameters` 字典。

| 参数声明 | 含义 |
| --- | --- |
| `parameters.<name>.display_title` | 可选的非空显示名，省略时使用参数名。改名不改变参数键或执行定义。 |
| `parameters.<name>.type` | 必填。每个参数单独指定 `"str"`、`"bool"`、`"int"` 或 `"float"`。 |
| `parameters.<name>.default` | 可选，类型须匹配。省略时运行请求必须提供值。允许 `0`、`False` 或空字符串作为相应类型的默认值。 |

保留 `parameters.default`，禁止设置公共类型或公共默认值。固定命令可以完全省略参数声明。表达式直接使用参数名，例如 `source` 和 `portfolio`，运行时传值优先于各自的默认值。

`task_instance_id_template` 决定哪些键值参与 ID。切换 portfolio 会产生不同逻辑任务。同一日期把 source 从 exchange 改为 backup 会改变命令，产生新版本。组内 Seeder Task 也携带有效参数，因此它的命令可能随之换版。未引用的参数变化不会单独触发换版。

- 命令行重复使用 `--param NAME=VALUE`，每个键只能出现一次。值优先解析为 JSON 标量，普通文本保持字符串。数字形态的字符串需保留 JSON 双引号。不要把凭据直接写入参数，它们会出现在 Seed 文件中。
- 每个任务声明 `business_calendar`。内置 `weekdays` 和 `all_days`，可通过 `calendars` 字典提供具名日期表，例如 `{"bonds":{"2026-12-17":"BusinessDay","2026-12-18":"Holiday"}}`。日期表范围内每天必须明确标记，越界或缺失时报错。休市日可以作为请求日期，具体取哪一天由表达式确定。
- `at_time` 合并日期和带偏移的时刻，导出统一使用 UTC。`duration` 接受 timedelta 的参数。任务字段还支持 `initial_state`、`tags`、`priority`、`env` 和 `cwd`。默认初态为 Initialized，可指定 Paused。省略、None 或空列表形式的期待退出码都会显示为 `null`，允许任意及时正常退出。
- `depends` 叶节点指定 `task_instance_id`、`as_of_date` 和可选的 `required` 终态。组合节点使用 `rule`、`children`，计数条件再给出 `n`。支持 ALL、ANY、AT_LEAST_N、EXACTLY_N。例如周一估值依赖上个工作日行情，可写为下方表达式。

```text
tasks.valuation.depends: {"task_instance_id":f"pricing.prices.{portfolio}", "as_of_date":business_calendar.prev_bd(as_of_date), "required":"Success"}
```

## 预览与导出

在文件所在目录调用已安装的命令。以下示例假设项目 venv 已激活。

```powershell
seedrail-seeder --template pricing.lclcfg --as-of-date 2026-12-18 --param portfolio=A
seedrail-seeder --template pricing.lclcfg --as-of-date 2026-12-18 --param portfolio=A --output friday.json
```

不指定输出时只向标准输出写 JSON。指定输出时先写同目录临时文件，关闭后再替换目标。目标父目录需要存在。错误返回非零退出码。成功只表示文件交付完成。输出中的 `seed_id` 用于追溯，重复导入时仍会重新比较定义。

周五的 roll 命令带上原模板的绝对路径、参数和周一的业务日期。执行这条命令才会生成周一的文件。模板和输出路径需要在执行端可访问。维护期间可以延后执行，恢复后才运行的任务应留足时间窗口。历史补 Seed 仍使用相同入口。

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

宿主应处理 `frame.stop_requests` 中的执行 ID。只有确认执行已停止，才能提交 `ExecutionSuperseded(execution_id)`。正常结束则按原 Worker 协议报告。宿主从后续帧读取最终回执。Scheduler 只在当前进程内保留状态，另一个进程不能通过读文件改变它。

依赖关系调整应在没有任务运行的维护窗口完成，从尚未 Seed 的新业务日生效。历史业务日期保留原依赖。命令纠错和旧文件重放遵循[跨版本汇总和停止规则](task-template-seeder-design.md)。

完整回放见[跨日导入](../services/scheduler/tests/integration/test_seed_handoff.py)、[跨版本废弃](../services/scheduler/tests/integration/test_version_history.py)及[等待停止与重放](../services/scheduler/tests/unit/runtime/test_version_switch.py)。
