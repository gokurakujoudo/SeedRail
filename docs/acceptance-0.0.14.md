# SeedRail 0.0.14 · 本机验收

本次在一个版本中交付派发复盘、同版恢复和容量测量。实际部署边界为原生 Windows、Python 3.14、同机多进程。运行库格式升级到 6，请为本版创建独立的空目录，保留原版全部数据库和业务日志。无需将历史部署迁入本版。未经验证的多机、Linux 进程树和混版升级不在本次验收范围内。

| 值班问题 | 证据与操作 |
| --- | --- |
| 周五估值的备用源周一才成功，能否知道周五凭什么放行 | [首派观察、条件树与逐次追溯](dispatch-review.md) |
| 派发确认丢失、进程中断或维护重启后，哪些业务会继续 | [故障演练和同版维护](recovery-acceptance.md) |
| 集中到期、日志量和查询并发会如何影响调度 | [测量参数、实测区间和限制](capacity-report.md) |
| 怎么验证身份参数、跨日自举和配置审批 | [0.0.13 既有行为回归](acceptance-0.0.13.md)、[配置评审](config-reviews.md)和[Seeder](seed-handoff.md) |

## 构建与独立安装

在仓库根目录使用 conda 的 py314 环境建立项目 venv。已有环境只需安装缺少的开发依赖。Web 构建需要 Node 与 npm。安装机器使用 wheel 内置的静态文件，无需 Node。

```powershell
conda run -n py314 python -m venv venv
.\venv\Scripts\python.exe -m pip install "./services/scheduler[dev]" ./packages/contracts ./services/management
.\venv\Scripts\python.exe -IB web/build_monitor.py -o all_roles -o output C:/SeedRail/dist-0.0.14
```

完整构建以空目录为目标，编译前端、打包本地五个 wheel，解析 Windows 环境实际需要的第三方 wheel，并生成 dependency-inventory.md 和 notices。依赖清单描述本次构建结果。开发依赖仍由 pyproject.toml 管理。许可证仅列包的声明及随附文件，未声明和多重许可的条目应另行核对。

在目标机器的空白 Python 3.14 环境中按角色选装。以下示例让三个服务和 Seeder 共用一套独立运行环境。每台开发机只需创建一次目标目录。

```powershell
conda run -n py314 python -m venv C:/SeedRail/0.0.14/venv
$python = 'C:/SeedRail/0.0.14/venv/Scripts/python.exe'
& $python -m pip install --no-index --find-links C:/SeedRail/dist-0.0.14 seedrail-scheduler seedrail-worker 'seedrail-management[config]' seedrail-seeder
& $python -m pip check
```

单独安装时在不同 venv 中分别指定下表包名。通过同一个离线目录解析共享的 seedrail-contracts 和第三方依赖。各入口用 `--version` 核对，均应为 0.0.14。

| 安装名 | 用途 |
| --- | --- |
| seedrail-scheduler | 调度进程和受限维护命令，使用独立 SQLite 运行库 |
| seedrail-worker | 执行节点、进程树和日志，需独立工作目录 |
| seedrail-management | 监控、Web 与授权。需要模板预览、配置和自动接续时使用 seedrail-management[config] |
| seedrail-seeder | 离线求值、显式提交和自动接续命令。由 Worker 运行接续命令，无需另起常驻服务 |

## 新目录初始化与同版重启

1. 按[服务配置](local-rpc.md)、[管理端配置与权限](management-api.md)以及[维护说明](recovery-acceptance.md)在源码以外设置配置文件、独立凭据、端口和路径。本机三个服务监听回环地址。数据库首次打开时初始化。模板用独立 SQLite 版本库。生产配置、令牌和数据库均不写入源码仓库。
2. 用[本机启停脚本](../tools/local_services.py)启动 Scheduler、Worker 和 Management，检查节点已完成对账，再按[账号与登录](web-monitor.md)建立账号。初始账号没有隐含的业务权限。操作员和审批人分开授权。
3. 首次导入的 main v1 未激活。检查草稿、模拟、评审和合并的激活选择，核实接续会读取的版本。首次 Seed 先确认业务日、参数、任务清单和接续范围。可使用[持仓、行情和报告的周末示例](../examples/weekend/README.md)手动演练。[安装测试](../services/scheduler/tests/installation/market_rehearsal.py)另行构造数据，核对周一的报告是否引用周五的持仓。
4. 整套更新先停派并核清在途业务。待停机后将配置、三个服务的数据库、Worker 工作目录和业务日志作为同一停机点保存。离线还原时复用同版程序、原绝对路径和连接设置。若原进程仍在写入、运行库身份不符或外部业务结果未经核实，保持停派。核验旧日志、执行证据、在途回执和 Worker 身份后显式恢复。

