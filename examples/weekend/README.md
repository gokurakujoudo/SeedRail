# 周五持仓与周一报告

在空白示例库导入本目录的三份文件，先激活 [custody_positions](custody_positions.lclcfg) 和 [market_prices](market_prices.lclcfg)，再激活 [daily_reports](daily_reports.lclcfg)。每个组选择同一组合 UK。将 interpreter 设为 Worker 本机受信任 Python 的绝对路径。三个组只打印示例记录，stdout 输出任务名、组合与日期，stderr 输出 checked。

1. 在 2026-02-06 周五为 custody_positions 和 market_prices 各登记一次，包含接续 Seeder。两个组的周五 Seeder 各自创建周一的普通任务和 Seeder。周一的 Seeder 初态为 Paused，防止自动向后无限登记。周五以外直接手工登记的 Seeder 也会暂停。
2. 为 daily_reports 手工登记 2026-02-09 周一，保留普通任务即可。周一报告必须同时等周一行情和周五持仓。打开报告的首次派发记录，从其中一条关系回查周五的持仓执行。
3. 查看周一 market_prices 的 close。主行情成功时备用源还在暂停，所以只有主行情是放行依据。放行备用源使其成功，再废弃主行情。切换当前判定和首次派发，验证原先采用的来源不变。
4. 仅对周一 close 发起正常检查依赖的级联重跑。第二次执行应当采用备用行情。在执行历史点回第一次，核对两次依据和双路日志。强制重跑会绕过依赖，不能用来验证这一步。

本示例用同一个工作日日历跨过周末，不包含节假日安排。临时运行库的验收测试在 tests 下独立维护其配置，不读取这些文件。
