# SeedRail 0.0.13 · 本机 Web 监控台

从 Seeder 页发起[历史补登记](historical-seeds.md)。切换到[任务 Grid](runtime-grid.md)可核对接续来源和依赖，任务详情可比较不同版本。Worker 页点击节点名查看当前派发和历史。停止按钮只作用于选中的派发，收到停止确认后才释放槽位。

Management 直接提供登录页和业务 API。值班员可以追查周一估值在等哪一天的行情，查看获授权的执行日志，提交临时核对，或对当前任务实例执行人工操作。[配置管理](config-editor.md)包括模板文件、单文件编辑、版本比较、[配置 PR 与文件夹审批策略](config-reviews.md)。配置与运行独立授权。参阅[两种 Grid 和执行预览](runtime-grid.md)。

桌面监控台的顶部导航高 44 像素，单行标题和工具栏统一高 36 像素，控件高 28 像素。窄窗口允许操作栏折行，触屏保留较大的点击区域。任务、Worker、配置、Seeder 和请求页面共用 2、4、8、12、16 像素的间距。任务列表每行高 30 像素，Grid 的日期列宽 48 像素，任务行高 36 像素。列表、Grid 和详情可独立滚动，切换选中项时保留工作区。

## 安装和开通账号

登录页、改密页和监控台共用仓库根目录的 [SeedRail 标志](../seed-rail-logo.png)。构建器把原图随网页打入 Management wheel，运行时无需访问源码目录。

按[本机服务说明](local-rpc.md)安装同版本的 Scheduler 和 Worker，按[管理服务说明](management-api.md)准备独立的服务凭据和 `management.json`。在仓库根目录使用项目 Python 3.14 虚拟环境和已安装的 Node.js、npm 构建。前端依赖在根目录 `pyproject.toml` 中声明。构建器在临时目录安装依赖并打印实际版本，最后只保留 Management wheel。运行时无需 Node 服务。

```powershell
.\venv\Scripts\python.exe -IB web/build_monitor.py -o output C:/SeedRail/dist
.\venv\Scripts\python.exe -m pip install ./packages/contracts C:/SeedRail/dist/seedrail_management-0.0.13-py3-none-any.whl
$cfg = 'C:/SeedRail/management.json'
$desk = '.\venv\Scripts\seedrail-management.exe'
& $desk account -o config $cfg -o principal alice -o action password
& $desk account -o config $cfg -o principal alice -o action grant -o rights 'task_execute,one_off_task_execute'
& $desk serve -o config $cfg
```

如果同版本的纯 API 包已经安装，先用 `pip install --force-reinstall --no-deps` 安装构建出的 Management wheel。浏览器访问 `http://127.0.0.1:8402/`，端口以配置为准。只在受信任的本机使用。Cookie 不按端口隔离，不要把这个 HTTP 服务代理到公网。数据库包含确认所需的命令和环境变量，须限制操作系统文件访问权限。

管理员交互输入初始密码两次，长度 12 至 256 个字符。账号名沿用原 `principal`，保留任务归属和审计。新用户初始权限为空，已有用户开通登录时可跳过授权命令以保留原权限。普通用户首次登录和管理员重置后须先改密，改密成功后重新登录。网页中新建用户名和选择已有账号是两项独立操作。例如已有 Ann 时，输入 Anna 不会选中 Ann 或重置其密码。

| 管理动作 | 效果 |
| --- | --- |
| `account -o action password` | 设置或重置密码，注销该用户所有 Web 会话，保留个人令牌 |
| `account -o action grant -o rights 'task_execute'` | 替换整组权限，保留现有凭据。用 `none` 清空授权 |
| `access -o rights revoke` | 只撤销个人令牌。发放新令牌时指定的权限会同时用于 Web |
| `account -o action disable` | 禁止登录，注销所有会话，撤销个人令牌，保留历史 |
| `account -o action enable` | 允许使用账号密码重新登录，旧令牌和会话仍然失效 |

表中各命令均需提供 `-o config` 和 `-o principal`。不要把用户名重新分配给另一人。只向可以操作 Worker 账户的人授予 `one_off_task_execute`。正式和临时日志分别归相应执行权。内建账号 `admin` 通过本机命令设置密码，登录后仅管理其他账号，不能修改自己的权限或密码。完整权限表见[Management API](management-api.md)。

