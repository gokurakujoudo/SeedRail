# 从原报告查到实施阶段

[总计划](development-plan.md) · [在页面搜索功能或验收](development-plan.html#scope) · [最初取舍](decision-matrix.md)

原报告有 112 个进入三批设计的细项。每个 F 后接三位数字，点击可回到 Airflow 与 SeedRail 的原始比较。分项验收用字母加两位数字，例如 F01 是修复范围的一条测试，F001 是服务边界的功能编号。每个功能只计入一个主阶段，跨阶段复核见总计划。验收按组组织，多项功能可以共用一个业务案例。

- 保留 100 项，199 条验收。F014、F063、F089、F136 和 F237 等按最新边界执行。
- 取消 K01–04、L05、L06、L17、M01–22 共 29 条。L08、L09 已改为解释已有配置的实际依赖。
- P2 的 M 组整组撤销。下表保留原始问题和撤销原因，便于排查旧链接。已撤销部分不设后续阶段。

| 原编号 | 功能或本期范围 | 阶段 | 分项设计与验收 |
| --- | --- | --- | --- |
| [F057](comparison.html#F057) | 在配置里解释返回结果与放行条件，不验证产物 | [S2](plan-p0.md) | [A 放行条件 · A01、A05–A09、A12](p0-rules.md) |
| [F081](comparison.html#F081) | 核对跳过、人工成功及各类成功状态的传播 | [S2](plan-p0.md) | [A 放行条件 · A02、A05–A07、A10、A11](p0-rules.md) |
| [F107](comparison.html#F107) | 对照命令退出码如何影响下游 | [S2](plan-p0.md) | [A 放行条件 · A01、A03、A04、A08–A12](p0-rules.md) |
| [F127](comparison.html#F127) | 单项重跑先预览，默认不延期 | [S3](plan-p0.md) | [B 操作对象 · B05–B07、B11、B13](p0-target.md) |
| [F128](comparison.html#F128) | 直接放行与强制一次核对执行状态和修正次数 | [S3](plan-p0.md) | [B 操作对象 · B03、B04、B08、B10、B15](p0-target.md) |
| [F176](comparison.html#F176) | 打开历史执行时并列当前目标，转到当前才操作 | [S3](plan-p0.md) | [B 操作对象 · B01、B02、B09、B12、B14](p0-target.md) |
| [F191](comparison.html#F191) | 点击前说明影响对象、是否等待、是否保留执行和重试 | [S3](plan-p0.md) | [B 操作对象 · B03–B05、B08–B15](p0-target.md) |
| [F047](comparison.html#F047) | 区分原登记参数、当前激活主线和实例版本 | [S4](plan-p0.md) | [C 补登记 · C01、C02、C10、C17](p0-history.md) |
| [F068](comparison.html#F068) | 旧预览失效后核对变化，追踪原请求结果 | [S4](plan-p0.md) | [C 补登记 · C07–C12、C15、C17](p0-history.md) |
| [F188](comparison.html#F188) | 按日统计换版和待停，整批确认 | [S4](plan-p0.md) | [C 补登记 · C02–C08、C13、C14、C16](p0-history.md) |
| [F006](comparison.html#F006) | 用运行库和本次执行串联各段，按派发序号分行。注明各自观测时刻与缺失原因，保留分库写入 | [S5](plan-duty.md) | [D 执行定位 · D03、D10、D11](p1-locate.md) |
| [F019](comparison.html#F019) | 把版本、版内序号和 ID 写到标题。复制时只定位该执行，不传“最新” | [S5](plan-duty.md) | [D 执行定位 · D02、D04、D05](p1-locate.md) |
| [F031](comparison.html#F031) | 清单和详情并列业务日、最早启动与实际起止，明确筛选依据。未启动留空并说明原因 | [S5](plan-duty.md) | [D 执行定位 · D03、D06](p1-locate.md) |
| [F150](comparison.html#F150) | 从白名单字段生成可复制的本机链接。接收方独立登录和授权，去掉筛选、命令、会话和操作内容 | [S5](plan-duty.md) | [D 执行定位 · D04、D05、D15、D16](p1-locate.md) |
| [F153](comparison.html#F153) | 跨自然日常显年月日、时差，聚焦查看 UTC 和业务日。输入、日历及操作默认值不变 | [S5](plan-duty.md) | [D 执行定位 · D06、D16](p1-locate.md) |
| [F154](comparison.html#F154) | 每个数字注明统计对象和范围。“核对次数”展开授权明细，标出迟报、修正和时间未知 | [S5](plan-duty.md) | [D 执行定位 · D01、D02、D09](p1-locate.md) |
| [F157](comparison.html#F157) | 加实例名和身份值的精确或包含查找。授权、筛选后再分页，不搜索命令和其他参数 | [S5](plan-duty.md) | [D 执行定位 · D07、D08](p1-locate.md) |
| [F159](comparison.html#F159) | 新增“实例／执行”切换。执行可按业务日、实际起止、节点与原始结果查，返回原列表位置 | [S5](plan-duty.md) | [D 执行定位 · D01、D02、D08、D16](p1-locate.md) |
| [F163](comparison.html#F163) | 获权格加“人”或“改”角标，提示原始结果与修正时间。维持当前状态计数 | [S5](plan-duty.md) | [D 执行定位 · D09、D15](p1-locate.md) |
| [F173](comparison.html#F173) | 增加可比较的单次耗时和逐日样本。条件变更、缺时间、样本不足各自说明，不自动报警 | [S5](plan-duty.md) | [D 执行定位 · D03、D14](p1-locate.md) |
| [F179](comparison.html#F179) | 本地查找、上下一处、折行、暂停跟随。标清仅查当前片段，保留两条流和读取上限 | [S5](plan-duty.md) | [D 执行定位 · D12、D13、D15、D16](p1-locate.md) |
| [F183](comparison.html#F183) | 从所见执行预填有据可查的标识，返回原执行。全局审计和本人查询分路 | [S5](plan-duty.md) | [D 执行定位 · D05、D11、D15](p1-locate.md) |
| [F226](comparison.html#F226) | 时间线分列请求、实际结果与后续修正，拒绝也保留原因。受理停止不代表已经停止 | [S5](plan-duty.md) | [D 执行定位 · D03、D10、D11](p1-locate.md) |
| [F076](comparison.html#F076) | 展开当前阶段、可信起点和等待时长，允许按时长排序。缺起点标未知，不新增调度状态 | [S5](plan-duty.md) | [E 等待原因 · E01–E04、E07、E09、E18](p1-wait.md) |
| [F085](comparison.html#F085) | 改写为“按当前结果不满足”，列缺口及最晚启动。保留窗口内重新判断，无截止单列 | [S5](plan-duty.md) | [E 等待原因 · E02–E04、E10、E11](p1-wait.md) |
| [F089](comparison.html#F089) | 当前总览临时开启最晚启动提醒 | [S5](plan-duty.md) | [E 等待原因 · E03–E06、E17](p1-wait.md) |
| [F092](comparison.html#F092) | 待处理行并列触发执行、当前执行、剩余额度与下一次可评估时刻。区分无重试、重试已创建和被换版停止 | [S5](plan-duty.md) | [E 等待原因 · E01、E02、E07、E08](p1-wait.md) |
| [F110](comparison.html#F110) | 按可见派发列最后确认事实、最后心跳、进入待核实的时刻和时长，提供原节点查询入口 | [S5](plan-duty.md) | [E 等待原因 · E09、E12、E13、E17](p1-wait.md) |
| [F111](comparison.html#F111) | 提示超过排查时长，列原绑定、最后查询、是否有撤销证明。仅提示，无手工改派入口 | [S5](plan-duty.md) | [E 等待原因 · E12、E13、E15](p1-wait.md) |
| [F155](comparison.html#F155) | 异常数下钻到观测、最近正常与有据可查的影响项。不用休市无新帧断定服务中止 | [S5](plan-duty.md) | [E 等待原因 · E16、E17](p1-wait.md) |
| [F174](comparison.html#F174) | 逐层展示直接子项的要求、命中与未决数。区分此刻核对、首次派发与人工绕过，受限时不泄露票数 | [S5](plan-duty.md) | [E 等待原因 · E02、E10、E11、E17、E18](p1-wait.md) |
| [F197](comparison.html#F197) | 补节点、执行 ID、派发序号、所见状态与观测时刻。目标变化需重新选，不自动跟到下一次 | [S5](plan-duty.md) | [E 等待原因 · E14、E15、E17](p1-wait.md) |
| [F061](comparison.html#F061) | 确认框首行分别写明“只修正任务结论”和“申请再次执行”，分列原结果和外部影响 | [S6](plan-duty.md) | [F 修复范围 · F01](p1-scope.md) |
| [F116](comparison.html#F116) | 暂停前说明保留的重试时间及作用范围，恢复前显示预计去向 | [S6](plan-duty.md) | [F 修复范围 · F02](p1-scope.md) |
| [F121](comparison.html#F121) | 确认时显示可见下游对跳过的要求，撤回派发仍复核资格 | [S6](plan-duty.md) | [F 修复范围 · F03](p1-scope.md) |
| [F129](comparison.html#F129) | 加“排除运行中任务”，先列会断开的路径，再由值班员决定是否改变选择 | [S6](plan-duty.md) | [F 修复范围 · F07–F09、F14–F16](p1-scope.md) |
| [F130](comparison.html#F130) | 按业务日、状态、采用情况筛查，单列仅见于历史的关系 | [S6](plan-duty.md) | [F 修复范围 · F04–F06](p1-scope.md) |
| [F132](comparison.html#F132) | 列出延期适用范围、下次重试截止和原运行超时 | [S6](plan-duty.md) | [F 修复范围 · F10](p1-scope.md) |
| [F166](comparison.html#F166) | 标出已显示范围和计划缺失原因，允许缩小查询并返回 | [S6](plan-duty.md) | [F 修复范围 · F11](p1-scope.md) |
| [F167](comparison.html#F167) | 以所选格为起点，限定上游、下游、双向和层数 | [S6](plan-duty.md) | [F 修复范围 · F12](p1-scope.md) |
| [F171](comparison.html#F171) | 标明“仅定位”或“点击勾选”，同步已选数和最近变化 | [S6](plan-duty.md) | [F 修复范围 · F13](p1-scope.md) |
| [F189](comparison.html#F189) | 把观测时间、最晚启动和截止整点的例外放到确认按钮旁 | [S6](plan-duty.md) | [F 修复范围 · F02](p1-scope.md) |
| [F190](comparison.html#F190) | 跳过时分开解释单条条件和完整依赖，已派发记录单列 | [S6](plan-duty.md) | [F 修复范围 · F03](p1-scope.md) |
| [F192](comparison.html#F192) | 在完整预览中查“本次采用旧结果但未选”，可回图定位，确认时复述隐藏的已选项 | [S6](plan-duty.md) | [F 修复范围 · F05–F08](p1-scope.md) |
| [F021](comparison.html#F021) | 逐日标出身份、运行参数、有效值和本次取值来源。旧记录缺来源时写“原始来源未知” | [S6](plan-duty.md) | [G 登记缺口 · G05、G06](p1-gaps.md) |
| [F036](comparison.html#F036) | 按日历、登记键和在途回执查缺口，分开补普通任务与单日恢复接续 | [S6](plan-duty.md) | [G 登记缺口 · G01–G04、G09、G15、G16](p1-gaps.md) |
| [F043](comparison.html#F043) | 展开原执行对应的目标日进度、待停旧执行及已生效的新实例 | [S6](plan-duty.md) | [G 登记缺口 · G11、G12](p1-gaps.md) |
| [F064](comparison.html#F064) | 增加“查看未纳入日期”，分别说明休市、接续跨过和求值失败 | [S6](plan-duty.md) | [G 登记缺口 · G02、G03](p1-gaps.md) |
| [F065](comparison.html#F065) | 按实参组合归并日期，身份改变定位到具体日期并要求拆批 | [S6](plan-duty.md) | [G 登记缺口 · G05、G06](p1-gaps.md) |
| [F066](comparison.html#F066) | 可筛缺项、失败、人工干预和正在运行，核对仍取全批 | [S6](plan-duty.md) | [G 登记缺口 · G10、G16](p1-gaps.md) |
| [F069](comparison.html#F069) | 按日追踪实际待停、已确认和连带等待的新增项 | [S6](plan-duty.md) | [G 登记缺口 · G13–G16](p1-gaps.md) |
| [F186](comparison.html#F186) | 仅在新建手工 Seed 时允许从有权记录带入，展示改源或改组合后生成的键 | [S6](plan-duty.md) | [G 登记缺口 · G07、G08](p1-gaps.md) |
| [F016](comparison.html#F016) | 环错误按“谁等谁”给出业务日、原边、新边和可见引用位置 | [S7](plan-duty.md) | [H 定义与版本 · H09、H10](p1-definition.md) |
| [F020](comparison.html#F020) | 核对当前标量参数，暂不启用新增约束 | [S7](plan-duty.md) | [H 定义与版本 · H06、H07](p1-definition.md) |
| [F029](comparison.html#F029) | 区分初始跳过、人工跳过和接续跳过，显示暂停优先关系与下游要求 | [S7](plan-duty.md) | [H 定义与版本 · H08](p1-definition.md) |
| [F082](comparison.html#F082) | 在 A 的条件表对比失败组与仅退出码不符 | [S7](plan-duty.md) | [H 定义与版本 · H11](p1-definition.md) |
| [F083](comparison.html#F083) | 在同一条条件下切换双源完成顺序和可派发时点 | [S7](plan-duty.md) | [H 定义与版本 · H12](p1-definition.md) |
| [F106](comparison.html#F106) | 逐项展示空串、空格、工作目录和允许公开的环境覆盖键 | [S7](plan-duty.md) | [H 定义与版本 · H13](p1-definition.md) |
| [F135](comparison.html#F135) | 双向定位，分开“未激活”“未登记”“切换中” | [S7](plan-duty.md) | [H 定义与版本 · H01、H14](p1-definition.md) |
| [F136](comparison.html#F136) | 按登记记录和既有日志追溯命令版本 | [S7](plan-duty.md) | [H 定义与版本 · H15](p1-definition.md) |
| [F138](comparison.html#F138) | 补充本组接续、已登记待跑与在途对象，查询不联动停止 | [S7](plan-duty.md) | [H 定义与版本 · H16](p1-definition.md) |
| [F139](comparison.html#F139) | 按日期说明哪些字段实际生效，哪些只有文本变化，哪些无法比较 | [S7](plan-duty.md) | [H 定义与版本 · H02、H05](p1-definition.md) |
| [F146](comparison.html#F146) | 三列对照，指出哪些主线改动会被恢复为旧值 | [S7](plan-duty.md) | [H 定义与版本 · H02–H04](p1-definition.md) |
| [F177](comparison.html#F177) | 正式普通任务可按原实参和当前激活版再估算 | [S7](plan-duty.md) | [H 定义与版本 · H14](p1-definition.md) |
| [F199](comparison.html#F199) | 先看影响分组，再定位原字段，保留两侧遮蔽 | [S7](plan-duty.md) | [H 定义与版本 · H05、H17](p1-definition.md) |
| [F204](comparison.html#F204) | 确认和回执均区分以后登记与现有实例，链接待核对日期 | [S7](plan-duty.md) | [H 定义与版本 · H01、H16、H18](p1-definition.md) |
| [F018](comparison.html#F018) | 并列发布结果、目标、上游异常和缺项。禁止从单个末端或登记回执推断整组成功 | [S5](plan-duty.md) | [I 任务时效 · I01、I05、I10、I15](p1-delivery.md) |
| [F229](comparison.html#F229) | 用现有本机订阅串起失败、重试、最终未恢复、人工更正和恢复 | [S5](plan-duty.md) | [I 任务时效 · I06–I09、I13](p1-delivery.md) |
| [F231](comparison.html#F231) | 按组合和业务日试设完成目标，到点提示，缺观测标未知，迟报校正 | [S5](plan-duty.md) | [I 任务时效 · I01–I05、I11、I12](p1-delivery.md) |
| [F237](comparison.html#F237) | 用测试命令核对自然成功条件，无业务方接入 | [S5](plan-duty.md) | [I 任务时效 · I10、I14](p1-delivery.md) |
| [F001](comparison.html#F001) | 增加“影响的工作”和事实时间。本机诊断可在管理台失联时分别报告可核实的环节 | [S1](plan-foundation.md) | [J 授权与诊断 · J07、J10](p1-access.md) |
| [F009](comparison.html#F009) | 只读检查库格式和未结束事项。仅在隔离副本演练恢复。不做在线迁移、历史清理或停机操作 | [S1](plan-foundation.md) | [J 授权与诊断 · J09、J10](p1-access.md) |
| [F010](comparison.html#F010) | 本机诊断按字段显示来源和非敏感生效值，核对两端端口、节点名及默认值 | [S1](plan-foundation.md) | [J 授权与诊断 · J08](p1-access.md) |
| [F151](comparison.html#F151) | 细分拒绝、失联、换库以及请求结果不明。禁止失效缓存重新出现 | [S1](plan-foundation.md) | [J 授权与诊断 · J06、J12](p1-access.md) |
| [F209](comparison.html#F209) | 各动作先独立说明影响。增加是否已配置凭据的可见标记，不提供浏览器发放或重显 | [S1](plan-foundation.md) | [J 授权与诊断 · J04、J05](p1-access.md) |
| [F212](comparison.html#F212) | 同屏预览选中路径实际能做的操作、来源与改动前后差异。保留直接授权表 | [S1](plan-foundation.md) | [J 授权与诊断 · J01–J04](p1-access.md) |
| [F217](comparison.html#F217) | 只读呈现已登记的非敏感别名、责任方和适用版本。无声明显示未知，不解析业务凭据 | [S1](plan-foundation.md) | [J 授权与诊断 · J11](p1-access.md) |
| [F219](comparison.html#F219) | 每个示例标接收服务、调用者、影响、版本及重试方式。明确脚本支持边界 | [S1](plan-foundation.md) | [J 授权与诊断 · J12](p1-access.md) |
| [F014](comparison.html#F014) | 本页临时分段与跨段关系 | [S8](plan-operations.md) | [K 导航与图表 · K08–K09](p2-navigation.md) |
| [F149](comparison.html#F149) | 原对比主题 · 工作台 / 进入系统与切换页面 | 不做 | K1　不设个人首页或偏好 |
| [F158](comparison.html#F158) | 原对比主题 · 检索 / 收藏与解析错误入口 | 不做 | K1　不设收藏或偏好 |
| [F160](comparison.html#F160) | 顶栏按当前上下文列快捷键，定位现有控件，保护输入焦点 | [S8](plan-operations.md) | [K 导航与图表 · K05](p2-navigation.md) |
| [F162](comparison.html#F162) | 行名与日期另设菜单。区分已登记、预计和不可判断，不从菜单登记 | [S8](plan-operations.md) | [K 导航与图表 · K06–K07](p2-navigation.md) |
| [F165](comparison.html#F165) | 分段测量查询、首格、滚动和连线。只有绘制确实拖慢操作时才减少屏外渲染 | [S8](plan-operations.md) | [K 导航与图表 · K09、K18](p2-navigation.md) |
| [F170](comparison.html#F170) | 在格子和版本历史补来源及邻版入口，批次与当前分别定位 | [S8](plan-operations.md) | [K 导航与图表 · K10](p2-navigation.md) |
| [F172](comparison.html#F172) | 单节点或单组的有限时段图，精确到同一次派发。保留表格，暂不做全年热图 | [S8](plan-operations.md) | [K 导航与图表 · K11–K13、K15](p2-navigation.md) |
| [F175](comparison.html#F175) | 由指定派发进入原节点，返回仍看原执行。缺少可靠绑定不猜节点 | [S8](plan-operations.md) | [K 导航与图表 · K14–K15](p2-navigation.md) |
| [F196](comparison.html#F196) | 仅在展开区筛待停止、需重确认和失败，跳到下一异常，保持原汇总 | [S8](plan-operations.md) | [K 导航与图表 · K16–K17](p2-navigation.md) |
| [F012](comparison.html#F012) | 从同一份字段说明生成补全、诊断帮助与一致性用例，注明版本和例外 | [S10](plan-templates.md) | [L 配置检查 · L01、L02](p2-templates.md) |
| [F013](comparison.html#F013) | 按变量或函数汇总引用位置与实际字段变化，不能把相关性写成原因 | [S10](plan-templates.md) | [L 配置检查 · L03、L04](p2-templates.md) |
| [F015](comparison.html#F015) | 原对比主题 · 工作流定义 / 可复用的执行单元 | 不做 | L1　保留手写与复制 |
| [F034](comparison.html#F034) | 仅按已知参数对应关系标出处理区间、时区与传参位置 | [S10](plan-templates.md) | [L 配置检查 · L07](p2-templates.md) |
| [F063](comparison.html#F063) | 从已配置的依赖解释实际日期，不检查预期覆盖 | [S10](plan-templates.md) | [L 配置检查 · L08、L09](p2-templates.md) |
| [F148](comparison.html#F148) | 同一条宽松规则在模拟、评审、登记核对中给出一致提示 | [S10](plan-templates.md) | [L 配置检查 · L10、L11](p2-templates.md) |
| [F178](comparison.html#F178) | 按激活版跨模板筛选重试、退出码和依赖条件，动态值单列 | [S10](plan-templates.md) | [L 配置检查 · L12](p2-templates.md) |
| [F200](comparison.html#F200) | 从配置目录查指定版本的最近正式检查、缺失证据和阶段，避免把历史通过用在新版本 | [S10](plan-templates.md) | [L 配置检查 · L13、L14](p2-templates.md) |
| [F203](comparison.html#F203) | 沿用所选情景的日历换日期或移除参数覆盖，先比较输入再保存 | [S10](plan-templates.md) | [L 配置检查 · L15、L16](p2-templates.md) |
| [F234](comparison.html#F234) | 原对比主题 · 开发接口 / 新增任务类型与模板语法 | 不做 | L1　不做命令示例库 |
| [F050](comparison.html#F050) | 原对比主题 · 结果交换 / 传递小型任务结果 | 不做 | M1–4　整组撤销 |
| [F055](comparison.html#F055) | 原对比主题 · 资产建模 / 声明输入、产物与生产者 | 不做 | M1–4　整组撤销 |
| [F091](comparison.html#F091) | 原对比主题 · 运行时限 / 整次运行的最长时长 | 不做 | M1–4　整组撤销 |
| [F094](comparison.html#F094) | 原对比主题 · 自动重试 / 指数退避与不同异常的策略 | 不做 | M1–4　整组撤销 |
| [F099](comparison.html#F099) | 原对比主题 · 断点续作 / 业务步骤检查点跨尝试存活 | 不做 | M1–4　整组撤销 |
| [F120](comparison.html#F120) | 原对比主题 · 暂停与放行 / 连续多轮失败后自动暂停 | 不做 | M1–4　整组撤销 |
| [F239](comparison.html#F239) | 原对比主题 · 业务系统 / 数据血缘和外部目录 | 不做 | M1–4　整组撤销 |
| [F240](comparison.html#F240) | 原对比主题 · 业务系统 / 通知渠道 | 不做 | M1–4　整组撤销 |
| [F003](comparison.html#F003) | 保留离线故事，另加只跑随包样例的隔离演练 | [S9](plan-operations.md) | [N 安装与手册 · N01–N04](p2-operations.md) |
| [F208](comparison.html#F208) | 同一区域展开“进程版本”，逐行核对来源、时刻和兼容依据 | [S9](plan-operations.md) | [N 安装与手册 · N05–N07](p2-operations.md) |
| [F211](comparison.html#F211) | 帮助与交接单分别列脚本、网页、目录影响及验证顺序 | [S9](plan-operations.md) | [N 安装与手册 · N08–N10](p2-operations.md) |
| [F223](comparison.html#F223) | 每条帮助显示对象、目标、读写后果和失败后的下一步 | [S9](plan-operations.md) | [N 安装与手册 · N11](p2-operations.md) |
| [F235](comparison.html#F235) | 依登记时冻结的引用展示经评审的手册。标题与正文使用同一授权 | [S9](plan-operations.md) | [N 安装与手册 · N12–N13](p2-operations.md) |
| [F236](comparison.html#F236) | 只对两个读取和一个预览进行离线契约检查，验证旧客户端能否正确解释新响应 | [S9](plan-operations.md) | [N 安装与手册 · N14–N16](p2-operations.md) |
