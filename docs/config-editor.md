# SeedRail 0.0.13 · 任务组模板的单文件版本管理

一个任务组模板是一份独立的 `.lclcfg` 文件。Management 按 `task_group_template_id` 分开保存，行情组和估值组各有自己的 `main`，同名支线也互不干扰。修改行情时无需读取、验证或合并估值组。版本库使用 Management 的 SQLite 数据库，无需 Git、配置仓路径或网络连接。

## 版本与权限

| 对象 | 谁能操作 | 保存结果 |
| --- | --- | --- |
| 新建模板 | 配置编辑者填写组 ID | 系统创建未激活的 `main · v1`，初始文件含组 ID 和 `enabled: False`。从 main 新建支线后再填写任务 |
| 从文件导入 | 目标目录的编辑者导入新组 | 自动建立只读的 `main · v1`，初始未激活。不能指定版本号或覆盖已有组 |
| 命名支线 | 具有配置权限的用户可查看和比较，编辑者可复制，只有创建者能覆盖或删除 | 每条支线只保存一份内容，使用自定义名称，没有版本号。覆盖会替换原内容 |
| 编辑区 | 当前页面 | 输入、载入和比较均不会自动写库。离开前请保存需要保留的内容 |

按[本机 Web 安装说明](web-monitor.md)安装 Management 网页包，模拟和文件导入还需同版本 Seeder。未配置 Git 也可以使用。生产监控和配置权限独立。给已开通的账号授权时注意，以下命令会替换整组权限。

```powershell
.\venv\Scripts\python.exe -m pip install ./packages/contracts ./services/seeder
.\venv\Scripts\seedrail-management.exe account -o config C:/SeedRail/management.json -o principal alice -o action grant -o rights task_group_config_edit
```

`task_group_config_view` 可以阅读、比较和模拟获授权目录内的配置。`task_group_config_edit` 包含这些权限，还能整理公共目录、创建和操作自己的支线。管理员也不能覆盖或删除他人的支线。备份时保留 Management 数据库，使用操作系统权限限制访问。

## 模板文件

打开“配置”先看到文件夹树和当前目录。有目录编辑权的用户可以新建子文件夹、给当前目录改名，或在目录为空时删除它。根目录不能改名或删除。任何人都不能移动目录或跨目录移动任务组模板。

新建或导入时选定模板目录。例如在“行情 / 伦敦”创建 `pricing.lclcfg` 后，把“伦敦”改名为“英国”，模板仍属于原文件夹。目录 ID、父子关系、权限继承、审批策略、开放 PR 和任务归属全部保持不变。目录不能用来区分两个同名模板，也不参与任务实例 ID 或依赖计算。

## 从第一条支线开始

1. 在目标文件夹点击“新建模板”，填写模板 ID `pricing`。系统打开只读的 `main · v1`，当前未激活。点击“从 main 新建支线”，输入“伦敦”。
2. 将[行情组示例](seed-handoff.md)填入编辑区，保留相同的组标识。**覆盖保存**只更新“伦敦”这一份内容。未完成的内容也能保存，所有拥有配置权限的人都能看到。
3. 需要保留两份时，点击**另存为新支线**并输入新名称“纽约”。复制的是当前编辑区的文本，包含未保存修改。两条支线都以本模板 main 为起点，互相没有父子关系。删除“伦敦”不会影响“纽约”。
4. 查看他人的支线时可以另存为自己的草稿。支线名在同一模板中忽略大小写后必须唯一，不能叫 `main`。更换模板后可以复用同名支线。
5. 删除时选择本人支线，核对确认框中的名称。如有关联的开放 PR，确认后一起关闭，保留已提交的源码与评审记录。删除会丢弃支线内容和当前未保存修改，保留模板身份、其他支线以及审计记录。覆盖前如需保留旧内容，请先另存。

## 从文件导入并比较

