type LclEntry = { type: string; description: string; args?: string }
export type LclCatalog = Map<string, LclEntry>

export const fieldCatalog: LclCatalog = new Map()
export const nativeCatalog: LclCatalog = new Map()
export const scalarTypes = ['str', 'int', 'bool', 'float']
export const initialStates = ['Initialized', 'Paused']
export const languageKeywords = new Set(
  'if else not or and for in is raise try except finally assert with as true false none True False None'.split(' '),
)
export const hostNames = new Set(
  'as_of_date task_id task_group_id business_calendar next_seeder_date at_time duration seed_next groups status at_least exactly'.split(
    ' ',
  ),
)

function describeField(path: string, type: string, description: string) {
  fieldCatalog.set(path, { type, description })
}

describeField('__LCL_VERSION__', 'int', '可选。只支持 1，须写在第一条声明。')
describeField('task_group_template_id', 'str', '固定模板标识。省略时取首次登记的文件名，不含 .lclcfg。')
describeField(
  'identity_parameters',
  'list[str]',
  '按顺序生成组 ID 的参数名。省略时为空列表。同组的其他参数不区分业务身份。',
)
describeField('enabled', 'bool', '默认 True。False 只校验组头，跳过整个组，已登记的任务不受影响。')
describeField('parameters', 'section', '按 parameters.参数名.字段 声明。表达式直接引用参数名。')
describeField('parameters.type', 'str', '必填。每个参数单独声明 "str"、"int"、"bool" 或 "float"。')
describeField('parameters.display_title', 'str', '预览表单中的显示名，省略时使用参数名。')
describeField('parameters.default', 'scalar', '默认值须与参数类型一致。省略时必须在 Seed 时传值。')
describeField('tasks', 'section', '按 tasks.任务名.字段 配置单个任务。')
describeField('seeder', 'section', '每份启用的模板须声明一个接续任务，使用 seeder.<字段>。')
describeField(
  'tasks.argv',
  'list[str]',
  '必填。首项是可执行程序，其余各项是独立参数。凭据由业务程序在 Worker 本机获取。',
)
describeField(
  'tasks.expected_exit_codes',
  'list[int] | None',
  '匹配则成功。省略、None 或 [] 允许任何按时正常结束的退出码。',
)
describeField(
  'tasks.skip_when',
  'bool',
  '默认 False。为 True 时首次执行直接记为 Skipped，优先于 Paused。仍可强制重跑。',
)
describeField('tasks.initial_state', 'str', '默认 "Initialized"。设为 "Paused" 可在 Seed 后等待人工恢复。')
describeField('tasks.tags', 'list[str]', '筛选能满足全部标签的 Worker。')
describeField('tasks.priority', 'int', '派发优先级为 0 至 9999 的整数，默认 3000。符合派发条件时数值大的先派发。')
describeField('tasks.not_before', 'datetime | None', '最早启动时刻。用 at_time 合并日期和带时区的时刻。')
describeField('tasks.deadline', 'datetime | None', '派发截止时刻，须带时区且不早于 not_before。')
describeField('tasks.timeout', 'timedelta | None', '进程树的运行时限，须为正时长。')
describeField('tasks.retries', 'int', '自动重试次数，默认为 0。每次重试创建新的执行实例。')
describeField('tasks.retry_delay', 'timedelta', '从实际结束时刻算起的重试间隔，不能为负。')
describeField(
  'tasks.depends',
  'Dependency | None',
  '引用 tasks.load 或 groups.prices(portfolio).load。用 & 和 | 组合，at_least 和 exactly 计数。as_of_date 默认同日，required 默认允许成功或跳过。',
)
describeField('tasks.env', 'dict[str, str]', '命令的环境变量，键和值都是文本。禁止在配置中传密。')
describeField('tasks.cwd', 'str | None', '业务命令在 Worker 上的工作目录。')

for (const [path, item] of fieldCatalog) {
  if (path.startsWith('tasks.') && !['tasks.env', 'tasks.cwd'].includes(path))
    fieldCatalog.set(path.replace('tasks.', 'seeder.'), item)
}
describeField('seeder.business_calendar', 'BDCalendar', '必填。仅用于 Seeder，按此日历推算下一业务日。')
describeField('seeder.not_before', 'datetime', '必填。启动时刻最多比业务日期提前 30 天。')
describeField('seeder.argv', 'list[str]', '必填。使用 seed_next(next_seeder_date) 引用接续日期，直接提交任务。')
describeField(
  'seeder.expected_exit_codes',
  'list[int]',
  '省略时使用 [0]，仅允许 [0]。退出码 3 表示组未激活，跳过接续。',
)

