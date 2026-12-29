# SeedRail 0.0.13 验收索引

从 0.0.12 的 `7d2122d` 升级。模板示例已经整体迁移，旧字典依赖和两个动态 ID 字段不再接受。业务规则见[任务模板](task-template-seeder-design.md)、[登记](historical-seeds.md)、[配置评审](config-reviews.md)、[多账号](web-monitor.md)、[总览](system-overview.md)与 [Grid](runtime-grid.md)。

下表把评审中的 43 个场景映射到测试文件。多项断言共同验证一条规则，测试数据由各套件自行准备。性能表列出本机观测范围，部署容量仍需在目标机器上测量。

## 1　模板身份与依赖语法

| 场景 | 核对内容 | 验证入口 |
| --- | --- | --- |
| A1 | 按组合隔离编排，行情源变化保留同一组 ID，业务日单独成键 | [history_calendar](../services/seeder/tests/unit/test_history_calendar.py)、 [task_templates](../services/seeder/tests/unit/test_task_templates.py)、[registration_scope](../services/management/tests/unit/seeding/test_registration_scope.py)、[market_nav_cycle](../services/scheduler/tests/integration/test_market_nav_cycle.py) |
| A2 | 身份列表顺序决定输出。空列表、空串、逗号、引号、反斜杠和数值类型可区分 | [calendar_references](../services/seeder/tests/unit/test_calendar_references.py)、[template_declarations](../services/seeder/tests/unit/test_template_declarations.py)、[seed_command](../services/seeder/tests/unit/test_seed_command.py) |
| A3 | 导入沿用原文件名。重名、未知或重复身份、任务名冲突均拒绝。停用组不求值业务字段 | [calendar_exceptions](../services/management/tests/unit/reviews/test_calendar_exceptions.py)、[group_switch](../services/seeder/tests/unit/test_group_switch.py)、[template_store](../services/management/tests/unit/config/test_template_store.py)、[template_declarations](../services/seeder/tests/unit/test_template_declarations.py) |
| A4 | 拒绝经函数、条件和分层变量影响日历的运行参数。读取上游日历无需行情源 | [dependency_expressions](../services/seeder/tests/unit/test_dependency_expressions.py)、[calendar_references](../services/seeder/tests/unit/test_calendar_references.py) |
| A5 | 本组可前向引用，跨组可用别名。按业务日查环，未声明任务报错 | [dependency_expressions](../services/seeder/tests/unit/test_dependency_expressions.py)、[market_nav_cycle](../services/scheduler/tests/integration/test_market_nav_cycle.py)、[dependency_order](../packages/contracts/tests/unit/test_dependency_order.py) |
| A6 | 默认条件接受两种成功与跳过。父子选择器、取消和中断按实际结果匹配，保留已派发证据 | [dependency_expressions](../services/seeder/tests/unit/test_dependency_expressions.py)、[result_corrections](../services/scheduler/tests/unit/runtime/test_result_corrections.py)、[dependency_evaluation](../services/scheduler/tests/unit/dependencies/test_dependency_evaluation.py)、[pricing_evidence](../services/management/tests/unit/monitor/test_pricing_evidence.py) |
| A7 | 同一目标的多个条件分别计票，同一条件的多个匹配状态只算一票，保留条件顺序 | [dependency_expressions](../services/seeder/tests/unit/test_dependency_expressions.py)、[dependency_evaluation](../services/scheduler/tests/unit/dependencies/test_dependency_evaluation.py) |
| A8 | 长表达式重复格式化后仍可求值。拒绝旧字段、旧字典、错误日期、状态和阈值 | [template_formatting](../services/seeder/tests/unit/test_template_formatting.py)、[dependency_expressions](../services/seeder/tests/unit/test_dependency_expressions.py)、[lcl_signatures](../web/tests/config/lcl_signatures.test.ts)、[lcl_analysis](../web/tests/config/lcl_analysis.test.ts) |