1. 编辑者在目标目录点击“导入模板”，选择 UTF-8 编码的 `.lclcfg` 文件。系统优先读取 `task_group_template_id`。省略时，`pricing.lclcfg` 的模板 ID 为 `pricing`。两个目录里的同名文件也会冲突。请在第二份文件中显式指定另一个 ID。首次登记后，支线、主线、模拟和历史回看都使用这个固定 ID。
2. 导入后只读打开 **main · v1**。未激活表示没有发布到生产。文件中的 `enabled` 控制 Seeder 是否跳过该组，与发布状态无关。导入时只检查文件语法、组标识和开关，不执行命令。用“检查并预览”验证具体业务日。
3. 点击“从 main 新建支线”，命名为“改用备用行情源”。把 `parameters.source.default` 从 `"exchange"` 改成 `"backup"`，点击“覆盖保存”。
4. 点击“版本与比较”。主线版本按编号从上到下连成一条线，分别标出最新版本和生效版本。审批人可以在“生效主线”里切换到任意已合并版本或停用，后续 Seed 读取新选择，已登记任务保持原样。未合并支线在同一张图中分叉。已合并支线不单列，合并说明随新主线版本展示。每个版本或支线只占一个节点。点击行右侧的 PR 编号可查看该版本的合并记录或该支线的开放评审。未保存的修改标在当前支线上，仅本页可见。打开刚保存的支线时，默认左侧是 main，右侧是该支线。点击“比较版本”即可看到改动的那一行。

## 查看、载入与比较

打开文件后，在“当前版本”切换源码。绿色“编辑模式”表示正在编辑自己的支线，蓝色“只读模式”用于主线、他人的支线或比较。要将“伦敦”的内容用于“纽约”，先打开自己的“纽约”，从“载入版本”选择“伦敦”，再点击“载入编辑区”。核对后点击“覆盖保存”才会更改“纽约”。已载入的来源保持不变。

左右两侧可独立选择图中的版本。有本地修改或内容冲突时，还能选择本页编辑区。可以交换方向，切换并排或统一差异视图。点击“退出比较”回到版本图，点击“返回源码”回到原文件。两步都保留当前草稿和支线说明。

## 在编辑器使用 LCL

打开主线或支线后，左侧**文档大纲**把组定义、参数、中间变量和 Seeder 各列为一个条目。单击条目直接跳到该段第一处声明并短暂高亮。移动光标或滚动源码时，大纲会定位到对应条目。只有「任务」可以展开，按名称逐个跳转。窄窗口下也可收起整栏。编辑和只读模式都支持定位。`tasks.prices.argv` 中的任务名 `prices` 用蓝色粗体显示。紫色粗体表示内置类型及 `parameters.<name>.type` 的类型名。`calendars` 是命名空间，`calendars.ALL_WEEKDAYS` 是日历值，两者和 `business_calendar`、日历工厂函数一样用普通的内置符号颜色。编辑、并排及统一比较中的行号保持单行。

用 **Ctrl+F** 查找，用 **Ctrl+H** 替换。查找选项和替换操作分别与所在行的输入框对齐。

在 `as_of_date=previous_day(calendars.ALL_WEEKDAYS, as_of_date)` 中，等号左侧的 `as_of_date` 是命名参数，右侧才引用本次 Seed 的业务日期。鼠标悬停时，只有右侧显示业务日期的说明。

每个参数第一条声明和每个中间变量上方显示当前文件中的引用次数，包含尚未保存的修改。同一行引用两次会列出两个不同列号。点击计数或在变量上按 **Shift+F12** 展开引用列表，用方向键选择，按 Enter 或点击一项跳到对应位置。按 **Esc** 收起，跳转后按 **Alt+←** 可回到定义。

例如，按住 **Ctrl** 点击 `f"{portfolio}-{label(book=portfolio)}"` 中的任一 `portfolio` 可跳到参数的第一行。这里只计两次 `portfolio` 和一次 `label`。`book=` 指定传给函数的参数名，即使组里也声明了 `book`，它也不会计入组参数引用。函数体内的同名形参会定位到该函数的形参声明。在同一个参数的后续声明行上，光标放到参数名时也能用 **Shift+F12** 查看引用，声明本身不计入次数。普通字符串、注释和 `f"{{portfolio}}"` 中的字面文本均不会计入。

表达式里的字符串可以与外层 f-string 使用相同的引号。例如，`f"{label(book="UK")}/{portfolio}"` 中只有 `label` 和 `portfolio` 能跳转。`"UK"` 是传给函数的文本，即使换成 `"{UK}"` 也不会触发变量检查。

在自己的支线点击**格式化**，Management 将当前编辑区送到本机 Seeder 子进程，仅解析源码，不执行表达式。格式化会把组定义放在开头，随后是参数、中间变量、Seeder 和逐个任务，段间留一个空行。任务、参数及其字段按首次出现顺序整理。注释随声明保留，字符串与 f-string 保留原文。目标行宽为 100 列，过长的字面量和注释允许超出。未超长的表达式保留手工换行。长列表、字典和参数表按括号和当前层的逗号展开，外层括号单独占行，每级缩进四个空格。紧凑的子项保持在一行。再次格式化可以重新整理旧版按列宽切碎的表达式。LCL 1.1.4 的配置文件在括号内也需要续行反斜杠。例如下方的行情采集命令。