export function getField(path: string) {
  return fieldCatalog.get(path.replace(/^(tasks|parameters)\.[^.]+\./u, '$1.'))
}

function addValues(names: string, type: string, description: string, args?: string) {
  for (const name of names.split(' ')) nativeCatalog.set(name, { type, description, args })
}

addValues('as_of_date', 'date', '当前 Seed 请求的业务日期，仅用于任务字段。')
addValues('task_id', 'str', '当前 tasks 下的任务名。')
addValues('task_group_id', 'str', '本次 Seed 已渲染的任务组 ID。')
addValues('next_seeder_date', 'date', 'Seeder 根据 business_calendar.next_bd(as_of_date) 算出的下一业务日。')
addValues('business_calendar', 'BDCalendar', '当前 Seeder 的接续日历。')
addValues('seeder.business_calendar', 'BDCalendar', '当前组接续日历，可用于跨日依赖。')
addValues('groups', 'GroupReferences', '按有序身份参数定位跨组上游。连字符模板名用 groups["market-close"]。')
addValues('status', 'StatusCatalog', '依赖要求的终态或父状态。')
addValues('status.Success', 'TaskStatus', '自然成功或人工确认成功。')
addValues('status.Success.Natural', 'TaskStatus', '仅接受业务命令自然成功。')
addValues('status.Success.Manual', 'TaskStatus', '仅接受人工确认成功。')
addValues('status.Failure', 'TaskStatus', '命令失败、错误、逾期或废弃。')
addValues('status.Failure.ExitCode', 'TaskStatus', '命令退出码与预期不符。')
addValues('status.Failure.Error', 'TaskStatus', '执行错误。')
addValues('status.Failure.Overdue', 'TaskStatus', '超过最晚启动时刻。')
addValues('status.Failure.Abolished', 'TaskStatus', '已废弃结果。')
addValues('status.Skipped', 'TaskStatus', '跳过执行。')
addValues('status.Cancelled', 'TaskStatus', '已取消。')
addValues('at_least exactly', 'Dependency', '依次传入计数门槛和多个候选条件。')
addValues('seed_next', 'list[str]', '构造同组下一业务日的 Seeder 命令，日期必须向前推进。', 'day: date')
addValues('at_time', 'datetime', '将业务日期与带时区的时刻组合。', 'day: date, clock: str')
addValues(
  'duration',
  'timedelta',
  '构造时间间隔，可用 days、hours、minutes、seconds 等参数。',
  'days: number=0, seconds: number=0, microseconds: number=0, milliseconds: number=0, minutes: number=0, hours: number=0, weeks: number=0',
)
addValues('True False true false', 'bool', 'LCL 布尔值。')
addValues('None none', 'None', 'LCL 空值。')
addValues('calendars iter data text json', 'namespace', 'LCL 标准命名空间。')
addValues('text.join', 'str', '用分隔符连接一组字符串。', 'separator: str, values: Iterable[str]')
addValues('text.lines', 'list[str]', '拆分多行文本。', 'value: str, *, keep_ends: bool=False')
addValues('data.merge', 'mapping', '合并映射，保留最右侧的同名值。', '…')
addValues('data.lookup', 'unknown', '读取键，缺失时返回默认值。', 'mapping, key, default=None')
addValues('json.encode', 'str', '编码为 JSON 文本。', 'value')
addValues('json.decode', 'unknown', '解析 JSON 文本。', 'value: str')
addValues('iter.collect', 'list', '收集可迭代对象的元素。', 'values')
addValues('iter.first', 'unknown', '取首项或默认值。', 'values, default=None')
addValues('parse_ymd', 'date', '解析 YYYYMMDD 日期。', 'ymd: str')
addValues('to_ymd', 'str', '格式化为 YYYYMMDD。', 'd: date')
addValues('lhs', 'str', '返回正在求值的定义名。', '')
for (const name of [...scalarTypes, 'list', 'dict', 'tuple', 'bytes', 'set', 'frozenset', 'range', 'slice'])
  addValues(name, name, 'LCL 内置类型。', '…')
addValues('len ord', 'int', '计算长度或字符编码。', 'value')
addValues('all any', 'bool', '判断所有或任意元素是否为真。', 'values')
addValues('isinstance', 'bool', '判断值是否属于指定类型。', 'value, type')
addValues('bin chr format hex oct repr', 'str', '将值转换为文本。', '…')
addValues('sorted', 'list', '返回排序后的列表。', 'values, *, key: callable | None=None, reverse: bool=False')
addValues('divmod', 'tuple', '返回商和余数。', 'x, y')
addValues('enumerate filter map reversed zip', 'iterator', '构造迭代器。', '…')
addValues('abs max min pow recursive round sum SnowflakeGenerator', 'unknown', 'LCL 内置函数。', '…')