## 登录、锁定与换班

Management 使用 Argon2id 存储密码验证信息。一个用户名在 60 秒内连续验证失败 5 次会暂时限流。同一个浏览器可以保持多个账号登录，每人使用独立的 HttpOnly、SameSite=Strict 会话 Cookie。页面在标签存储中只记录一个随机引用，服务端核对该引用与 Cookie 的会话摘要。浏览器写入时还要检查主机、来源和当前页面的防伪令牌。脚本继续使用 Bearer，不能与浏览器会话混用。

在 `management.json` 顶层可设置 `idle_seconds`（默认 1800）和 `lifetime_seconds`（默认 43200）。例如 09:00 登录后无人操作，09:30 锁定。09:20 交互则空闲期限延至 09:50，最迟 21:00 仍须重新登录。键盘与指针操作节流上报，页面轮询、重连和查询日志不续期。锁定后卸载页面和缓存，已派发任务继续运行。右上角账号菜单可改密或退出。

- 直接打开新标签时，只有一个有效账号就进入该账号。有多个账号时先选择账号并输入密码。复制标签页会沿用原账号，并建立独立的页面绑定。
- 在右上角选择其他账号或添加账号，每次都要验证密码。取消或密码不正确时保留当前工作。切换成功后清空当前页面的草稿、弹窗、日志和缓存，回到新账号的首页。已提交的操作仍归原账号，切换不会撤销。
- 同一浏览器内，同账号的标签页共享空闲期限。退出一个账号会结束这个浏览器中该账号的会话，其他账号和其他浏览器继续使用。超时、退出或失效的标签页留在登录页，不会自动转入其他账号。改密会让所有浏览器中的该账号重新登录。
- 多账号功能适合可信任的本机浏览器。交接给另一位值班员前请退出账号，共用本机的不同人员可使用不同的浏览器配置文件。

## 从等待原因查到原始日志

1. 在“任务”中按业务日期段、任务组和实例状态筛选，每页 25 组。逐层展开任务组和任务 ID，按日期查看状态、更新时间、运行次数和版本。组行按权限提供模板、Seeder 配置和任务组 Grid 入口。实例行可打开详情、DAG 和依赖 Grid。列表显示观测时间和帧号。失联时旧数据标明过时并禁用操作。
2. 周一的估值若依赖周五行情，点击“候选上游”会定位到周五。未登记时保留原键并说明缺失。候选列表不代表实际使用的结果，实际证据请看选中执行的“首次放行证据”。
3. 在执行历史中固定执行编号。自动重试只提示新执行，切换编号后再看新日志。页面按运行库、执行 ID 和输出流读取原 Worker 的字节偏移，增量解码 UTF-8，保留最近 131072 个 UTF-16 代码单元。文件截断后点击“从头重读”。未派发的执行没有命令日志，页面不会向 Worker 轮询。执行详情分别说明进程丢失、运行超时、启动失败、日志写入失败和错过最晚启动时间。Worker 尚未建档时，只有仍在途的执行会继续轮询。已结束的执行若缺少 Worker 记录，页面会明确提示缺失。命令自行打印的秘密仍可能出现在日志中。
4. 在“Worker”分别看心跳、实际占用、预约和可新派容量。实际占用可能已包含在预约中。刷新页面不会解除存储故障。

## 临时任务、人工操作和恢复

在“新建临时任务”中逐项填写可执行文件和参数。可填写初态、标签、期待退出码、时间窗口、目录、环境、依赖、超时和重试。时间使用本机时区，超时与重试间隔单位为秒。期待退出码留空或 `[]` 时，命令在时限内正常退出即成功。可能产生重复写入的命令应慎用自动重试。

### 从具体执行复制命令

