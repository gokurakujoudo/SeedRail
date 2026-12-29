# SeedRail 0.0.14 · 从任务模板到 Scheduler

已有运行中的 Scheduler 服务时，使用 [seedrail-seeder submit](local-rpc.md) 显式提交导出的文件。文件和 HTTP 提交使用相同的严格校验。下文保留进程内导入示例。

一次 Seed 只展开一个组在一个业务日期的任务。手工和自动接续由 [Management](#seeder-任务管理) 直接提交。离线导出路径将已求值的定义写入 UTF-8 JSON。持有 Scheduler 的宿主选定文件并显式导入。预览、导出和导入分别有独立的成功条件。

## 安装

在已创建的项目 venv 中按角色选择命令。两者可以装在同一台 Windows 主机，也可以各用独立环境。

```powershell
.\venv\Scripts\python.exe -m pip install ./packages/contracts ./services/seeder
.\venv\Scripts\python.exe -m pip install ./packages/contracts ./services/scheduler
```

Seeder 需要 Python 3.14 和 lclang 1.1.4。Scheduler 的命令行入口也依赖 lclang 1.1.4，运行时不重新求值模板。开发环境和测试命令见[调度说明](scheduler-runtime.md)。

## 配置一个行情组

每个 `.lclcfg` 文件表示一个 Task Group Template。在配置仓库创建 `pricing.lclcfg`。下面的组定义两个任务。一个导入当日行情，另一个构造下个工作日的 Seeder 命令。示例中的业务程序由现场提供，调度模拟器不会启动它。

```text
__LCL_VERSION__: 1
task_group_template_id: "pricing"
identity_parameters: ["portfolio"]

parameters.portfolio.display_title: "投资组合"
parameters.portfolio.type: "str"
parameters.source.display_title: "行情源"
parameters.source.type: "str"
parameters.source.default: "exchange"

tasks.prices.argv: ["import", source, portfolio, f"{as_of_date}"]
tasks.prices.not_before: at_time(as_of_date, "09:00+08:00")
tasks.prices.deadline: at_time(as_of_date, "10:00+08:00")
tasks.prices.timeout: duration(minutes=10)
tasks.prices.retries: 2
tasks.prices.retry_delay: duration(seconds=30)
tasks.prices.expected_exit_codes: [0, 2]

seeder.business_calendar: calendars.ALL_WEEKDAYS
seeder.not_before: at_time(as_of_date, "18:00+08:00")
seeder.argv: seed_next(next_seeder_date)
```

顶层 `enabled` 默认为 `True`。将它设为布尔常量 `False` 后，Seeder 的 `seed` 命令检查组头，报告该组已禁用并以 0 退出。文件须能解析，但无需解析引用、提供组参数或求值任务。此时不会写出 Seed，原有同名文件保持不变。不要把旧文件当成本次产物。已有任务和下游记录不会改变。只暂停某一天的接续时，取消该日的 Seeder 任务实例即可。

`task_group_template_id` 是全库唯一的常量。首次导入省略它时沿用原文件名的主干，后续支线、主线和预览使用入库时确定的名字。`identity_parameters` 按顺序声明哪些参数区分编排。用 LCL 字面量表示每个身份值，例如 `pricing("A")`。没有身份参数时为 `pricing()`。同样显示为 1 的文本、整数、浮点数分别生成 `pricing("1")`、`pricing(1)`、`pricing(1.0)`。

每个启用的组至少有一项普通任务和唯一的 `seeder`。普通任务必须定义 `argv`。模板顶层不能读取 `as_of_date`、`business_calendar` 或 `next_seeder_date`。可定义函数 `previous: (cal, d) -> cal.prev_bd(d)`，在任务字段中传入日历和业务日。影响 Seeder 日历的参数都要列入身份列表，间接引用和条件分支也会检查。

一次登记中，系统以 Seeder 的身份参数和业务日期求出组日历。普通任务读取 `seeder.business_calendar` 时复用这个结果。通过别名或函数间接读取运行参数也不能改变日历。手工登记页面保留数值参数默认值的原始精度。已禁用的激活版本在列表中标为“模板已禁用”，不能手工登记。自动接续写入跳过记录前会复核父执行和激活版本。

只登记普通任务且从未建立接续时，Seeder 页显示“未建立接续”。从正式任务跳转到 Seeder 页，会按原运行库、业务日、组、模板版本和登记标识查找那一次记录。没有匹配记录时，页面不会改选另一条参数相同的记录。离线导入没有对应的管理端登记历史，可以从实例原值预填新的手工登记表。

| 参数声明 | 含义 |
| --- | --- |
| `parameters.<name>.display_title` | 可选的非空显示名，省略时使用参数名。改名不改变参数键或执行定义。 |
| `parameters.<name>.type` | 必填。每个参数单独指定 `"str"`、`"bool"`、`"int"` 或 `"float"`。 |
| `parameters.<name>.default` | 可选，类型须匹配。省略时运行请求必须提供值。允许 `0`、`False` 或空字符串作为相应类型的默认值。 |

参数名 `default` 为保留字。禁止设置公共类型或公共默认值。固定命令可以完全省略参数声明。表达式直接使用参数名，例如 `source` 和 `portfolio`，运行时传值优先于各自的默认值。

任务 ID 由组 ID 和名称组成，例如 `pricing("A").prices` 和 `pricing("A").seeder`。逻辑键为 `(task_instance_id, as_of_date)`。切换 portfolio 会创建独立编排。在同一业务日把 source 改成 backup，仍指向同一个任务。定义有变化时按[换版规则](historical-seeds.md)处理，已有接续保留自己的参数。

- 命令行用 `-o parameters.<name> VALUE` 传参。对同一键传值多次时，lclang 采用最后一个值。值优先解析为 JSON 标量，普通文本保持字符串。数字形态的字符串需保留 JSON 双引号。不要把凭据直接写入参数，它们会出现在 Seed 文件中。
- 普通任务直接在表达式中引用日历。使用 LCL 原生对象，例如 `calendars.ALL_WEEKDAYS`（周一至周五）、`calendars.ALL_DAYS`（每天）或 `calendars.ALL_WEEKDAYS.minus(calendars.MONDAYS)`（周二至周五）。表达式不要加引号。休市日可以作为请求日期，具体取哪一天由表达式确定。
- [配置编辑器](config-editor.md)只接受原生日历和衍生表达式。独立 CLI 还支持具名日期表，例如 `calendar_tables: {"bonds":{"2026-12-17":"BusinessDay","2026-12-18":"Holiday"}}`，任务中用 `calendar_book["bonds"]` 引用。日期表每天都要标明类型，缺失或越界会报错。旧版的日期表字段 `calendars` 会遮住 LCL 同名命名空间，请将它改为 `calendar_tables`。旧模板中的 `"weekdays"`、`"all_days"` 分别改成不带引号的 `calendars.ALL_WEEKDAYS`、`calendars.ALL_DAYS`。
- `at_time` 合并日期和带偏移的时刻，导出统一使用 UTC。`duration` 接受 timedelta 的参数。任务字段还支持 `initial_state`、`tags`、`priority`、`env` 和 `cwd`。默认初态为 Initialized，可指定 Paused。省略、None 或空列表形式的期待退出码都会显示为 `null`，允许任意及时正常退出。
- 本组用 `tasks.任务名`，跨组用 `groups.组名(身份值).任务名`。有空格或连字符时可写 `groups["market-close"](portfolio).prices`。用 `&` 表示全部满足，`|` 表示任一满足。以下估值任务等候本组持仓和上一行情工作日的价格。

```text
quotes: groups.pricing(portfolio)
tasks.valuation.depends: ( \
    tasks.positions \
    & quotes.prices( \
        as_of_date=quotes.seeder.business_calendar.prev_bd(as_of_date), \
        required=status.Success \
    ) \
)
```

省略 `required` 时接受自然成功、人工成功或跳过。`status.Success` 匹配前两种，精确条件为 `status.Success.Natural` 和 `status.Success.Manual`。`status.Failure` 包括 `.ExitCode`、`.Error`、`.Overdue` 和 `.Abolished`。`status.Cancelled`、`status.Skipped` 单列，Interrupted 等待业务结论。`required=[status.Success, status.Skipped]` 与默认条件等价。单项同时匹配父子状态只算一次。

`at_least(2, tasks.a, tasks.b, tasks.c)` 在两项满足时放行，`exactly(2, tasks.a, tasks.b, tasks.c)` 等三项结果确定后判断。不同条件碰巧指向同一业务日同一实例时分别计数，派发证据保留声明顺序。

省略日期即同一业务日。按本组或指定日历推算，可把示例中的 `quotes.seeder.business_calendar` 换成 `seeder.business_calendar` 或 `calendars.ALL_WEEKDAYS`。引用其他组的日历需要 Management，预览会展示使用的激活版本与日期。只有身份值参与上游日历求值。离线 CLI 可以算出完整键时仍可导出，需要读取上游激活日历时保留原输出文件并提示改用 Management。Scheduler 只读取已经确定的依赖键。

模拟遇到不可用的上游日历时，仍会检查可以独立求值的条件和同组依赖。例如函数返回“取价完成且昨日行情已发布”，昨日行情日期算不出来时，仍会检查取价任务有没有反过来等待当前任务。只有日历缺失允许按配置 PR 流程说明并跳过。已知的环、错误的状态选择和无效的任务引用参数仍须修正。

例如上游激活版把 `pricing().close` 改为 `pricing("UK").close` 后，旧模板中的 `groups.pricing().close` 仍指向原键。编辑器会核对可见激活版的身份列表，外组依赖在模拟中列出供核实。若日期表达式要读取该组日历，参数的数量与类型必须匹配激活版，求不出日期时整批拒绝。

## 三个日历如何配合

[完整的 group_1 示例](../services/seeder/tests/scenarios/group_1.lclcfg)中，X 为周一至周五，Y 为周二至周五，Z 为周五。三个日历都由具体任务引用。Seeder 为每个任务绑定本次业务日期，在导出时算出时间和跳过条件。Scheduler 读取已经算好的值。

- `seeder` 用 X 的 `next_bd` 选择下一批业务日期。12 月 18 日周五的命令请求 12 月 21 日周一的 Seed。手工指定日期仍可补 Seed 休市日。
- A 用 Y 的 `next_bd` 计算启动窗口。周五和周一两批 A 都在 12 月 22 日周二 09:00（UTC+8）开放，命令各自收到原业务日期。
- B 用 `tasks.B.skip_when: calendar_z.this_or_next_bd(as_of_date) != as_of_date` 跳过 Z 休市日。周五正常执行，周一在登记时跳过。若只允许当日启动，还要像示例一样配置 `deadline`。

`skip_when` 默认为 `False`，必须求值为布尔值。为 `True` 时，仍完整校验任务、命令和依赖图。Scheduler 激活该版本时创建首次执行并当帧记为 `Skipped`，优先于 `Paused`，不占 Worker 槽位。省略 `required` 的下游接受此结果，显式要求 `Success` 的下游仍等待。人工 Force Rerun 跳过该条件，只运行一次，不自动重试。重新导入同一定义不会重复跳过。

## Seeder 任务管理

1. 由持有 `task_group_config_approval` 的用户进入 **配置 → 模板文件 → 生效主线**，激活已导入的 main v1。作者提交 PR 时默认选择合并后立即激活新版本，取消勾选则保留原激活版本。初始未发布、已停用或 `enabled: False` 的模板不能手工 Seed。
2. 持有 `task_execute` 的用户点 **手工 Seed**，选择模板、日期和参数。单日默认全选，允许只选 Seeder 或任意普通任务。日期段只补普通任务。**指定日期重跑** 传入编排标识 `series` 和历史记录 `origin`，服务端从该记录读取全部参数。改变行情源等运行参数请走手工 Seed。各次登记单独保存参数，页面按身份归组。
3. 以周五为例，Seeder 按 `business_calendar.next_bd(as_of_date)` 算出下周一，绑定为 `next_seeder_date`。命令只能写 `seed_next(next_seeder_date)`。必填的 `not_before` 使用带偏移的时间，按当地日期最多提前 30 天。接续命令由平台提供，固定以 0 为成功，不允许替换工作目录或环境。
4. Worker 执行接续命令时，凭仅限该实例和目标日的授权请求本机 Management。服务重新读取当前激活版本，用已确定的参数求值并向 Scheduler 提交。模板未激活或已禁用时，命令退出码为 3，Scheduler 将本次执行记为 Skipped，历史说明原因。其他业务程序的退出码 3 仍按各自策略处理。
5. 仅当同一 `task_group_id + as_of_date` 已有 Seeder 且手工选择生成接续时需要确认。确认后旧活动执行取消，已派发时先等停止回报，再创建新版本。自动接续保留已有 Seeder 并记录原因，仍然登记当日普通任务。补上周五不会取消未来周二的 Seeder，需要取消时从该日记录打开任务实例单独操作。
6. `task_execute` 和全局 `audit` 可查看历史。编排状态取业务日期最晚的接续，同日取最新版本。等待时间、依赖、重试及执行中显示激活，Paused 显示已暂停，终态无后继显示断链。仅补普通任务和登记被拒的请求不改变接续。同组同日的 Seeder 即使还在等其他任务完成换版，也已占用该日期。此时新的人工登记不能覆盖它，待换版完成后再刷新确认。自动接续仍会登记普通任务。登记和执行结果分别展示。网络回执丢失后，服务按原请求 ID 查询，不盲目重发。

本机部署需在 Management 所用的 Python 环境安装 Seeder，Worker 能访问该解释器和回环端口。管理页通过 `GET /v1/seeders` 读取编排、`GET /v1/seeders/fields` 读取参数声明，写入使用 `POST /v1/config/publish` 或 `POST /v1/seeders/run`。运行请求包含 `template`、激活版本标识 `version`、`day`、`parameters`、可选 `expressions`、`include` 和 `request_id`。收到 confirm 时，核对目标后以同一请求附上 `confirmation`。Worker 通过 `POST /v1/seeders/advance` 提交目标业务日 `day` 与当前执行 ID `execution`。`execution` 必须为正整数，由 Scheduler 在每次派发时填写 `SEEDRAIL_PARENT_EXECUTION`。自动重试或强制重跑会分配新 ID，上一轮的迟到请求将被拒绝。手工修改优先级产生新版本时，仍使用最初登记的接续授权，并核对当前有效版本与执行 ID。

## 预览与导出

Seeder 通过 `lclang.cli` 注册 `seed` 子命令。显式传入业务日 `--as-of YYYYMMDD`（简写 `-a`），用 `-o`（`--override`）指定模板、参数和输出文件。请在文件所在目录调用已安装的命令。以下示例假设项目 venv 已激活。

```powershell
seedrail-seeder seed --as-of 20261218 -o template pricing.lclcfg -o parameters.portfolio A
seedrail-seeder seed --as-of 20261218 -o template pricing.lclcfg -o parameters.portfolio A -o output friday.json
```

不指定输出或加 `--dryrun` 时只预览 JSON。加入 `-o parameters.source backup` 可切换行情源。导出时先写同目录临时文件，关闭后再替换目标。目标父目录需要存在。错误返回非零退出码。成功只表示文件交付完成。输出中的 `seed_id` 用于追溯，重复导入时仍会重新比较定义。

若使用之前的开发版，请按新语法更新模板，再生成 Seed 文件。

离线导出的 JSON 用于显式导入，不含自动接续所需的授权。要启动自动接续，请从管理页发起首次 Seed。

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

依赖关系调整应在没有任务运行的维护窗口完成，从尚未 Seed 的新业务日生效。历史业务日期保留原依赖。命令纠错和旧文件重放遵循[版本切换和停止规则](task-template-seeder-design.md)。

完整回放见[跨日导入](../services/scheduler/tests/integration/test_seed_handoff.py)、[跨版本废弃](../services/scheduler/tests/integration/test_version_history.py)及[等待停止与重放](../services/scheduler/tests/unit/runtime/test_version_switch.py)。
