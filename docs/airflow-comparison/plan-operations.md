# 第 8、9 阶段　查清执行时段，核对运行环境

[总计划](development-plan.md) · [K 日常导航与图表](p2-navigation.md) · [N 安装与运行手册](p2-operations.md)

**先从已授权的原执行查到真实运行区间，再把这套查证方法用于安装和交接。** S8 覆盖 8 个细项、14 条验收，S9 覆盖 6 个细项、16 条验收。以下以 SeedRail 0.0.14 开发提交 `5153835` 为代码参照。合入前以目标分支实际接口复核。两个阶段均可独立于 L 交付，不要求业务程序修改、上报或接入通知。

## 第 8 阶段　S8　日常导航与图表

### 从哪一步开始

值班员看见某个 Worker 有两项任务，原先只能按派发记录翻历史。现在要回答“哪两项**实际同时运行**，哪一项只是迟报”。K2 已确认，给单节点或单组同时交付时间图和等价清单，一次最多 60 分钟。只取用户能查明的记录。

- [S1 的授权与失效处理](p1-access.md)必须能拦住换库、撤权和迟到响应。[S5 的执行定位](p1-locate.md)提供固定执行、返回位置和日志查找，[等待原因](p1-wait.md)与[完成时刻](p1-delivery.md)提供预约、启动和真实结束的解释。S8 只做读取和展示，不改变实例、派发和重试。
- [S4 的补登记](p0-history.md)、[S6 的修复](p1-scope.md)已区分全批、可见项和选中项。[S7 的版本追溯](p1-definition.md)已区分模板版本与实例版本。先核对操作来源能否回查。缺少可核实来源时保留未知，不等新增历史补录。
- K1 已取消。原 F149、F158 和 K01–K04 不进入排期。不新增首页、收藏、偏好接口、按账号写入或跨会话恢复。普通诊断沿用 [S6 的登记缺口](p1-gaps.md)。首次登录、空地址、链接直达和账号切换都走原导航。

### 开发顺序与合并条件

以下每步可以独立提交评审。先补反例，再改查询或组件。8.1 先采集改动前的性能数据，8.6 以相同条件复测。8.2 与 8.3 可按各自依赖并行，8.4 先于 8.5，时间图和清单一起对用户开放。

| 顺序与范围 | 接入位置与交付物 | 通过条件 |
| --- | --- | --- |
| 8.1　F160、F162。键盘与行列定位 | 在[顶栏](../../web/src/desk_workspace.tsx)提供当前焦点的快捷键帮助。在[行列标签](../../web/src/grid/grid_labels.tsx)分开排序和菜单，在[格子](../../web/src/grid/grid_squares.tsx)分开选格、详情和批次。用 D 的固定位置还原原行、日期与滚动 | K05–K07。Enter 只开一次，空格保留单击语义。日期菜单不改变排序，预计格只看来源。编辑器查引用、输入法和 Escape 保持原行为。键盘不能直接提交操作 |
| 8.2　F014、F165。组表折叠 | 在[原排序](../../web/src/grid/grid_order.ts)后、[已有折叠](../../web/src/grid/grid_folds.tsx)前按当前可见行建临时分段。用[分部加载](../../web/src/grid/grid_parts.ts)的来源、修订、权限标记约束复用。先不在动态跨组图分段 | K08–K09。主源失败、备用等待，折叠显示各 1 项，候选线仍可定位。重复折叠不重复计数。晚到计划不覆盖实例。刷新、切组、换库或撤权后无旧标签、浮层和计数，浏览器存储与服务端均无偏好写入 |
| 8.3　F170、F196。版本和修复批次 | 复用[登记标记](../../web/src/grid/grid_batches.tsx)、[版本比较](../../web/src/version_comparison.tsx)。在[总览批次查询](../../services/scheduler/src/seedrail_scheduler/rpc/overview_recoveries.py)按受理记录补可证实的原因，在[批次展开区](../../web/src/overview/recovery_list.tsx)加过滤及“下一异常” | K10、K16–K17。回看登记仍比 v0 与 v1，后来调权另比 v1 与 v2。批中重试仍失败，另行强跑成功不覆盖本批。撤权同步撤下节点、边和计数。再用下方的待停反例核对 |
| 8.4　F172、F175。授权时段查询 | 从[节点历史](../../services/scheduler/src/seedrail_scheduler/rpc/worker_activity.py)提取逐版本授权与改派识别。拟新增 Management `GET /v1/activity-window`，经[管理服务](../../services/management/src/seedrail_management/monitor/management_service.py)转入[受限查询](../../services/scheduler/src/seedrail_scheduler/rpc/management_routes.py)。返回获准派发和明确的缺证原因 | K11–K15 的服务断言。窗口含起点、不含终点。拒绝空窗、超过 60 分钟、节点和组同时指定。51 条获准数据分两页，先授权后分页，其他目录不影响计数。修订或权限改变时拒绝拼页 |
| 8.5　F172、F175。图表与清单 | 在[执行历史的派发记录](../../web/src/execution_outcome.tsx)、[Worker 页](../../web/src/worker_activity.tsx)与[组表](../../web/src/grid/task_grid.tsx)打开同一只读抽屉。按同一页数据同时绘图和列表。点行展示派发、启动、停止申请、结束及回报来源，关闭后回原派发 | K11–K15 的页面断言。改派按原序号，重试按原执行。不得默认跳到最新节点。缺可靠时刻不补零。无详情权看不到时刻。过期响应不能重绘旧记录。抽屉无停止按钮 |
| 8.6　F165。测量与渲染选择 | 复用[容量用例](../../services/management/tests/capacity/test_grid_capacity.py)及[浏览器用例](../../web/tests/browser_grid.mjs)。对照原版和当前实现，提交原始数据、差异、瓶颈判断与采用结论。仅在绘制成本占主导时再试视口渲染 | K18。完成下方对照，焦点、权限、证据关系和服务运行不退化。证据不足或无稳定收益时保留原有渲染，仍交付其余功能 |