## 2　跨组日历、编辑与评审

| 场景 | 核对内容 | 验证入口 |
| --- | --- | --- |
| B1 | 周一取价按上游日历回到周四，按本组或指定日历回到周五，同日引用保留周一 | [calendar_references](../services/seeder/tests/unit/test_calendar_references.py)、[dependency_expressions](../services/seeder/tests/unit/test_dependency_expressions.py) |
| B2 | 本机离线导出保留完整键。读取外组日历失败时原文件不变 | [calendar_references](../services/seeder/tests/unit/test_calendar_references.py)、[seed_command](../services/seeder/tests/unit/test_seed_command.py) |
| B3 | 激活变动后旧确认失效，登记过的日期和证据保持冻结 | [registration_scope](../services/management/tests/unit/seeding/test_registration_scope.py)、[grid_forecast](../services/management/tests/unit/monitor/test_grid_forecast.py)、[scheduler_recovery](../services/scheduler/tests/integration/test_scheduler_recovery.py) |
| B4 | 同日显式键可等待未来登记，任一候选的日期无法求值时，登记前拒绝整批 | [registration_scope](../services/management/tests/unit/seeding/test_registration_scope.py)、[calendar_references](../services/seeder/tests/unit/test_calendar_references.py) |
| B5 | 不可用日历可单独说明。审批也须写理由，换轮重新确认，已能证明的环仍阻断 | [calendar_exceptions](../services/management/tests/unit/reviews/test_calendar_exceptions.py)、[calendar_references](../services/seeder/tests/unit/test_calendar_references.py)、[review_rounds](../services/management/tests/unit/reviews/test_review_rounds.py)、[review_exceptions](../web/tests/config/review_exceptions.test.tsx)、[review_history](../web/tests/config/review_history.test.tsx) |
| B6 | 扫描激活版到候选版的键变化、接续收敛、可见引用和历史证据，标明范围 | [template_impact](../services/scheduler/tests/unit/rpc/test_template_impact.py)、[continuation_impact](../services/management/tests/unit/config/test_continuation_impact.py)、[impact_panel](../web/tests/config/impact_panel.test.tsx) |
| B7 | 编辑器按版本和目录跳转，返回原草稿。动态或无法验证的引用留给用户核对 | [reference_links](../web/tests/config/reference_links.test.ts)、[editor_journey](../web/tests/config/editor_journey.mjs)、[config_editor](../web/tests/test_config_editor.py) |

## 3　登记、换版与补救

| 场景 | 核对内容 | 验证入口 |
| --- | --- | --- |
| C1 | 单日可选普通任务、仅接续或混选。日期段只选普通任务。未选项不参与换版 | [registration_scope](../services/management/tests/unit/seeding/test_registration_scope.py)、[history_registration](../services/scheduler/tests/unit/rpc/test_history_registration.py)、[seed_scope](../web/tests/seed_scope.test.tsx) |
| C2 | 按原记录补跑时服务端读取原参数，保留数值精度与未来接续。旧库记录不关联当前实例或接续 | [history_selection](../services/management/tests/unit/seeding/test_history_selection.py)、[registration_scope](../services/management/tests/unit/seeding/test_registration_scope.py)、[market_calendar](../services/management/tests/unit/seeding/test_market_calendar.py)、[history_selection](../web/tests/history_selection.test.tsx) |
| C3 | 自动接续尊重停用、同日人工安排、已派发及已干预任务，只处理缺项和普通首次等待 | [market_calendar](../services/management/tests/unit/seeding/test_market_calendar.py)、[seeder_turnover](../services/management/tests/unit/seeding/test_seeder_turnover.py)、[seed_decisions](../services/scheduler/tests/unit/rpc/test_seed_decisions.py) |
| C4 | 批量确认校验陈旧目标。统一等到停止确认后换图，其他候选仍可放行 | [history_recovery](../services/management/tests/unit/seeding/test_history_recovery.py)、[history_registration](../services/scheduler/tests/unit/rpc/test_history_registration.py)、[version_switch](../services/scheduler/tests/unit/runtime/test_version_switch.py) |
| C5 | 同目录临时修复核对两种执行权与原执行。人工成功另行说明，保留原始退出结果 | [repair_tasks](../services/management/tests/unit/monitor/test_repair_tasks.py)、[repair_tasks](../web/tests/repair_tasks.test.tsx)、[result_corrections](../services/scheduler/tests/unit/runtime/test_result_corrections.py) |
| C6 | 重跑不自动重试。临时优先级、停止竞态、级联恢复与旧派发证据各自保留 | [priority_history](../services/scheduler/tests/unit/rpc/test_priority_history.py)、[stop_races](../services/worker/tests/unit/test_stop_races.py)、[cascade_batch](../services/scheduler/tests/unit/runtime/test_cascade_batch.py)、[interrupted_frame](../services/scheduler/tests/integration/test_interrupted_frame.py) |

