# 第 0、1 阶段　确认现状，守住操作和查看范围

[总计划](development-plan.md) · [授权和诊断设计](p1-access.md) · [预演撤权](p1.html#access)

**先复现一次值班交接。** 甲把周一失败的执行链接发给乙。甲看到的是第一次执行，乙打开时，第二次可能已经成功，乙也可能刚被撤掉读取日志的权限。后续所有入口都得先确认是哪套运行库、哪次执行、现在能看什么。

## 第 0 阶段　确定代码和验收起点

本阶段不新增产品入口。交付一份随首个 PR 保存的基线记录和可重复运行的测试数据，避免把已开发的功能重复立项。格式匹配但没有派发记录时应能打开并标明证据缺失。格式 5 与当前格式 6 不兼容，保留原库并拒绝打开。

| 顺序 | 现有依据 | 操作与通过条件 |
| --- | --- | --- |
| S0.1　版本 | [系统概览](../system-overview.md)、[派发复盘](../dispatch-review.md)、[运行库](../scheduler-store.md) | 对照原报告 main 0.0.13（`86bc6a6`）、设计对照的 0.0.14（`5153835`）和实际目标提交。记录软件、库格式、页面入口、字段和是否可用。后续 `34aae25` 补了 SQLite 异常停机后的首次读取恢复，恢复测试随目标版本复核。开发分支不视为已发布 |
| S0.2　现有界面 | [Grid](../../web/src/grid/grid_inspector.tsx)、[执行详情](../../web/src/task_detail.tsx)、[派发复盘](../../web/src/grid/dispatch_review.tsx)、[配置检查](../../web/src/config/review_samples.tsx)、[登记核对](../../web/src/seeders/history_comparison.tsx) | 分别记录当前判定、执行首次派发、指定历史执行、配置试算和整批预览的入口、来源及请求。截图和请求去敏。已有首派复盘直接复用。缺接口的目标先纳入对应查询再开放依赖它的页面，不借今天的条件回填历史 |
| S0.3　场景 | [十日收盘测试](../../services/scheduler/tests/integration/test_historical_close.py)、[日报](../../examples/weekend/daily_reports.lclcfg)、[净值测试](../../services/seeder/tests/scenarios/fund_nav.lclcfg) | 用 tests 自有数据复现 160 个实例、161 次执行、2 次原始失败、1 个当前失败。另建周一 2 月 9 日等当天行情和 6 日持仓的配置、跨两日换版待停、父子目录撤权和迟到响应。示例命令只打印参数，另用受控测试进程产生退出码，不能声称已完成业务校验 |
| S0.4　对照 | [同版验收](../acceptance-0.0.14.md)、[容量基准](../capacity-report.md)、[测试入口](../../services/scheduler/tests/run_tests.py) | 记录登录身份、可见目录、运行库、业务日、版本、执行号、观察帧及截止。测从原页面找周一第一次失败的点击数、耗时、错选和请求数。保存样本规模、环境、原失败项及复测步骤。无基准时不宣称速度提升 |

**验收。** 让另一位开发者按记录重放。能同时指出原失败和当前状态，能指出哪些证据不存在。用任务查看、任务执行、审批、全局审计和内建管理员各走一次，记录允许和拒绝的结果。源库和业务日志没有改变。基线若与设计假设不同，先修正对应计划和回归用例。只暂停依赖该差异的入口。

## 第 1 阶段　授权、会话和本机只读诊断

对应 J 的 8 项和 J01–J12。S1.1 先给 S2–S5 使用，S1.2 与 S1.3 按顺序完善授权，S1.4–S1.6 可由运维方向并行准备。全部 12 条通过才结束 S1。沿用已有管理员工作，不新增首页、收藏或账号偏好。

### S1.1　会话与来源失效

- [请求层](../../web/src/desk_client.ts)的缓存键已经含路径、来源、身份、授权、目录与标签页。401 或 403 会触发会话检查。现有禁用失败重试仍允许按间隔再次请求。补上明确拒绝时暂停该资源轮询、取消在途请求和丢弃迟到结果的处理。
- 在[会话入口](../../web/src/session_gate.tsx)和[分段读取](../../web/src/grid/grid_parts.ts)沿用来源、授权标记和修订核对。区分连接失败、身份失效、权限不足、运行库变化和提交结果未知。断线只标最后可用时刻并禁写，明确撤权立即移除受限内容，包括日志、摘录和选择。
- 给后续入口约定定位字段。任务身份含组、声明为身份的参数、业务日和任务名。以周末演练为例，组合 `portfolio` 参与身份，普通输入 `interpreter` 不参与。定位时另带运行库、实例版本和执行 ID。快照修订用来防止拼错页，不把它当永久执行号。每次打开重新核权。S5 再做可复制链接、返回位置与日志定位。
- **J06、J12。** 查看执行 41 时依次断线、拒绝、切账号，旧请求最后到达。确认写按钮关闭、拒绝后无日志和轮询、重获权限后只展示新响应。脚本只按原库和字节偏移续读。补登记未知按原号查，不发第二次写请求。

### S1.2　管理员预览完整的授权影响

在[账号授权页](../../web/src/account_desk.tsx)保留左侧直接授权表，右侧列“现在能做什么 → 保存后能做什么”及来源。底部列全部现存路径的实际差异，分页只影响展示。用户点核对后才发预览，取消返回草稿。

[账号路由](../../services/management/src/seedrail_management/identity/account_admin.py)接收账号、目录 ID、完整拟议授权及版本标记。复用[目录判断](../../services/management/src/seedrail_management/identity/folder_access.py)分别算现状与拟议权限。保存时重查授权、目录树与版本，依据变化则重新预览。只返回能力及来源，不枚举业务内容。已删除目录只能减旧授权。同名新目录 ID 不继承旧直接授权。

**J01–J04。** 去掉 UK 直接查看，若仍有父级执行，日志可读。撤掉父级执行，UK 和 US 都应出现在变化范围。只剩审批不能看正式日志。范围不完整先不保存。历史任务按登记目录重新核权，另提示历史影响。并发保存旧草稿被拒。内建管理员、全局审计、审计加执行分别验证，禁止借预演越权。

### S1.3　分开改密、令牌、启停和授权

先核对[账号记录](../../services/management/src/seedrail_management/identity/account_records.py)、[凭据与直接授权](../../services/management/src/seedrail_management/identity/access_store.py)及[网页会话](../../services/management/src/seedrail_management/identity/browser_bindings.py)。在最终确认处列明动作、目标和各自实际影响，仅显示是否已配置凭据。换发涉及整组授权时明确显示，不能复用未提交草稿。保留现有发放入口。

**J05。** 重置密码、仅撤令牌、停用再启用，逐次按[账号动作表](p1-access.md)断言会话、令牌和直接授权。每次只写选定动作，取消不提交。不显示密钥，不中断业务执行。

### S1.4　区分连接失败和服务影响

在[总览健康](../../web/src/overview/overview_health.tsx)旁列最后观测时间、已知影响和核实入口。核对服务加载值与当前文件值。通过 [Scheduler 命令](../../services/scheduler/src/seedrail_scheduler/rpc/service_command.py)以 `lclang.cli` 注册只读检查，缺少加载依据就显示未知。浏览器不能调用维护凭据。

**J07、J08。** 浏览器网络不通时不报服务已停。另行证实 Management 停机后才说明新接续等影响。Worker 目标 8409、Scheduler 监听 8400 时指向冲突字段。文件已改但进程未重启时不误报已生效。错误与审计无令牌。

### S1.5　分开派发清空与离线恢复

先读[维护状态](../../services/scheduler/src/seedrail_scheduler/rpc/maintenance_routes.py)，再用[格式判断](../../services/scheduler/src/seedrail_scheduler/store/runtime_schema.py)检查已停写的一致快照。只在隔离临时副本做同版重放，禁用业务进程、网络与外送。查状态不调用暂停、恢复或写入命令。

**J09、J10。** 格式 5 对要求 6、缺必要预写日志的快照均中止。完整副本与最后帧一致，源文件和旁文件未变。有预约或节点失联都不能称清空。已暂停、无绑定且所有节点清空，也要另验快照。核对检查前后的帧、容量和业务状态。

### S1.6　给脚本和交接留下可核实依据

在模拟与手册中只显示已有、已获权的非敏感声明，按模板版本和适用节点匹配。没有来源写未知。按[管理接口](../management-api.md)标清接收服务、身份、读取与写入影响、版本和失败处理。S9 再补生成的同版样例和实际安装演练。

**J11，回归 J12。** 两节点同名程序、换版和缺声明不串用。不探测凭据，不把声明当连通性证明。脚本示例区分预览和确认，禁止用旧响应自动重做业务动作。

### 阶段复核与回退

扩展[授权页](../../web/tests/account_desk.test.tsx)、[会话恢复](../../web/tests/session_recovery.test.tsx)、[目录判断](../../services/management/tests/unit/identity/test_folder_access.py)、[账号动作](../../services/management/tests/unit/identity/test_account_admin.py)、[库格式](../../services/scheduler/tests/unit/store/test_runtime_schema.py)和[维护状态](../../services/scheduler/tests/unit/rpc/test_maintenance_control.py)回归。记录授权前后差异、请求数和副本校验结果。关闭新增展示或诊断后仍保留服务端核权、会话隔离和并发保护。预览不可用时禁止绕过 J1 保存未经核对的改动。