### 实现边界与验收回放

**时间从哪来。** [执行详情](../../web/src/task_detail.tsx)已有 `usePinnedRun` 和派发复盘。[首派复盘](../../web/src/grid/dispatch_review.tsx)按帧定位条件，无法给出后来每次改派的运行区间。查询从 `assignments` 取运行库对应的执行号、派发序号、节点及派发时间。只在序号和节点匹配时关联该次[执行观测](../../services/scheduler/src/seedrail_scheduler/domain/execution_records.py)。按[实际启停统计](../../services/scheduler/src/seedrail_scheduler/rpc/overview_flow.py)核实进程树起止，另从 [OverviewIndex.receipts](../../services/scheduler/src/seedrail_scheduler/store/overview_index.py)取服务接受终报的时刻。不要从执行当前状态、收到时间或某页节点历史倒推实际区间。

| 独立回放 | 页面必须呈现 | 调度侧不变量 |
| --- | --- | --- |
| 12 月 21 日 UTC。行情 08:57–09:03。持仓 71 在 08:59 派发，09:01 启动，09:05 申请停止，09:06 失联。09:10 查询 09:00–09:20 | 行情从左端裁剪。持仓有起点无可信终点，重叠未核实，不能将 09:06 画成结束 | 状态仍待停止确认，原预约保留。打开、刷新、换时段不释放容量 |
| 09:14 收到可信的中断终报，进程树于 09:08 结束。再重复发送并传错序号 | 新观测实跑 7 分钟，同时运行 2 分钟，回报延迟 6 分钟。实条止于 09:08，虚线延至 09:14 | 已接受的终报在对应帧解除绑定。重复与错序均不能生成新业务结果 |
| [11 月 23 日失联回放](../runtime-grid.md)只有 `lost`。另测未受理后改派，同一执行有两个序号，之后自动重试得到新 ID | 不画失联到恢复的实条。旧节点只列未受理安排。保留同号不同派发及不同号重试，查询不跨库接续 | 旧记录、原重试时刻和首派依据保留。不能因时间图认为空闲就让其他任务提前运行 |
| 窗口开始恰好结束、正好在右端启动、跨越全窗、只有回报进窗、零时长事件 | 依次列左端点、留给下窗、裁剪整窗、单列回报、画点。只计算获准且有可靠起止的正长度交集 | 查询前后状态、唤醒队列、帧和订阅进度不变。观测时刻本身可变 |