## 4　多账号与标签页

| 场景 | 核对内容 | 验证入口 |
| --- | --- | --- |
| D1 | 无、单、多账号新开页分别登录、直达和选择验密。刷新保持原绑定 | [browser_bindings](../services/management/tests/unit/identity/test_browser_bindings.py)、[browser_bindings](../web/tests/browser_bindings.test.tsx)、[browser_profiles](../web/tests/browser_profiles.mjs) |
| D2 | 复制页继承会话，切换校验目标密码，原标签保持身份，新页面不带旧输入 | [browser_profiles](../web/tests/browser_profiles.mjs)、[browser_bindings](../web/tests/browser_bindings.test.tsx) |
| D3 | 延迟到达的旧页面响应不得更新当前账号。休眠恢复、后退和无广播先重核 | [browser_bindings](../web/tests/browser_bindings.test.tsx)、[desk_client](../web/tests/desk_client.test.ts)、[session_recovery](../web/tests/session_recovery.test.tsx)、[browser_profiles](../web/tests/browser_profiles.mjs) |
| D4 | 登出只锁本浏览器同账号。重置密码撤销该用户 Web 会话，停用同时撤销令牌 | [browser_bindings](../services/management/tests/unit/identity/test_browser_bindings.py)、[web_sessions](../services/management/tests/unit/identity/test_web_sessions.py)、[account_admin](../services/management/tests/unit/identity/test_account_admin.py)、[browser_profiles](../web/tests/browser_profiles.mjs) |
| D5 | 同浏览器同账号共享活动。轮询和切换不刷新最长时限，各账号独立过期 | [browser_bindings](../services/management/tests/unit/identity/test_browser_bindings.py)、[web_sessions](../services/management/tests/unit/identity/test_web_sessions.py) |
| D6 | 同预览跨页只受理一次，按账号隔离回执，失权后禁止再读写 | [preview_tabs](../services/management/tests/unit/monitor/test_preview_tabs.py)、[request_history](../services/management/tests/unit/monitor/test_request_history.py)、[browser_bindings](../services/management/tests/unit/identity/test_browser_bindings.py) |
| D7 | 读写均核对当前账号、来源和防伪凭据。评审人由服务端确定 | [browser_bindings](../services/management/tests/unit/identity/test_browser_bindings.py)、[web_sessions](../services/management/tests/unit/identity/test_web_sessions.py)、[review_rounds](../services/management/tests/unit/reviews/test_review_rounds.py)、[browser_profiles](../web/tests/browser_profiles.mjs) |

## 5　系统总览与实际运行量

