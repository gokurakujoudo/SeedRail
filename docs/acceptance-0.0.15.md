# SeedRail 0.0.15 · 开发与验收记录

**从 0.0.14 合入主线时的行为开始验证。** 本文记录开发分支的实际结果。发布以主线审核为准。[分阶段计划](airflow-comparison/development-plan.md)列出各阶段范围和依赖，[编号对照](airflow-comparison/plan-coverage.md)列出保留与撤销项。各阶段从 `dev` 分支出发，完成开发、两轮自审和独立复核后再压缩合入。全部完成后，由 `dev` 向 `main` 提审。

## 测试提速

[Seeder 计时与复测](seeder-timing.md)保留原慢项名单、进程启动和导入耗时、LCL 解析、构造校验和求值次数。日常单元和集成只替换指定测试的进程边界，模拟调度时刻。部署、服务重启和操作系统进程终止分别使用真实边界。性能对照在增加下面的场景前完成。

## S0　版本、数据与原界面

| 对照点 | 已知能力和限制 |
| --- | --- |
| 初次规划的主线 `86bc6a6`，0.0.13 | 原比较保留自己的源码快照。旧版格式 5 不能由当前服务打开，不在旧库上做升级试验 |
| 设计参考 `5153835`，0.0.14 开发中 | 已有首派复盘，后续 `34aae25` 补上异常退出后首次读取 SQLite 的恢复。以合入主线的实际版本复核 |
| 目标起点 `2a82ff3`，0.0.14 | [同版验收](acceptance-0.0.14.md)。本机 Windows，Python 3.14。Scheduler 运行库应用标识 1397902412，格式 6。支持历史执行、首次派发和当前判断，仍需手动选择原执行 |
| S0 开发版 0.0.15 | 五个包、四个服务入口、本机工具、检查记录、网页和协议声明用同版号。保留历史检查记录中的旧版本号。S0 不新增业务入口或改变库格式。先前已登记但尚未派发的执行看不到首派证据，不能用后来满足的条件补写 |

### 对照一　从成功的周一找出第一次失败

[十日收盘](../services/scheduler/tests/scenarios/historical_close.py)使用测试自有的行情、净值模板和模拟时钟，在 2026 年 12 月 7 日至 16 日之间运行。周六和周日没有派发，八个工作日共 160 个实例，161 次执行，脚本主动调用 `step_frame` 435 次。这里的帧是调度器按时刻处理一批事件的步骤。运行库还记录输入和时钟，末次修订号与这个次数不同。重新打开数据库后，159 个实例成功，1 个失败。逐次看有 159 次成功和 2 次失败。

- 11 日周五的主行情失败，选源任务使用备用行情的成功证据。周一的接续分别引用周五的行情发布和净值发布。
- 14 日周一的 UK 持仓获取第一次返回 2。首次结束后 5 分钟派发第二次，第二次成功。重试产生新执行号，同一任务版本保留两条记录。业务时间由测试推进，未实际等五分钟，也没有用这个例子验证净值计算。
- [浏览器演练](../web/tests/browser_history_baseline.mjs)用全局审计账号 `observer`，可见全部目录。先进入已加载的组视图，未预选日期、任务或执行。计时从第一次点击到第一次失败和退出码可见的渲染帧。悬停提示、登录、初次装载及之后查看派发依据均单列在计时范围之外。脚本预先知道目标，不能据此推断真实用户找到错误所需的时间。

**一次实测。** 浏览器版本 159.0.4402.78，视口 1440 × 900。测试库摘要 `ce0625dcd449`，修订 786，日期范围 12 月 7 日至 16 日。打开[组视图](acceptance-0.0.15/grid.png)，`custody_positions` 的周一格子是绿色的。点格子、查看实例详情、选中[第一次失败](acceptance-0.0.15/runs.png)共 3 次点击，错选 0 次，耗时 265.8 毫秒。

| 入口 | 服务请求与实测结果 |
| --- | --- |
| 格子与详情 | 计时期间发起 7 次同源请求。Grid 的 `current`、`history`、`plan` 各一次，`instances/detail` 和 `executions` 各一次，日志两次。这里只计发起，不表示能读到日志。未观察到定时回调同步发起的请求 |
| [复盘本次派发](acceptance-0.0.15/dispatch.png) | `GET /v1/executions/105/dispatch?mode=dispatch`。12 月 14 日 07:20:00 UTC，派发帧 502，v0 第一次执行，退出码 2，无依赖 |
| [当前判定](acceptance-0.0.15/current.png) | `GET /v1/executions/121/dispatch?mode=current`。当前是 07:25:20 UTC 派发的 v0 第二次执行，退出码 0。没有历史帧号。两次均未设置截止。关闭后仍选中 105 |