**待停反例。** 在[整批修复](../../services/scheduler/src/seedrail_scheduler/runtime/cascade_recovery.py)中，第一项先自然结束，第二项仍有停止申请，筛选应只剩第二项待停。批次仍为 `waiting`。第二项停止后按原协议转 `refresh`，有证据可定位到第一项。`RecoveryRecord` 没有冻结每一项的失效原因，缺证时只能提示整批重核。结果已生效后沿 `find_attempt` 跟踪本批自动重试，不能替换为其他批次结果。

**性能复测。** 固定主机、运行库快照、浏览器、权限、规模和并发。预热后分别测 720 格的默认分页与单页、2,000 格单页及超过上限的截断，单读者与四读者各至少 30 轮。记录分部请求、首格可操作、连线完成、计划补齐、滚动丢帧和峰值内存的中位数与第 95 百分位，同时检查心跳和帧耗时。读取为主时不改渲染。试用屏外缓冲后，任一数据规模下无稳定收益，或键盘跨屏、证据线、撤权、心跳回归，立即退回原渲染。

**交付与回退。** 在[前端分部刷新](../../web/tests/grid/grid_parts.test.tsx)、[原批次](../../web/tests/grid/grid_batches.test.tsx)、[节点历史](../../services/management/tests/unit/monitor/test_worker_activity.py)、[修复批次](../../services/scheduler/tests/unit/rpc/test_recovery_overview.py)及[多账号](../../web/tests/browser_profiles.mjs)补断言。提交前后同一组数据的截图、时段参数与脱敏响应、焦点顺序、性能表和不变量核对结果。图表入口、表格附加项、试验渲染可分别关闭。关闭时撤下新浮层、请求与临时状态，保留原 Grid、批次、详情和节点历史。若新增读取索引，须可从已提交帧重建，不接入调度决策。

## 第 9 阶段　S9　安装与运行手册

### 先交付帮助和版本核对，再提供隔离演练

交接人先要知道一条命令会写到哪里、眼前运行的进程是哪一版、旧执行应按哪版手册处理。最后在独立目录跑一次随附样例，证明本机可以完成从提交到进程树终报的全过程。N1 已确认无选项先显示计划，检查模式不写入，显式运行才启动隔离服务。N2 已确认手册随登记来源固定编号和修订。

- 9.1、9.2 可以在 S8 绘制复测期间并行准备，使用 S1 的权限和凭据规则、S4 的补登记预览、S5 的日志读取语义。只解释并验证现有个人令牌的影响，不增加账号偏好、脚本订阅或浏览器发放入口。
- 9.3 需要 S1 的全局与局部健康授权边界。9.4 需要 S1 的受控接入声明、S2 的同轮评审和 S7 的历史版本定位。登记、调权和重试仍按原规则处理。手册不依赖 L 的命令示例。
- 9.5、9.6 使用已安装的同版组件和 9.3 的身份与观测。先核对 0.0.14 [安装验收](../acceptance-0.0.14.md)与[维护演练](../recovery-acceptance.md)。只有 9.5 能识别演练进程、目录、端口和服务身份后才开放 9.6 的真实启动。试验与生产运维流程分开。

### 开发顺序与合并条件