| 场景 | 核对内容 | 验证入口 |
| --- | --- | --- |
| E1 | 默认今天前后各七日，自选范围保持。区分业务日内外待处理和实际发生时刻 | [system_overview](../web/tests/system_overview.test.tsx)、[overview_service](../services/management/tests/unit/monitor/test_overview_service.py) |
| E2 | 失败后排队和重试运行仍待处理，再成功关闭，一笔实例可有多次真实完成 | [overview_facts](../services/scheduler/tests/unit/rpc/test_overview_facts.py)、[incident_series](../services/scheduler/tests/integration/test_incident_series.py)、[system_overview](../web/tests/system_overview.test.tsx) |
| E3 | 废弃重开、人工成功关闭。暂停和换版等待保留待处理，主动取消和跳过关闭 | [incident_series](../services/scheduler/tests/integration/test_incident_series.py)、[overview_facts](../services/scheduler/tests/unit/rpc/test_overview_facts.py) |
| E4 | 按实际完成分钟回填，首报延迟单列。重复投递和重启不重复计数 | [overview_facts](../services/scheduler/tests/unit/rpc/test_overview_facts.py)、[worker_feedback](../services/scheduler/tests/unit/runtime/test_worker_feedback.py)、[worker_sessions](../services/scheduler/tests/unit/rpc/test_worker_sessions.py) |
| E5 | 区分未启动、实际运行、中断与终止时间不明。进程树确认结束后才释放 | [overview_facts](../services/scheduler/tests/unit/rpc/test_overview_facts.py)、[worker_recovery](../services/worker/tests/integration/test_worker_recovery.py)、[process_wrapper](../services/worker/tests/unit/test_process_wrapper.py)、[worker_reassignment](../services/management/tests/unit/monitor/test_worker_reassignment.py) |
| E6 | 保留无法满足的依赖原因。暂停、重试时限、改派和日志故障分别核对 | [overview_facts](../services/scheduler/tests/unit/rpc/test_overview_facts.py)、[pause_controls](../services/scheduler/tests/unit/runtime/test_pause_controls.py)、[worker_sessions](../services/scheduler/tests/unit/rpc/test_worker_sessions.py)、[output_streams](../services/worker/tests/unit/test_output_streams.py) |
| E7 | 分别标出调度、工作节点、监控与接续状态。查询失联保留最后观测并禁止操作 | [overview_service](../services/management/tests/unit/monitor/test_overview_service.py)、[overview_facts](../services/scheduler/tests/unit/rpc/test_overview_facts.py)、[system_overview](../web/tests/system_overview.test.tsx) |
| E8 | 旁路观察不影响派发、有效唤醒或订阅确认。回滚不计数，重启能重建 | [overview_capacity](../services/management/tests/integration/test_overview_capacity.py)、[overview_facts](../services/scheduler/tests/unit/rpc/test_overview_facts.py)、[hook_delivery](../services/scheduler/tests/unit/store/test_hook_delivery.py)、[frame_records](../services/scheduler/tests/unit/store/test_frame_records.py) |

## 6　Grid、访问控制与交付