## 可复现检查

所有测试从项目入口进入独立 Python 临时目录。下列命令依次运行，避免把并发编译的 CPU 消耗计入容量基线。

```powershell
$runner = 'services/scheduler/tests/run_tests.py'
.\venv\Scripts\python.exe -IB $runner -o suite unit
.\venv\Scripts\python.exe -IB $runner -o suite quality
.\venv\Scripts\python.exe -IB $runner -o suite integration
.\venv\Scripts\python.exe -IB $runner -o suite web
.\venv\Scripts\python.exe -IB $runner -o suite recovery
.\venv\Scripts\python.exe -IB $runner -o suite installation
.\venv\Scripts\python.exe -IB $runner -o suite capacity
```

省略 suite 顺序运行前四项。涉及崩溃、启停、派发和回执恢复时加跑 `recovery`。阶段验收依次运行全部七项。原有集成用例分布在日常集成、故障恢复和容量测量三处。只复测 Grid 和总览的性能时用 `-o suite capacity -o match views`。每次 pytest 运行都按准备、执行、清理的合计时间列出最慢的 20 项，参数化用例分开计时。Suite elapsed 还包括准备工作区和清理临时目录的时间。

安装验证在四个空白 venv 中分别检查依赖，再创建第五个环境共装。持仓组按自然日接续到周六，行情和报告按工作日接续到周一。周五只登记报告组的 Seeder。演练核查报告的两路日志和真实输入，切回行情旧版，停派，离线复制整套目录，在原路径还原后核查授权和证据。测试自行创建账号和本地端口，运行结束清除环境。空白 venv 不等同于重装 Windows。

[GitHub Actions](unit-coverage.md) 检查 Python 单元测试的语句及分支覆盖。其余本机实测结果、复测记录和未验证项随 PR 一起提供。

## 本轮复审与实测

本机环境为 Windows 10 和 Python 3.14.7。演练创建独立账号、回环端口和空白数据库，不读写已有部署。验收时特别核对以下容易误判的场景。

| 操作 | 核对结果 |
| --- | --- |
| 两个下游先后观察同一笔行情 | 第一次看到 Running，第二次看到 Success。共享节点标出状态差异，各自的放行依据仍然独立。 |
| 只授予行情状态查看权，同时允许查看估值执行明细 | 估值详情和 Grid 不给出行情执行编号、修正次数或实际采用标记。更深层受限时仍可读中心有权核实的条件。 |
| 替换服务配置，或上一轮停机尚未结束 | 拒绝拿另一套部署的清空回执停旧 Worker。存在未完成的停机请求时拒绝补启动。 |
| 业务主进程退出，子进程仍运行 | 读取主退出码后才在测试中推进超时时钟，确认超时结束整棵进程树。实际服务的超时规则保持原样。 |
| 强制终止 Scheduler，立即打开运行库 | 只有首次读取库版本遇到 `SQLITE_IOERR_TRUNCATE` 才关闭连接并有限重试。若原文件消失就停机，不创建替代库。进入设置或写入阶段后遇到相同错误，直接报告故障。 |
| 已合并 v2，重新激活 v1 | 提交当前头 v2 和目标 v1 两个标识。只提交 v1 作为当前头会触发 main_changed，防止旧页面覆盖新提交。 |
| 完整离线还原 | 还原后仍然停派。原账号能按目录读取报告，行情当前主线为 v2、激活 v1，周一报告可查周五的持仓和周一的行情，stdout 和 stderr 与原目录一致。 |

本机首轮通过 613 项 Python 单元测试，语句与分支均为 100%。修订后另行核对 9 项目录权限和依赖复盘回归。运行库新增 5 项测试，分别覆盖重连成功、持续故障、其他读错误、设置日志模式失败和文件被移走。完整套件共 618 项，最终覆盖率以 PR 对应提交的 Windows CI 为准。结构检查通过 345 项。前端新增的五个复盘与计划实现文件在 Grid 专项检查中语句、分支和函数均为 100%。本机脚本用独立进程演练，未单独统计其分支覆盖率。