上表仅列关键请求参数。库标识和授权标记不公开。首次派发确有记录且条件数为零，才能说“本次派发无依赖”。[尚未派发](../services/scheduler/tests/unit/rpc/test_dispatch_queries.py)和[当时未记录](../web/tests/grid/dispatch_trace.test.tsx)要分别说明原因。

### 对照二　周一的报告在等谁

[独立测试配置](../services/seeder/tests/scenarios/daily_reports.lclcfg)把组合 `portfolio` 声明为身份参数。输入程序路径不会改变组合身份。发布任务明确要求周一 2 月 9 日的 UK 行情和周五 2 月 6 日的 UK 持仓都成功。两条条件由配置中的 `&` 连接。[四个用例](../services/scheduler/tests/integration/test_daily_reports.py)分别核实以下结果。

- 两个上游各做一次反例。错误日期的同名任务成功不算，缺项继续等。补入正确日期但跳过时仍未放行，跳过不占用 Worker。强制重跑取得新执行号，成功后放行，记录这次实际采用的上游证据，结束后没有未释放预约。
- 受控 Python 子进程明确退出 2，调度器记录自然失败。人工确认沿用原执行号，保留原退出码和失败，发布证据标明一次人工修正。示例发布命令只打印参数。
- 换成 US 组合试算 10 日周二，得到周二行情和周一持仓。日历只区分工作日和周末，不猜应当另有哪一天。沿用手写或复制已有配置的方式。

[跨日换版](../services/management/tests/unit/seeding/test_historical_seeds.py)的 `test_wait_for_entire_window` 另用定价任务。周五已派发，分成未收到启动回报和已收到两种情形，周一仍未登记。旧确认失效时拒绝提交。重新核对后整批待停，周五的执行 ID 1 及预约保留到重开运行库。停妥回报解除预约后，周五采用 v1，周一新增 v0。这是对已有后端的回归，S4 再验按日核对的交互。

### 对照三　同一个任务的五种身份

[交接与撤权](../services/management/tests/unit/monitor/test_handoff_access.py)用独立的运行库、授权库和 Worker 日志，目标为基金目录下 UK 的 2 月 6 日行情 v0、执行 ID 1。测试写入固定内容，读取和被拒绝的请求前后逐字节比较文件，核对调度修订、活动执行号、唯一预约和停止原因。

| 身份 | 任务和执行 | 首派与正式日志 | 业务操作 |
| --- | --- | --- | --- |
| 仅任务查看 | 受限摘要，不发最新执行号。按号读取返回 404 | 首派 404，日志 403 | 拒绝 |
| 任务执行 | 当前执行和定义 | 可读 | 返回可取消资格，不实际发取消 |
| 仅配置审批 | 可查配置，拒绝任务与执行 | 拒绝 | 拒绝 |
| 仅全局审计 | 可查任务、执行、配置及审计 | 可读 | 只读，拒绝取消 |
| 内建管理员 | 已经网页登录，仍无业务读取权 | 拒绝 | 拒绝 |

先通过父目录取得执行权。等 Worker 读出字节后、管理端应答前，撤掉父级执行，仅留 UK 查看。本次响应返回 `403 grants_changed`，不含日志字节。再次读取同样被拒，仍可见受限摘要。只保留审批后摘要也不可见。这里验证了服务端拒绝，浏览器如何清除旧数据和丢弃迟到结果由 S1 验证。

### 对照四　配置检查与补登记

下表来自[配置与补登记演练](../web/tests/browser_form_evidence.mjs)，每条选定的 POST 均返回 200。请求路径省略共同的 `/v1/`。前 3 行共用测试配置库，根目录的 `research` 与 `editor` 均可编辑和审批。最后一行另用 `alice` 的测试运行库，具有任务执行、临时执行、审计和审批权。

