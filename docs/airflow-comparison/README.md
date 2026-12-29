# Airflow 与 SeedRail 功能、界面和实现对照

**当前实施范围**　[分阶段开发计划](development-plan.md) · [浏览阶段与验收](development-plan.html) · [112 项去向](plan-coverage.md)。下文保留最初比较及优先级，已取消或收窄的内容按现行计划执行。

**两者最大的差别是怎样认定“一次工作”。** Airflow 把一组任务组织成工作流，按一次工作流运行管理进度、并发和结果。SeedRail 先确定“哪项任务、哪个业务日”，再记录这项任务有哪些定义版本、每版执行过几次、放行时采用了哪份上游结果。这解释了为什么两边都有依赖图、Grid、暂停和重跑，操作结果却经常不同。

[打开交互对照](comparison.html) · [共有功能 108 项](shared.md) · [Airflow 特有 78 项](airflow-only.md) · [SeedRail 特有 55 项](seedrail-only.md) · [源码、接口与扩展索引](sources.html)

[借鉴建议与优先级](recommendations.md) · [P0 三项设计与已确认的七项决策](p0-design.md) · [P1 七项设计](p1-design.md) · [体验 P1 原型](p1.html) · [P1 已确认决策](p1.html#choices) · [P2 保留的三组设计](p2-design.md) · [P2 原型](p2.html) · [P2 取舍记录](p2.html#choices)

交互版可用浏览器直接打开，按模块和分类筛选，按编号、状态名或文件名搜索，展开每项依据，导出当前筛选结果。要查 /v1/grid 等路径，请切到[接口索引](sources.html#api)。三份 Markdown 表保留同样的细项编号和两边的来源。要看某个结论如何落实到代码，先按编号打开对照，再点“查看两边的依据”。

## 从一段故障回放看两边怎么查

周五主行情失败，备用源成功。周一持仓导入第一次失败，五分钟后重试成功。值班员在这十天里看到两次执行失败，当前却只有一个任务实例处于失败状态。应该补哪条数据？

| 排查顺序 | Airflow 3.4.1 | SeedRail 0.0.13 |
| --- | --- | --- |
| 找到这批工作 | 从 Dags 选工作流，进 Grid 选运行。确认逻辑日期、分区或运行 ID。工作流整体成功时仍要核对中间任务 | 从任务或总览进 Grid，按组合和业务日找实例。虚线计划尚未登记。展开同格内的版本与执行记录 |
| 找到真实失败 | 打开任务实例，选择具体尝试，查日志、运行参数和状态变化。映射或循环还需要索引 | 看执行的原始结果、退出码与人工修正，再看实例最新状态。一次失败后重试成功，原失败仍保留 |
| 查明采用哪一路行情 | 图能显示候选上游。普通触发规则只决定能否启动。需要确定读了哪一路，应再核对选择任务的输出、资产事件或业务血缘 | 在依赖视图分开看候选和派发证据。周五的选择任务记录了备用源的成功执行。证据能解释为何放行，读取了哪份行情文件仍需业务日志 |
| 决定要不要补 | 若备用源产出合格，主路失败不必导致所有下游重做。需要重跑时预览 Clear 影响范围，另查版本和重试设置 | 若问题只在主路，先沿采用记录核对影响。级联预览区分当前采用、旧结果、历史采用和候选。已完成的修复批次不会被下一次强制重跑覆盖 |
| 核对跨周末的影响 | 按时间表、传感器、资产和业务参数核实周一读到的交易日。自然日减一未必是上个交易日 | 沿周一的前收盘、前净值输入回到周五的两条发布记录。修复不能只筛周一，也不能因周末无派发就认定断链 |

**本次在 SeedRail 上运行的十天回放**覆盖 2026 年 12 月 7 日至 16 日。两个组每天各 10 项，8 个业务日形成 160 个逻辑实例。一次持仓重试多出 1 次派发。435 帧是调度器处理输入和决定是否派发的步数。重开 SQLite 后，实例为 159 成功、1 失败，执行为 159 成功、2 失败。测试还断言周末没有派发、周一采用周五发布、周五选择备用源，以及持仓重试恰好间隔五分钟。此例由测试注入 Worker 回报，Airflow 一栏为对应排查方法，没有在 Airflow 上复跑同一业务程序。[回放断言](../../services/scheduler/tests/scenarios/historical_close.py) · [集成入口](../../services/scheduler/tests/integration/test_historical_close.py) · [Airflow 界面](https://airflow.apache.org/docs/apache-airflow/3.4.1/ui.html) · [两边的 Grid](comparison.html#F161)

## 界面操作从哪里开始

下表把界面入口和后台动作连起来。完整界面对照共 61 个细项，见 [F149–F209](comparison.html#F149)。[页面索引](sources.html#pages)可从地址跳到路由声明、实际组件和相关对照。

| 要回答的问题 | Airflow 操作路径 | SeedRail 操作路径 |
| --- | --- | --- |
| 这项工作卡在哪里 | 在 Dags 找工作流，选 Grid 或 Graph 中的任务，查看尚未满足的依赖、队列和资源池。用 Gantt 判断时间花在等待还是执行 | 在总览选等待原因，到实例看时间、缺失依赖和派发。在 Worker 页区分离线、对账、停止接单与可用容量。[F174](comparison.html#F174) |
| 失败的是哪次尝试 | 在运行内打开任务实例，切换尝试后看 Logs。映射任务要核对下标，循环要核对轮次 | 在任务详情选执行 ID，分别看 stdout 和 stderr。查看历史时，控制按钮仍需核对当前实例，不能凭历史页直接判断操作对象。[F176](comparison.html#F176)、[F179](comparison.html#F179) |
| 为什么图上连着，但没影响这次结果 | Graph 可以限定根任务、方向和深度。再查资产事件与实际输出。上游出现在图里只能说明定义中有关联 | 依赖 Grid 中先区分采用的实线和候选虚线。橙色线表示接续创建关系。跨业务日按相邻格继续展开。[F167–F170](comparison.html#F167) |
| 能否只补一部分 | 按日期补一系列运行用 Backfill，重做特定任务先看 Clear 预览。前者网页试算没有提交覆盖参数。没有更高优先级设置时，两个表单对最新版本的默认勾选也不同 | 补缺失的登记进 Seeder。修复已经执行过的结果，从任务进入级联预览。确认前检查依赖路径、截止时刻和优先级，提交后从总览回看批次。[F188–F196](comparison.html#F188) |
| 某项调整能否投产 | 对照 Code、Versions 和 Bundle，查导入错误、已解析的定义及来源。代码批准与部署流程取决于外部工具 | 在模板支线修改并模拟，进入配置评审比较正式情景与引用，合并后核对激活版。最后看业务日登记回执，确认已登记任务是否确实换版。[F198–F204](comparison.html#F198) |

**页面地址与操作入口。** Airflow 工作流和运行下的 `required_actions` 旧地址仍能打开人工操作弹窗。普通任务和展开后的单个映射项复用同一组标签，后者的地址多了下标。SeedRail 首先按权限筛出可见入口，再选地址指定的页面，匹配不到时回到第一个可用入口。Grid 在任务页内，修复批次在总览内。新建临时任务有独立页面键，入口在标题栏。参见 [Airflow 主路由](https://github.com/apache/airflow/blob/d598b0dce41b5718769a4162c76da183246ab84b/airflow-core/src/airflow/ui/src/router.tsx#L210)、[SeedRail 工作台](../../web/src/desk_workspace.tsx#L58)和[权限判断](../../web/src/desk_client.ts)。

**补数时最容易忽略的参数。** 假设周五旧运行指定了备用行情源。Airflow 复用这一非分区运行时，网页不勾“覆盖已有参数”会发送 `null`，保留备用源。勾选后提交 `{}` 会清空原运行配置，后续读取结果取决于默认参数和任务逻辑。提交带新字段的字典会整体替换原运行配置。试算命中周五只能证明日期入选，不能据此断言新配置已经通过校验。[界面提交代码](https://github.com/apache/airflow/blob/d598b0dce41b5718769a4162c76da183246ab84b/airflow-core/src/airflow/ui/src/components/DagActions/RunBackfillForm.tsx#L92) · [覆盖与保留测试](https://github.com/apache/airflow/blob/d598b0dce41b5718769a4162c76da183246ab84b/airflow-core/tests/unit/models/test_backfill.py#L617)

## 七个容易改变业务结果的差异

| 操作或观察 | 实际影响和核查入口 |
| --- | --- |
| 同一天手动发起两次 | Airflow 同一 DAG 可以有多次运行，须核对运行 ID 和逻辑日期约束。SeedRail 同一实例键和业务日共用一格，版本和执行在格内分开。[F019](comparison.html#F019)、[F161](comparison.html#F161) |
| 固定每天零点运行 | 3.4.1 简单 cron 默认按触发时刻生成零宽区间。需要“今天零点处理昨天全天”，应明确数据区间或业务日。SeedRail 的业务日与实际开跑时刻分开。[F031–F034](comparison.html#F031) |
| 唯一的上游被跳过 | Airflow 默认 all_success 下，普通下游会随之跳过。SeedRail 省略 required 时跳过也满足依赖。只认可自然成功应写 status.Success.Natural，status.Success 仍接纳人工确认。[F081–F085](comparison.html#F081) |
| 脚本返回 2 | 标准扩展包的 BashOperator 默认失败，99 默认跳过。SeedRail 普通命令若未设可接受退出码，按时正常退出即可成功。只接受 0 要写 expected_exit_codes 为 [0]。上述回放已显式配置。[F107](comparison.html#F107) |
| 09:00 失败，09:10 才收到终报 | SeedRail 从确认的进程树结束时刻算重试。五分钟间隔已经过去，仍要重查启动窗口、依赖和容量。Airflow 的 Deadline Alert 用于提醒，不能替代最晚启动许可。[F089](comparison.html#F089)、[F093](comparison.html#F093) |
| 修好数据后点重跑 | Airflow Clear 重新交给调度器判断。SeedRail 最相近的是仅选一项的普通级联重跑。强制重跑则新建一次执行，绕过依赖和时间条件，仍检查资源，失败不自动再试。[F127–F133](comparison.html#F127) |
| 用历史版本补数 | Airflow 非分区补数遇到可重做的已有运行，会走清除和重新排队，未提供新配置时保留原运行配置。分区路径则另建运行。SeedRail 按实例选择保留或换版，历史补登记不推进未来接续。两者都要另核对外部程序和数据来源。[F067](comparison.html#F067)、[F136](comparison.html#F136)、[F188](comparison.html#F188) |

## 术语和状态如何对应

DAG 指有向无环图，用箭头表示任务之间的先后关系，比如先取得行情再计算净值。Airflow 把一次工作流运行记为 DagRun。SeedRail 的 Seed 是按模板、参数和业务日求值后可登记的一批任务定义。登记成功只表示平台接收了定义。

| 观察层级 | Airflow | SeedRail | 读数时要避免的误判 |
| --- | --- | --- | --- |
| 定义与分组 | DAG、DAG 内的 TaskGroup、文件集合 Bundle | 任务组模板、身份参数、主线与激活版本 | TaskGroup 组织同一 DAG 内的任务，SeedRail 组可以独立登记和接续 |
| 整次运行 | DagRun 有 queued、running、success、failed | 登记批次、接续和修复批次分别记录不同事实 | Airflow 主要根据有效末端任务判定整轮。不能拿批次回执替代它 |
| 实例与一次尝试 | 运行、任务、动态区域和索引确定当前尝试，换尝试有新 UUID，历史保留 try_number | 实例标识和业务日确定逻辑键。版本内的执行序号与运行库内的执行 ID 分开 | 重试和更换定义都可能产生新执行。跨库时还要保留库标识 |
| 等待与派发 | 尚无状态、scheduled、queued、running | Initialized、WaitTime、WaitDependency、Paused、Ready、Running | Ready 可能尚未派、派发在途或已经受理，判断占用要查预约和启动信息 |
| 特殊等待 | up_for_retry、up_for_reschedule、deferred、awaiting_input、restarting | 重试可在 WaitTime，暂停和等待停止另有操作记录 | 暂停与释放执行槽等待外部事件保留的上下文不同 |
| 完成或拒绝 | success、failed、upstream_failed、skipped、removed | Success、ManuallySucceeded、Failure、Error、Overdue、Skipped、Cancelled、Abolished | SeedRail 的失败组还包括 Error、Overdue、Abolished。上游不能满足时可以继续等到截止 |
| 中断 | 重启或失败等路径随当前状态与操作而定 | Interrupted 关闭本次执行，依赖暂不能把它当作已结算结果 | 不能强行映射为 failed 或 skipped。停止请求发出也不表示已经释放容量 |

状态定义见 [Airflow 状态枚举](https://github.com/apache/airflow/blob/d598b0dce41b5718769a4162c76da183246ab84b/airflow-core/src/airflow/utils/state.py#L65)、[SeedRail 状态分组](../../packages/contracts/src/seedrail_contracts/task_definitions.py#L20)及 [SeedRail 依赖判定](../../services/scheduler/src/seedrail_scheduler/dependencies/dependency_evaluation.py)。逐项对应见 [F075 起](comparison.html#F075)。

## 双方特有机制的意义

- **Airflow** 适合把多种计算环境、数据库、文件和事件放进同一套工作流管理。运行时映射可以按上游返回的清单展开任务。资产负责用数据到达触发工作，传感器和异步等待处理外部作业，执行器及扩展包对接具体基础设施。相应地，部署还要管元数据库、扩展版本、运行时、身份实现和遥测。[完整列表](airflow-only.md)
- **SeedRail** 把交易日接续、身份参数、登记时的命令和放行时的依据连在一起。多路行情中有一路被撤回，值班员可按当时采用的版本缩小修复范围。配置评审保留双侧求值、例外原因和批准轮次。当前实现依赖本机 Windows 进程、回环通信和单写入运行库，多机调度和外部业务血缘需另作安排。[完整列表](seedrail-only.md)

“特有”以当前快照中能直接使用或按官方机制启用的能力为准。每项给出另一方最接近的实现和差距。外部脚本、第三方产品或自定义插件可能实现相同业务目的。单方能力与相应页面操作有时分属不同细项，数量用于导航。

## 模块目录

| 大功能模块 | 编号 | 功能 | 共有 | Airflow 特有 | SeedRail 特有 |
| --- | --- | --- | ---: | ---: | ---: |
| [平台·运行架构](comparison.html#F001) | F001–F010 | 服务边界、进程部署、调度存储、服务配置 | 5 | 4 | 1 |
| [编排·定义与参数](comparison.html#F011) | F011–F023 | 工作流定义、实例身份、运行参数、开发验证 | 10 | 1 | 2 |
| [编排·运行时结构](comparison.html#F024) | F024–F030 | 数据驱动步骤、动态映射、循环与分支、资源生命周期 | 1 | 6 | 0 |
| [编排·日历与登记](comparison.html#F031) | F031–F049 | 日期语义、时间表、业务日、跨工作流、自动接续、手动登记 | 7 | 4 | 8 |
| [编排·数据与事件](comparison.html#F050) | F050–F063 | 结果交换、持久状态、资产建模、资产触发、分区 | 0 | 14 | 0 |
| [编排·历史补数](comparison.html#F064) | F064–F074 | 日期范围、重做策略、预览和提交、批次控制、逐项换版 | 6 | 2 | 3 |
| [调度·依赖与状态](comparison.html#F075) | F075–F088 | 实例与执行、调度循环、依赖判定 | 8 | 3 | 3 |
| [调度·时限与重试](comparison.html#F089) | F089–F099 | 启动窗口、运行时限、自动重试、免占用等待、断点续作 | 4 | 7 | 0 |
| [调度·派发与执行](comparison.html#F100) | F100–F115 | 容量限制、路由与优先级、命令执行、异常交付 | 10 | 3 | 3 |
| [调度·干预与恢复](comparison.html#F116) | F116–F134 | 暂停与放行、结束与修正、重新执行、批量修复 | 6 | 3 | 10 |
| [配置·版本与投产](comparison.html#F135) | F135–F148 | 定义来源、差异核对、变更评审、组织规则 | 5 | 2 | 7 |
| [界面·导航与总览](comparison.html#F149) | F149–F160 | 工作台、偏好、监控、检索 | 7 | 3 | 2 |
| [界面·Grid 与依赖图](comparison.html#F161) | F161–F172 | 坐标、载入、追溯、依赖图、时间图 | 9 | 1 | 2 |
| [界面·运行排查](comparison.html#F173) | F173–F185 | 诊断、日志、高级排查、记录 | 8 | 3 | 2 |
| [界面·干预与恢复](comparison.html#F186) | F186–F197 | 发起工作、人工动作、节点 | 6 | 2 | 4 |
| [界面·配置与平台管理](comparison.html#F198) | F198–F209 | 版本核对、模板治理、资产、平台对象、身份 | 4 | 4 | 4 |
| [治理·身份与权限](comparison.html#F210) | F210–F218 | 登录方式、授权对象、会话、凭据与参数 | 5 | 2 | 2 |
| [运维·接口与追踪](comparison.html#F219) | F219–F231 | 接口分层、命令行、排障、可观测性、事件与通知 | 6 | 5 | 2 |
| [扩展·开发与集成](comparison.html#F232) | F232–F241 | 开发接口、业务系统 | 1 | 9 | 0 |
| 合计 | 241 个细项 | 19 个模块，80 项功能 | 108 | 78 | 55 |

## 版本、证据和未验证范围

- Airflow 依据官方 [3.4.1 标签](https://github.com/apache/airflow/releases/tag/3.4.1)及 [固定提交](https://github.com/apache/airflow/tree/d598b0dce41b5718769a4162c76da183246ab84b)，查阅同版[核心文档](https://airflow.apache.org/docs/apache-airflow/3.4.1/index.html)、[界面说明](https://airflow.apache.org/docs/apache-airflow/3.4.1/ui.html)、任务 SDK、前后端和扩展实现。以版本源代码判定运行行为。示例之一是[补数文档](https://airflow.apache.org/docs/apache-airflow/3.4.1/core-concepts/backfill.html)概述为创建运行，代码进一步区分[非分区重用](https://github.com/apache/airflow/blob/d598b0dce41b5718769a4162c76da183246ab84b/airflow-core/src/airflow/models/backfill.py#L417)和[分区新建](https://github.com/apache/airflow/blob/d598b0dce41b5718769a4162c76da183246ab84b/airflow-core/src/airflow/models/backfill.py#L529)。
- SeedRail 取当前工作分支 `codex/0.0.13-identities-dashboard` 的 `7074bdcc0bbb0a5b2e5ebb97beddab74fc7e4e90`，包括该提交的级联优先级和 Grid 分部读取。本次不把该分支视为已发布的主线。后续工作区另有改动，本文未纳入。版本依据见[验收记录](../acceptance-0.0.13.md)。本地相对链接随工作区变化，行号以此快照为准。
- **全量扫描与专题精读分开统计。** 对 Airflow 发布归档中的 13,222 个普通文件和额外补齐的 1,832 个文件，遍历内容并核对 Git 对象编号。共 15,054 个普通文件，其中 14,507 份按 UTF-8 文本识别。50 个符号链接不重复计入。SeedRail 读取该提交的 552 个普通文件。程序解析 Python 语法树、文档标题、前端声明、接口说明和扩展清单。正文按专题核对，引用 Airflow 309 个不同文件和 SeedRail 232 个不同文件。**没有逐行人工精读近三百万行 Airflow 文本，也没有逐一验证所有 Provider 和自定义部署。**
- [页面索引](sources.html#pages)展开 Airflow 主路由中的 84 个地址模式，含默认页、兼容地址、插件占位和未知地址处理。SeedRail 列出 9 个工作台页面键。索引只列通往页面的入口，弹窗与页内切换见正文。认证扩展自带的独立应用未展开。
- [扩展实现](sources.html#components)从 104 份清单提取 817 条模块声明，去重后对应 810 个源码模块，含 1,983 个名称不以下划线开头的顶层类。按执行任务、等待条件、访问服务、异步唤醒、传输、代码来源、工具集、重试策略八类检索。类中包含基类和辅助类，不能用作可用任务数。比如查 [S3 与 Google 云存储之间的传输](sources.html#components?q=S3+%28GCS%29+Transfer)，可以接着查所用的客户端和授权要求。
- [接口索引](sources.html#api)列出核心公开规范 134 个 HTTP 操作和私有界面规范 36 个操作。另从 Airflow 任务执行路由提取 58 项操作，按源文件声明统计，未将历史兼容版本重复计算。从 SeedRail 服务注册点展开 Management 67 个、Scheduler 28 个、Worker 6 个操作，含内部接口。两边统计口径不同。[命令索引](sources.html#cli)列出 127 个静态声明，包括 airflow 核心、airflowctl 手写部分和 SeedRail 四个服务，未计动态生成和插件追加的命令。[扩展索引](sources.html#providers)按 providers 目录中 109 份清单计，含尚未就绪的包。核心目录另有一份 Git 描述，未重复统计。
- SeedRail 通过仓库指定的 [run_tests.py](../../services/scheduler/tests/run_tests.py) 在临时目录运行 600 项 Python 单元测试，覆盖统计为 8,072 条语句、2,682 个分支，均无遗漏。另跑了[行情与净值联动](../../services/scheduler/tests/integration/test_market_nav_cycle.py)、[逐帧重启](../../services/scheduler/tests/integration/test_scheduler_recovery.py)、[十天回放](../../services/scheduler/tests/integration/test_historical_close.py)三项集成测试，均通过，临时目录已清理。没有重跑其余集成测试和产品 Web 全套测试。
- 使用无头 Edge 检查了本报告的导航、筛选、证据展开、导出、索引检索和窄屏布局。没有启动两套产品做逐页对照，也没有运行 Airflow 集群、实际连接外部系统或比较生产吞吐。文中的交互依据路由、组件、接口、文档和测试断言。