```lcl
demo: (name, book, day) -> \
    [ \
        "python", \
        "-c", \
        "import sys; print('Quote validation', *sys.argv[1:])", \
        name, \
        book, \
        f"{day}" \
    ]

tasks.prices.argv: demo(task_id, portfolio, as_of_date)
```

排版后会重新解析，逐键核对表达式。语法不完整、存在外部引用、出现重复键或无法确认语义相同时保留原文。若等待期间继续输入，系统会保留较新的编辑内容。格式化成功后可按 **Ctrl+Z** 一步撤销。只有点击保存才会更新支线。版本比较与评审仍显示保存时的原文。

每个完整键只能声明一次，包括自定义变量。例如 `tasks.prices.argv` 和 `tasks.backup.argv` 可同时出现。再次写入 `tasks.prices.argv` 时，红色波浪线会标出重复处并指出第一处行号。半成品仍可保存。启用模板在模拟、正式检查和 Seed 前检查重复键。禁用模板仍在编辑器内标红，Seeder 只检查组标识及开关后跳过任务。

普通任务和 Seeder 分别用 `tasks.<name>.priority` 和 `seeder.priority` 设置派发优先级，缺省为 3000，范围为 0 至 9999 的整数。0 是有效值。可以用 LCL 表达式计算，按 Seed 时求值结果校验。具备派发条件的任务按优先级从大到小等待空位，已派发的任务继续执行。

在 `tasks.prices.` 后查看任务字段，输入 `calendars.` 或按 `Ctrl+Space` 查看补全。悬停在字段或变量上可查看含义和推断类型。下例在组内声明日历和函数，任务将自己的日历与日期作为参数传给函数。

```lcl
settlement: calendars.ALL_WEEKDAYS.minus(calendars.MONDAYS)
seeder.business_calendar: settlement
seeder.not_before: at_time(as_of_date, "18:00+08:00")
seeder.argv: seed_next(next_seeder_date)
prior: (cal, d) -> cal.prev_bd(d)
tasks.prices.argv: ["prices", f"{prior(settlement, as_of_date)}"]
tasks.prices.skip_when: settlement.this_or_next_bd(as_of_date) != as_of_date
```