| 操作与画面 | 读到的依据 | 当前行为 |
| --- | --- | --- |
| [配置支线检查并预览](acceptance-0.0.15/draft.png) | `config/check` 和 `config/preview`，1280 × 720 | `pricing("A")`，2026 年 2 月 9 日，两项模拟任务。支线标识摘要 `f76352411072`，提交时另核对内容标记 |
| [正式检查](acceptance-0.0.15/formal.png) | `config/submit_review` 和 `config/review`，配置评审 1、第 1 轮、第 1 次检查，检查器 0.0.15 | 对照主线 1。主线默认行情来源 `exchange`，支线改成 `backup`。两边各两项任务，检查通过 |
| [个人试跑](acceptance-0.0.15/trial.png) | `config/simulate_review`，同一评审轮次，返回试跑标记 | 改用 2 月 27 日和按日期生成的组合 `UK-2026-02-27`，仍可对照来源。这次试跑不能替代正式检查 |
| [预览补登记](acceptance-0.0.15/range.png) | 两次调用 `seeders/history`，1360 × 900。库摘要 `e2332bf605bc`，版本标识摘要 `ba1f36bd5fe7` | 选 UK 价格任务，排除接续。5、6、9 日三项待决定。先全部保留，再只勾 6 日换版。提交沿用原请求号、版本和确认内容 |

界面试算说明调度器会如何解释给定的配置。检查通过不保证业务程序能访问行情源，也不能据此宣布实际数据正确。

### S0 复核与交付

第一次运行整套网页组件测试时，切账号的延迟预览用例在目录可用之前就提交表单，因而没有发出预览请求。现在等可选目录出现后再提交，只拦住预览 POST。单独复查 7 项和全套 433 项均通过。独立复核还将待停情景拆成派发与启动两种，增加原始结果、分段修订与授权标记、截止字段和[拒绝格式 5 时保留源文件](../services/scheduler/tests/unit/store/test_runtime_schema.py)的断言。后一项使用自制的旧版库头和一张测试表，不代表做过旧库迁移。

| 套件 | 结果 |
| --- | --- |
| Python 单元 | 640 项通过。8599 条语句和 2826 个分支全部覆盖 |
| 日常集成与质量 | 55 项集成、367 项质量检查通过。Pyright 零错误、零警告，Ruff 格式与规则通过 |
| Web | 57 个文件中 433 项通过。语句 98.61%，分支 95.94%，函数 98.32%，行 99.49%。4 项真实浏览器演练通过。整套复测找首次失败耗时 308.8 毫秒，仍为 3 次点击、0 次错选、7 次请求 |
| 安装 | 四个角色分别安装和整机安装通过，依赖检查无缺失。同版副本恢复三个服务，原始派发输入、标准输出和错误流均可核对 |

以上套件分别在临时目录运行并核实清理。31 项恢复回归在前置测试优化阶段通过，S0 的新版本另以完整安装演练验证恢复。未测生产规模、跨版本迁移或多机部署。构建工具提示主脚本压缩前超过 500 kB，本阶段未改打包方式。回退本阶段时使用前一版完整环境，不覆盖已生成的运行库和日志。

## 按角色安装

在新的 Windows 工作目录中用 Python 3.14 虚拟环境构建。管理端的 Web 静态文件随 wheel 安装。不要混装不同版本或将演练目录指向业务运行库。正常重启保留同版数据库、日志与 Worker 目录。

```powershell
.\venv\Scripts\python.exe -IB web/build_monitor.py -o all_roles -o output C:/SeedRail/dist-0.0.15
```

在目标机器新建虚拟环境。只需对应角色时选择单个包。如需配置模拟，安装带 `config` 的管理端。

```powershell
C:/SeedRail/0.0.15/venv/Scripts/python.exe -m pip install --no-index --find-links C:/SeedRail/dist-0.0.15 seedrail-scheduler seedrail-worker 'seedrail-management[config]' seedrail-seeder
C:/SeedRail/0.0.15/venv/Scripts/python.exe -m pip check
```

## 如何重放 S0

在仓库根目录运行。测试入口在临时目录中组装独立的源码、配置和运行库。每次结束确认目录清理。前端构建使用 Node 和 npm。负载压力测试仅在 main 上按需手动运行。

```powershell
$runner = 'services/scheduler/tests/run_tests.py'
.\venv\Scripts\python.exe -IB $runner -o suite integration -o match 'replay_ten_days or test_daily_reports'
.\venv\Scripts\python.exe -IB $runner -o suite unit -o match 'test_handoff_access or test_wait_for_entire_window'
.\venv\Scripts\python.exe -IB $runner -o suite web -o match 'browse_history or research_portfolios or reconcile_holdings'
```

网页演练输出 `Grid history` 和 `Form history` 记录。对运行库与版本使用短摘要，仅用于本次核对。另设环境变量 `SEEDRAIL_GRID_SCREENSHOTS=1` 可输出截取测试区域的 PNG 编码。不保存授权头、完整请求、日志或真实账号数据。