| 顺序与范围 | 接入位置与交付物 | 通过条件 |
| --- | --- | --- |
| 9.1　F211、F223。命令和交接说明 | 由 `lclang.cli` 复用[管理](../../services/management/src/seedrail_management/management_command.py)、[生成](../../services/seeder/src/seedrail_seeder/seed_command.py)、[调度](../../services/scheduler/src/seedrail_scheduler/rpc/service_command.py)、[执行](../../services/worker/src/seedrail_worker/worker_commands.py)入口。帮助写清目标、读取、导出、提交和真实启停作用。补一份列出完整授权范围与受影响脚本的交接单 | N08–N11。断网可看帮助。保留 `-o`、已有干运行语义和退出状态。导出文件与实际登记分开。令牌核对用只读请求，不重做任何业务 |
| 9.2　F236。构建期接口核验 | 从隔离测试采集同版脱敏响应，按版本生成读取与补登记预览样例。只校验单次执行、日志和历史预览三处。缺字段、空值、未知枚举、错误类型和运行库变更各有失败样例 | N14–N16。执行旧版只读、日志不完整、跨库续读、无确认值的历史预览均有正反断言。错样例不能发布。不生成提交代码，不向线上添加接口目录 |
| 9.3　F208。进程版本 | [总览数据](../../web/src/overview/overview_data.ts)和[运行健康](../../web/src/overview/overview_health.tsx)增加可展开的进程版本、观测时间和依据。服务端只投影全局可读的版本字段。局部账号继续走原摘要 | N05–N07。磁盘文件变化不改运行版本。断线标上次见到，拒绝握手不记在线。旧代迟报不能覆盖新代。区分握手被拒、库格式不兼容与无法核实。换权后响应体和页面均无多余信息 |
| 9.4　F235。历史手册 | 在[评审详情](../../web/src/config/review_detail.tsx)展示本轮引用变化，在[轮次与合并](../../services/management/src/seedrail_management/reviews/review_rounds.py)冻结已审引用。由[执行详情](../../web/src/task_detail.tsx)按登记来源打开只读侧栏 | N12–N13。旧任务始终查旧修订，新登记查本次批准版本。撤回时不能自动展示新版。未获授权时不返回标题、编号或正文。关闭手册后回原执行 |
| 9.5　F003。隔离演练检查 | 在管理命令注册拟新增的 `rehearse`。默认展示计划。`-o mode check` 检查安装版本、网页、候选端口及临时目录条件。`--dryrun` 优先退回检查。明示只运行内置样例 | N01–N02。仅查看、检查和干运行均不创建数据库或启动服务。占用端口、缺包、版本不符时给出原因。未隐式切换到同名程序或生产服务 |
| 9.6　F003。显式运行及退出 | 仅在 `-o mode run` 下新建临时根，执行一次隔离样例并验证清理。为[独立环境安装测试](../../services/scheduler/tests/installation/test_installed_desk.py)增加端口竞争、回执丢失、提前退出和残留检查 | N02–N04。抢占者保持不变。正常路径只有一笔有效提交、一个样例任务及其终报。完整退出后原进程、原库、登录状态不变。归属不明的对象列入残留报告 |

### 需要交叉核对的实现细节

**命令行为。** 测试账号同时持 UK 执行与 US 查看权。使用[原发放逻辑](../../services/management/src/seedrail_management/identity/access_store.py)和[账号记录](../../services/management/src/seedrail_management/identity/account_records.py)逐步验证，不把帮助文案当成实际保护。每步重建基准或明确前一操作造成的状态。

| 动作 | 真实账号效果 | 交接人需要验证 |
| --- | --- | --- |
| 重置密码 | 旧网页会话失效，个人令牌保留 | 脚本可继续按原授权读取。按现有规则重新登录 |
| 仅撤令牌 | 脚本旧令牌无效，网页授权保留 | 不应为了停脚本而停用整个账号 |
| 换发仅列 UK，对照完整换发 | 两次都替换原凭据与授权。漏列 US 使网页和脚本都失去 US 权限 | 原令牌无效，新令牌只在发放当次可见。丢失后先查状态，不能从审计或帮助取回明文 |
| 只改权、停用后重新启用 | 改权保留凭据。停用撤令牌和会话，重新启用不恢复旧凭据 | 停用期间拒绝发放，恢复后按原流程重新建立访问。既有业务和历史不受影响 |

**接口核验。** [旧执行投影](../../services/scheduler/src/seedrail_scheduler/rpc/runtime_access.py)允许 `instance_state=null`。样例不得把当前状态填成旧执行结果。[管理端](../../services/management/src/seedrail_management/monitor/management_service.py)从本次授权取得日志来源，[调度端](../../services/scheduler/src/seedrail_scheduler/rpc/scheduler_service.py)取块时复核。单次请求内换库可返回 `409 runtime_changed`。两次请求间换库，第二次可能成功但响应来源不同。两者都要停止读取，后者在拼接字节和推进偏移前丢弃。测试还要覆盖到尾但不完整。[历史预览](../../services/management/src/seedrail_management/seeding/historical_seeds.py)请求不带确认值，生成器拒绝带提交意图的输入。返回确认值不触发第二次请求。