// Singleton names follow the public calendars namespace in lclang 1.1.4.
const calendarLabels = {
  ALL_WEEKDAYS: '周一至周五',
  ALL_DAYS: '每个自然日',
  MONDAYS: '每周一',
  TUESDAYS: '每周二',
  WEDNESDAYS: '每周三',
  THURSDAYS: '每周四',
  FRIDAYS: '每周五',
  SATURDAYS: '每周六',
  SUNDAYS: '每周日',
  BEGIN_OF_MONTHS: '每月首日',
  END_OF_MONTHS: '每月末日',
  BEGIN_OF_YEARS: '每年首日',
  END_OF_YEARS: '每年末日',
}
for (const [name, description] of Object.entries(calendarLabels))
  addValues('calendars.' + name, 'BDCalendar', description)
addValues('calendars.at', 'BDCalendar', '指定若干业务日期。', '*values: date | str | int')
addValues('calendars.nth_day_of_month', 'BDCalendar', '按每月第几个自然日选取，负数从月末算起。', '*n: int')
addValues(
  'calendars.nth_business_day_of_month',
  'BDCalendar',
  '选择每月第几个业务日。',
  'calendar: BDCalendar, *n: int',
)
addValues('calendars.range_start_days', 'BDCalendar', '选择连续业务日区间的起点。', 'calendar: BDCalendar')
addValues('calendars.range_end_days', 'BDCalendar', '选择连续业务日区间的终点。', 'calendar: BDCalendar')
addValues(
  'calendars.def_functional_calendar',
  'BDCalendar',
  '通过函数定义日历。',
  'calendar_id: str, get_day_type_func: callable, get_dependency_ids_func: callable | None=None',
)
addValues('calendars.DayType', 'DayType', '日期分类。', 'value: str')
addValues(
  'calendars.DayType.BusinessDay calendars.DayType.Holiday calendars.DayType.Undefined',
  'DayType',
  '日期分类值。',
)
addValues('BDCalendar.calendar_id', 'str', '日历标识。')
addValues('BDCalendar.prev_bd', 'date', '前一个业务日。', 'd: date')
addValues('BDCalendar.next_bd', 'date', '后一个业务日。', 'd: date')
addValues(
  'BDCalendar.this_or_next_bd BDCalendar.this_or_prev_bd',
  'date',
  '当天为业务日时返回当天，否则按方向查找。',
  'd: date',
)
addValues('BDCalendar.get_day_type', 'DayType', '查询业务日、休市日或未定义。', 'd: date')
addValues('BDCalendar.gen_year', 'dict[date, DayType]', '按年生成日期分类。', 'year: int')
addValues('BDCalendar.get_dependency_ids', 'set[str]', '返回所依赖的日历标识。', '')
addValues(
  'BDCalendar.base_union_calendars BDCalendar.base_intersect_calendars BDCalendar.base_fallback_calendars',
  'tuple[BDCalendar, ...]',
  '返回构成此日历的基础日历。',
  '',
)
addValues(
  'BDCalendar.union BDCalendar.intersect BDCalendar.minus BDCalendar.fallback',
  'BDCalendar',
  '与另一个日历组合。',
  'another: BDCalendar',
)
addValues('BDCalendar.revert BDCalendar.holidays BDCalendar.business_days', 'BDCalendar', '根据日期分类衍生日历。', '')
addValues(
  'BDCalendar.map_this_or_next BDCalendar.map_this_or_prev',
  'BDCalendarMapping',
  '调整至邻近业务日。',
  'calendar: BDCalendar | None=None',
)
addValues(
  'BDCalendar.shift_n_days',
  'BDCalendarMapping',
  '按天数偏移日期。',
  'n: int, calendar: BDCalendar | None=None',
)
addValues('date.year date.month date.day', 'int', '业务日期的年、月或日。')
addValues('date.isoformat', 'str', '转成 ISO 日期文本。', '')
addValues('date.strftime', 'str', '按指定格式转换日期。', 'format: str')
addValues('date.weekday', 'int', '周一为 0，周日为 6。', '')
addValues('str.lower str.upper', 'str', '转换大小写。', '')
addValues('str.strip', 'str', '去除两侧指定字符。', 'chars: str | None=None')