1. 在正式任务的执行历史中选定一次执行，点击“以此创建临时任务”。需要原目录的 `task_execute` 和 `one_off_task_execute`。Seeder 不提供此入口。执行仍在途中时先确认原命令已停止，若在等待自动重试，可先暂停以免同时写入。
2. 运行目录锁定为原任务所在目录。已填入所选版本的业务命令、业务日、Worker 标签、预期退出码和超时。允许调整参数，默认清空依赖和时间窗口、关闭自动重试，优先级采用临时任务默认值 2000。工作目录和环境变量需要自行核对，系统不会复制。
3. 核对命令并单独确认。Scheduler 登记前复核来源执行和当前状态。若原任务换版、增加执行、变更状态或人工修正，请返回详情重新核对。
4. 从执行历史可以按权限在两份任务间跳转。临时任务的成功、失败或取消都不改变原任务。要释放下游，先确认实际业务结果，再返回原任务检查当前版本和执行，填写说明后单独选择“人工确认成功”。原退出码和该次执行的原始结果仍会保留。

只有本人能核对未提交的完整参数，环境值在预览中隐藏。预览不占 Worker。Web 的一份预览只对应一笔请求。两页同时确认由管理库唯一键去重，另一页收到通知后重新读取服务端，也会在可见时每两秒补查。提交登记后历史与预览只显示摘要和回执。离线页已经显示的内容须在重连后才能更新。另建独立实例要选择“另建任务”重新预览。

暂停、恢复、直接放行、强制重跑、取消执行、跳过和废弃成功结果都作用于实例。选择历史执行只影响查看范围。同一版本内，取消会作用于当前重试。版本或运行库变化时拒绝旧操作。强制重跑创建新执行。取消等待 Worker 停止确认时仍保留容量，回执与最终执行结果分别展示。详见[调度语义](scheduler-runtime.md)。

“我的请求”展示本人最近 100 笔以及仍待核对、待停止的记录。连接中断时先查回执。只有原 Scheduler 确认没有受理，才允许本人明确重发原请求。浏览器不会自动重放写入。审计页可按用户、请求、任务、业务日期或执行 ID 查询。

## Web API 增量

下列路径均以 `/v1/` 开头。业务请求同时携带同源 Cookie、页面引用 `X-SeedRail-Tab` 和防伪令牌 `X-SeedRail-CSRF`。切换已有账号时也要传入原页面的绑定。

| 接口 | 行为 |
| --- | --- |
| `POST session/bind`、`GET session/accounts` | 为新页面建立独立绑定，或列出本浏览器尚有效的账号 |
| `POST session/login`、`GET session` | 登录或核验本人，返回权限、改密标志、防伪令牌、到期时间 |
| `POST session/activity`、`POST session/logout` | 记录前台交互，或结束本次会话 |
| `POST account/password` | 验证当前密码后更新并注销所有会话 |
| `GET temporary-tasks/previews/{id}`、`POST temporary-tasks/previews/{id}/confirm` | 查询本人预览或确认冻结内容，确认正文为 `{}` |
| `GET operations`、`GET operations/{id}` | 本人请求摘要、原决定与执行现状 |
| `POST operations`、`POST operations/{id}/reconfirm` | Web 人工操作需提供 `expected_source` 和 `expected_version`。重新确认的正文为 `{}` |

## 复验

在已安装 Edge 的 Windows 上使用下列入口。可用 `SEEDRAIL_BROWSER` 选择已安装的 Chromium 发行渠道。每套检查在 Python 临时目录中运行，清理后核验目录已删除。单独检查页面时附加 `-o suite web`。

```powershell
.\venv\Scripts\python.exe -IB services/scheduler/tests/run_tests.py
.\venv\Scripts\python.exe -IB services/scheduler/tests/run_tests.py -o wheel
```

浏览器用例实际启动三个服务，完成首次改密，检查跨日依赖，预览暂停的持仓核对命令并在第二页查看回执。恢复任务后核对两路中文日志，重启 Management 和 Scheduler，再强制重跑。测试以业务文件中的实际追加次数检查是否发生了多余启动。

## 当班修复与历史核对

[级联重跑](cascade-recovery.md)从普通任务实例出发。页面会区分已使用的派发依据、登记定义的候选上游和只供参照的任务。我的请求支持日期、操作、状态、业务日期、任务名称和请求 ID 筛选。点击列头排序，展开多行对照。日期选择器用于业务日期，日期段包括两端。日期时间输入使用本机时区，服务保存 UTC。