| 场景 | 核对内容 | 验证入口 |
| --- | --- | --- |
| F1 | 整批生效回执只标新增或换版格，保留逐日归属，重送不重复登记 | [grid_batches](../services/management/tests/unit/monitor/test_grid_batches.py)、[grid_registrations](../services/scheduler/tests/unit/rpc/test_grid_registrations.py)、[history_recovery](../services/management/tests/unit/seeding/test_history_recovery.py)、[grid_batches](../web/tests/grid/grid_batches.test.tsx) |
| F2 | 冻结批次前后版，后续改优先级和延期不改旧对照，首版和缺证据分别提示 | [grid_batches](../services/management/tests/unit/monitor/test_grid_batches.py)、[grid_registrations](../services/scheduler/tests/unit/rpc/test_grid_registrations.py)、[version_comparison](../web/tests/version_comparison.test.tsx)、[grid_batches](../web/tests/grid/grid_batches.test.tsx) |
| F3 | 跨日依赖按业务日定位。相对日和周折叠、状态过滤及 DAG 返回保留选中项 | [grid_evidence](../services/management/tests/unit/monitor/test_grid_evidence.py)、[grid_expansion](../services/management/tests/unit/monitor/test_grid_expansion.py)、[grid_interactions](../web/tests/grid/grid_interactions.test.tsx)、[browser_grid](../web/tests/browser_grid.mjs) |
| F4 | 按各版本目录核权。局部查看、执行、临时任务、审计和账号管理分别验证 | [overview_service](../services/management/tests/unit/monitor/test_overview_service.py)、[grid_queries](../services/management/tests/unit/monitor/test_grid_queries.py)、[folder_access](../services/management/tests/unit/identity/test_folder_access.py)、[browser_bindings](../services/management/tests/unit/identity/test_browser_bindings.py) |
| F5 | 超过单页时总数和当前页分开。缺回执、历史权限变化和晚到响应不能填入错误结果 | [grid_capacity](../services/management/tests/integration/test_grid_capacity.py)、[grid_batches](../services/management/tests/unit/monitor/test_grid_batches.py)、[overview_capacity](../services/management/tests/integration/test_overview_capacity.py)、[browser_bindings](../web/tests/browser_bindings.test.tsx) |
| F6 | 跨周末十天回放保留 161 次派发基线。另测中断、人工成功、旧证据和最新失败 | [historical_close](../services/scheduler/tests/integration/test_historical_close.py)、[incident_series](../services/scheduler/tests/integration/test_incident_series.py)、[market_incidents](../services/scheduler/tests/integration/test_market_incidents.py)、[valuation_reruns](../services/scheduler/tests/integration/test_valuation_reruns.py) |
| F7 | 分别使用零、一和四个并发读者，测四档负载，并对照业务结果与运行开销 | [overview_capacity](../services/management/tests/integration/test_overview_capacity.py)、[grid_capacity](../services/management/tests/integration/test_grid_capacity.py) |

## 复审记录

12 月 7 至 16 日的两组回放共推进 435 帧。八个业务日各有二十次常规派发，周一持仓导入增加一次自动重试，总计 161 次。核对结果包括周末没有新派发、周五备用源参与决策、周一引用周五发布的证据，以及重启后恢复当前结果。

两个批次边界已用反例复核。只登记估值时，不因未选中的行情或接续正在换版而拒绝。周五起的历史批次若从周一开始只在周三开市，按周一求出的下一业务日登记周三，不套用周五的旧日历。身份变化时拆批，运行参数可以随业务日变化。

配置评审会检查日历不可用条件旁边的独立依赖。若估值依赖行情、行情又依赖同日估值，即使还依赖一个未激活的外组日历，仍会报告已确定的环。主线推进时重新发起检查，新一轮不沿用旧的跳过说明或批准票。

并发观测的完整表格见[总览](system-overview.md)和[业务日 Grid](runtime-grid.md)。另一次与其他验证同时进行的完整集成测试中，4 人并发查询 900 个任务的总览，查询 p95 为 334 毫秒。4 人并发读取 720 格，Grid 查询 p95 为 2.91 秒。两组均未出现查询错误，耗时会随同机负载变化。

### 独立复审补充