组级表达式不能直接读取 `business_calendar` 或 `as_of_date`。`skip_when` 在 [Seed 时求值](seed-handoff.md#三个日历如何配合)，可在正式检查或个人试跑中比较不同业务日期的结果。

当 `portfolio` 声明为 `str` 时，悬停在前例的 `demo` 上会看到 `callable(name: str, book: str, day: date) → list[str]`。编辑器根据函数体中的类型要求和模板中的调用推断签名。调用 `demo()` 会标出缺少的三个参数。输入 `prior(settlement, 1)` 时，编辑器会指出第二个参数需要日期。参数有默认值时可以省略。代码中出现多种合法调用时，可看到联合类型。

悬停在字段上能看到实际推断结果。若与字段约束不同，还会单独列出字段类型。例如 `tasks.prices.env: {"PORT": 8080}` 推断为 `dict[str, int]`，字段要求 `dict[str, str]`。列表、字典、元组、集合可嵌套。无法判断的类型显示为 `unknown`，动态解包的参数数量留给 Seeder 模拟校验。标红不阻止保存草稿。类型分析、补全和悬停均在浏览器内完成。

## 写依赖和查找上下游

假设行情组 `pricing` 按组合区分实例，`portfolio` 是身份参数，`source` 只控制行情来源。以下是可放入 `pricing.lclcfg` 的声明片段。

```lcl
identity_parameters: ["portfolio"]
parameters.portfolio.type: "str"
parameters.source.type: "str"
parameters.source.default: "exchange"

tasks.collect.argv: ["quotes", portfolio, source]
tasks.validate.argv: ["validate", portfolio]
tasks.validate.depends: tasks.collect(required=status.Success)
tasks.publish.argv: ["publish", portfolio]
tasks.publish.depends: tasks.validate
```

组合 `"UK"` 对应 `pricing("UK")`，发布任务 ID 是 `pricing("UK").publish`。改用备用源时仍是同一组。无身份参数的组也保留括号，如 `rates()`。参数顺序、类型和值都影响 ID。字符串 `"1"` 和数字 `1` 指向不同的组。旧的两个 ID 模板字段和字典形式的依赖已移除。

在估值组中，可以把“持仓已到且主、备行情至少一路可用”写成下面的表达式。每个任务默认引用本业务日。第二行示例中的前一工作日按行情组自己的接续日历计算。

```lcl
tasks.nav.depends: tasks.positions & (groups.pricing(portfolio).publish | tasks.backup)
tasks.carry.depends: groups.pricing(portfolio).publish( \
    as_of_date=groups.pricing(portfolio).seeder.business_calendar.prev_bd(as_of_date) \
)
```

- `&` 要求两项都满足，`|` 任一项满足即可。`at_least(2, tasks.a, tasks.b, tasks.c)` 至少满足两项，`exactly(2, tasks.a, tasks.b, tasks.c)` 恰好满足两项。每个候选都要能确定目标键。
- 缺省依赖接受自然成功、人工确认成功和跳过。`required=status.Success` 只接受前两者。只想接受自然成功时用 `status.Success.Natural`。失败组用 `status.Failure`，仅关注退出码不符时用 `status.Failure.ExitCode`。同一项可写 `required=[status.Success, status.Skipped]`，命中多项也只算一次。
- 模板名有连字符时写 `groups["market-close"](portfolio).publish`。上游没有激活版时，仍可直接引用确定的任务 ID 和日期，缺实例时等待。若日期依赖上游日历且无法求出，整次登记会被拒绝。

| 操作 | 编辑器行为 |
| --- | --- |
| `tasks.`、`groups.` 或 Ctrl+Space | 列出本组任务或可见模板。输入上游组调用时提示激活版的身份参数顺序和类型，调用后的点号列出任务 |
| 按住 Ctrl 悬停 | 指针移到可跳转的名称上时变成手形，矩形底色标出引用范围 |
| Ctrl+单击或 F12 | 文件内直接跳到任务、参数或变量的声明行。跨组时在新标签页读取有权查看的激活版并定位定义。历史版本缺少固定的上游来源时会显示提示 |
| Alt+← 或 Alt+→ | 在当前编辑器中回到跳转前的光标位置，或再次前往定义。预览期间会暂时锁定源码，保留跳转记录和撤销记录。后退后跳到另一处定义会替换原来的前进记录 |
| Shift+F12 | 在参数或中间变量上查看本文件中的引用。在任务上查看下游引用、尚未派发的候选依赖和已有派发证据 |
| Esc | 关闭下游影响清单，返回原编辑区 |

上游签名不匹配、任务改名或来源无法核实时，编辑器给出警告。例如，`groups[venue](book).seeder` 的组名需要运行时求值，点击它不会跳到本组 Seeder。动态参数的实际类型和日期请用模拟确认。编辑器从 Management 读取有权查看的模板后，在浏览器中分析类型。

## 在改名、激活或回退前核对影响

在编辑区、评审页或切换生效主线的确认框中打开**下游影响**。例如最新主线是 v3，当前激活 v2，准备回退到 v1，清单比较 v2 和 v1。删除 `publish` 并新增 `close` 会分别列出两项，已登记的下游仍查原来的 `publish`。

1. 对照身份参数的名称、类型和顺序。检查当前激活版、最新主线、可见支线和开放 PR 中的引用。检查 `pricing.publish` 时，列表会同时列出本组的 `tasks.publish` 和其他组的 `groups.pricing(portfolio).publish`，包括续行中的引用。其他模板里的 `tasks.publish` 仍指向它们自己的任务。支线已覆盖时，PR 仍显示提交时冻结的内容。
2. 有相应目录执行权限时，核对已登记的下一次接续。若两组在同一业务日将指向同一新组，清单会提示冲突。暂停中的接续恢复后也可能冲突。缺少原始参数、依赖间接生成或 Scheduler 离线时先核实来源。
3. 区分尚未派发的候选条件和每次执行已采用的依据。候选中的某一项缺失时，其他候选仍可能满足条件。已派发的任务继续。需要暂停接续时先打开对应任务操作，再回清单重新核对。

核对时进度条持续移动，完成或遇到错误后消失。点击引用位置中的模板名，在新标签页打开核对时的版本和行号。支线已被覆盖或删除时，请重新核对。开放 PR 只列出提交时的引用位置。点击任务实例可在新标签页查看详情，历史派发证据会定位到对应的单次执行。原页保留清单和未保存的编辑内容。

Management 会在内存中保留近期分析过的模板声明和源码引用位置。相同内容可以复用分析结果。每次打开或重新核对都会按当前权限检查可见版本和开放 PR，并在有权限时向 Scheduler 读取运行信息。检查不会修改任务、替换依赖或自动重跑。每类结果最多列出 300 条。受权限、范围或连接限制时，空列表不能证明没有影响。生产执行信息不会写进共享模拟。

## 模拟与保密

- 保存后点击“检查并预览”。对 `pricing` 选择 2026-02-06，输入组合 A，核对行情命令及推导出的下周一 2026-02-09 的 Seeder 命令。每次模拟只覆盖所选日期和参数。模拟不生成 Seed 文件，不调用 Scheduler 或 Worker。
- 每份启用的模板应自包含，不引用其他配置文件。普通任务直接在时间、依赖或命令字段里引用日历。仅接续任务配置 `seeder.business_calendar`。选择 LCL 原生的 `calendars.ALL_WEEKDAYS`、`calendars.ALL_DAYS`、周一至周日、月首月末、年首年末日历或衍生表达式。`"weekday"` 和 `"weekdays"` 都不能代替日历对象。旧文件导入成功只说明组标识通过检查，完整模拟仍可能失败。
- 如果编辑器在 `tasks.prices.business_calendar` 下标红，删除这条普通任务声明。需要按周一至周五接续时，设置一次 `seeder.business_calendar: calendars.ALL_WEEKDAYS`。如果普通任务本身需要跳过休市日，请在 `tasks.prices.skip_when` 里显式判断。
- 组级 `enabled: False` 表示停用。模拟检查组头后跳过，正式 Seeder 读到该设置时正常结束，不创建新文件，不覆盖已有文件。更改草稿不会影响已登记的任务。
- 文件大小上限为 256 KiB。模板、说明和模拟输入都禁止传密。只填非敏感连接名，由业务程序在 Worker 本机取密。系统能识别部分常见敏感字段和凭据，可能误报或漏报。

## 并发与恢复

保存时检查当前支线的身份和上次读取的内容标记。此标记只防止误写，不是支线版本号。两个标签页同时打开“伦敦”时，一页先保存，另一页保留编辑区并提示比较最新草稿。即使支线删除后又用相同名称重新创建，旧页面也无法改写新的支线。模拟在独立进程执行，完成后复核访问权限和所选内容，期间其他模板可以保存。

接口使用 `POST /v1/config/<操作>`，沿用 Web 会话、防伪令牌和个人 API 令牌。`status` 返回模板及版本摘要，`read` 读取单份文件，`check` 与 `preview` 负责检查和模拟。`save_as`、`save`、`delete`、`import` 分别处理新建支线、覆盖、删除和新组导入。写入时提供唯一 `request_id`，修改、回执和审计在同一事务提交。响应丢失可通过 `receipt` 查询原操作。原样重发同一请求不会重复写入，换内容重用原 ID 会被拒绝。

`status` 的 `folders` 和 `files` 返回同一时刻的目录树和主线状态。根目录 ID 为空字符串。文件夹和支线各自使用独立的 `stamp`，冲突时刷新后重新选择。

| 操作 | 除 `request_id` 外的输入 |
| --- | --- |
| `create_folder` | `parent_id`、`name` |
| `rename_folder` | `folder_id`、`stamp`、`name`。不能指定 `parent_id` |
| `delete_folder` | 空文件夹的 `folder_id`、`stamp` |

`create_template` 只需组标识和目标目录，不接收用户源码。`create_template` 和 `import` 均可用 `folder_id` 指定目录。直接用 `save_as` 创建新组的第一条支线时，系统在同一事务内先建立停用的 main v1，支线内容保留在支线。给已有模板添加支线时省略该字段。`import` 传入 `source` 和原文件名 `filename`，可省略 `template`。若提供，必须与解析出的组 ID 一致。回执返回 `template`、`version` 和 `stamp`。

`POST /v1/config/impact` 接收 `template` 和待检查的 `source`。响应中的 `before` 和 `after` 描述当前激活版与目标，`references` 列出可见引用。具备相应权限且 Scheduler 可用时，`runtime` 提供接续、候选和证据。

`POST /v1/config/format` 接收原支线的 `template`、`version`、`stamp` 和未保存的 `source`。仅该支线作者且仍有目录编辑权限时可用。成功返回格式化后的 `source`。无法格式化时返回原因 `issue` 和原文行号 `line`。此操作不写入版本库，也不启动业务命令。

## 提交配置 PR

[配置 PR](config-reviews.md) 提供变更说明、差异、讨论、检查、审批、合并与关闭。目标只允许本模板的 main。提交评审时冻结内容并校验预览，覆盖后原有评审不能自动用于新内容。合并成功后生成正式版本并自动删除源支线，未合并的支线可以废弃。正式发布与运行时 Seed 另行管理。