**版本与权限。** [WorkerPulse](../../packages/contracts/src/seedrail_contracts/rpc_messages.py)已有发行号和协议号。[WorkerSessions](../../services/scheduler/src/seedrail_scheduler/rpc/worker_sessions.py)持有当前连接的 `pulse` 与过期的 `expired_pulses`。优先使用已核验的新代，失联时只展示本进程最后的有效观测。不可用的情况下留空。不要新增主动探测或用读取刷新心跳。只在[全局健康授权](../../services/scheduler/src/seedrail_scheduler/rpc/overview_health.py)满足时投影版本，[管理总览](../../services/management/src/seedrail_management/monitor/overview_service.py)补当前进程启动快照。严格握手仍需同版。新版文件替换与旧进程运行并存的例子不能构造成跨版本已连接。不得用整条心跳或配置作为页面响应。

**手册与版本。** 首版由管理服务保存经评审的手册编号、修订、候选全文标识和评审轮次。变更引用需要更新评审，合并时在同一事务保存新主线对应的引用。并行支线换轮不能继承失效的批准。按原登记证据确定模板 ID、主线版本及任务，取执行详情权、配置可见范围和文档许可的交集。仅显示受控静态内容。登记自 v7 的周五发布读手册第 3 版。周一激活 v8 指向第 4 版，周五同版重试和人工调权仍读第 3 版。来源无法核实时显示“未记录”，禁止同名回填或自动改指当前版本。隐藏入口不得影响原任务操作。

### 演练、发布与回退

1. **只在临时环境验收。** 按角色检查四个独立虚拟环境，再测共装。参考[安装工作区](../../services/scheduler/tests/installation/install_workspace.py)、[受控启停](../../tools/local_services.py)与[进程归属](../../tools/host_ownership.py)。生产命令不能导入 tests 或要求源码树存在。建立独立的调度库、管理库、Worker 目录、日志、凭据和浏览器配置。使用测试创建的占用端口与对照库，避免触碰实际业务。
2. **重新核对后才提交。** 端口检查和真实绑定之间仍可能被抢占。逐个核对本轮进程、监听与服务身份，任一无法证明就停止。单日样例只输出固定文本，仅接受退出码 0，禁用自动重试和接续。提交断线先查同一提交标识。只有拿到本轮进程树终报才报告运行完成。页首持续显示“演练库”与本轮编号，标记来自本次启动和服务身份。不能核实时标“环境未核实”。若无法隔离浏览器则不自动开页。
3. **先核实终报与在途，再清理。** 先停新增样例，按本轮身份核对工作、预约、待发终报和所属进程。服务未能正常关停、临时根存在未知文件、重解析点或持有关系不明时保留现场，列原因与路径。不得凭进程名、端口或目录名停止、删除其他对象。
4. **分开回退。** 可单独撤下版本面板、手册入口和客户端样例，保留已批准的版本引用。演练失败先禁用执行模式，保留只检查和[离线回放](../rehearsal/operations_lab.html)。关闭页面不能代替本轮收尾。原服务、凭据、已受理请求和运行库不做逆向恢复。

**阶段验收包。** 扩展[管理命令](../../services/management/tests/unit/test_management_command.py)、[账号存储](../../services/management/tests/unit/identity/test_access_store.py)、[节点会话](../../services/scheduler/tests/unit/rpc/test_worker_sessions.py)、[评审换轮](../../services/management/tests/unit/reviews/test_review_rounds.py)、[本机服务](../../services/scheduler/tests/integration/test_local_services.py)和[同版恢复](../../services/scheduler/tests/integration/test_maintenance_recovery.py)用例。提交脱敏交接矩阵、接口正反样本、安装清单和演练前后对照。S8、S9 均经[专用入口](../../services/scheduler/tests/run_tests.py)在临时目录顺序执行 unit、quality、integration、web。S8 保留轻量功能与浏览器对照，压力测试只在 main 上按需手动运行。S9 显式运行 installation，不能以默认套件替代。按[测试说明](../acceptance-0.0.14.md)记录实际执行版本、覆盖率和临时目录退出结果。以上均为实施时的通过条件。