| 场景 | 应观察到的结果 | 回归用例 |
| --- | --- | --- |
| 交易日历通过命名空间或函数间接读取行情源 | 拒绝用运行参数决定日历。普通任务和 Seeder 读到同一份日历 | [身份与日历](../services/seeder/tests/unit/test_dependency_expressions.py) |
| 外组日历不可用，当前条件分支或命名表达式中有已知环 | 仍阻止提交。未选中的分支不计入环。错误的状态参数单独报错 | [条件和别名](../services/seeder/tests/unit/test_dependency_validation.py) |
| 只选部分任务，模板禁用或激活版本在求值期间变化 | 手工入口区分停用和未激活，旧请求不写入过时的自动跳过记录 | [登记与切换](../services/management/tests/unit/seeding/test_market_calendar.py)、[登记页面](../web/tests/seed_scope.test.tsx) |
| 两次登记的参数在浏览器中舍入成同一数值 | 从任务回到本运行库中原日期的那一次登记。离线导入用精确的数字文本预填。只补普通任务时显示未建立接续 | [跳转](../web/tests/seed_workspace.test.tsx)、[部分登记](../services/management/tests/unit/seeding/test_registration_scope.py) |
| 更改身份类型或在扫描时切换激活版本 | 扫描按接续的参数转换规则识别身份合并风险。即使 Scheduler 离线也拒绝失效的扫描结果 | [影响扫描](../services/management/tests/unit/config/test_continuation_impact.py) |
| 切换或复制标签时，目标账号退出或被撤权 | 迟到的响应不能恢复旧权限。前进、后退也会重新检查账号 | [会话恢复](../web/tests/session_recovery.test.tsx)、[标签绑定](../web/tests/browser_bindings.test.tsx) |
| 行情单在等待 Worker 或重试 | 区分离线、对账、停接和满载。显示首次异常和状态更新时间，按目录限制节点信息 | [节点](../services/scheduler/tests/unit/rpc/test_overview_workers.py)、[总览](../web/tests/system_overview.test.tsx) |

### 交互与调度复核

| 场景 | 预期 | 验证 |
| --- | --- | --- |
| 级联调整优先级后暂停、放行、重启和重试 | 确认中断前不改变优先级。按执行排序，批次只跟踪本轮执行。权限或页码变化后重新定位可见任务 | [调度时间线](../services/scheduler/tests/unit/rpc/test_recovery_overview.py)、[总览](../web/tests/system_overview.test.tsx) |
| 打开已编排的指定日期重跑，预览进程不可用 | 无需启动预览进程即可读出任务名。图加载失败仍可勾选清单。预览和提交继续严格校验 | [单日选项](../services/management/tests/unit/seeding/test_seed_graph.py)、[选择联动](../web/tests/seed_graph.test.tsx) |
| 手工 Seed 遇到回滚、断网或撤权 | 移除的任务不自动加回。断网期间保留选择并禁止提交，撤权后清除表单 | [表单刷新](../web/tests/seed_refresh.test.tsx) |
| 查找替换、变量引用和命名参数 | 操作与输入框居中对齐。引用按文件内的实际出现位置统计，能从 f-string 跳转和返回，不把命名参数当变量 | [真实编辑器](../web/tests/config/editor_tools.mjs)、[符号解析](../web/tests/config/variable_references.test.ts) |
| 图上选择、拖动与打开详情 | 单击立即更新选择。拖动和双击不打开页面，右上角图标单独打开有权查看的实例，原图视角不变 | [级联确认](../web/tests/cascade_confirmation.test.tsx)、[鼠标操作](../web/tests/grid/dag_gestures.test.tsx) |
| 重复核对相同配置，切换标签，修改草稿 | 复用静态引用，每次核对授权和运行数据。保留原文、位置和回溯路径 | [影响缓存](../services/management/tests/unit/config/test_impact_cache.py)、[编辑器](../web/tests/config/editor_navigation.test.ts) |
| Grid 计划较慢、刷新或撤权 | 首次分部显示，刷新保留同一范围内的最近完整图，不混入不同修订或越权数据 | [分批读取](../web/tests/grid/grid_parts.test.tsx) |

## 复核方式

使用项目 venv，从仓库根目录运行以下命令。入口会为每个套件建立独立的 Python 临时目录并在退出时清理。Python 单元测试检查语句和分支覆盖率，Web 套件分别核验语句、分支、函数和行覆盖率。实际 Worker 进程测试与手动推进的业务时间线分别运行。

```powershell
.\venv\Scripts\python.exe -IB services/scheduler/tests/run_tests.py
```
