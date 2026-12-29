import { expect, it } from 'vitest'
import { analyzeTemplate } from '../../src/config/lcl_analysis'

const pricing = `__LCL_VERSION__: 1
task_group_template_id: "pricing"
identity_parameters: ["fund"]
tasks.close.timeout: duration(minutes=5)
seeder.argv: seed_next(next_seeder_date)
tasks.close.argv: ["import", fund, to_ymd(prior)]
tasks.close.expected_exit_codes: [0, 2]
tasks.close.retries: count
tasks.close.not_before: at_time(as_of_date, "18:30+08:00")
tasks.close.retry_delay: duration(seconds=10)
desk_calendar: calendars.ALL_WEEKDAYS - calendars.FRIDAYS
prior: parse_ymd("20261218")
parameters.fund.type: "str"
parameters.count.type: "int"
parameters.count.default: 0
seeder.business_calendar: desk_calendar
seeder.not_before: at_time(as_of_date,"17:00+00:00")`

it('flags a repeated helper even when the group is disabled and keeps the first line reference', () => {
  const source =
    'task_group_template_id: "nav"\nenabled: False\n日历: calendars.ALL_DAYS\n  日历!: calendars.ALL_WEEKDAYS'
  const duplicate = analyzeTemplate(source).issues
  expect(duplicate).toHaveLength(1)
  expect(duplicate[0]).toMatchObject({ startLineNumber: 4, startColumn: 3, endColumn: 5, first: { line: 3, start: 0 } })
  expect(duplicate[0].message).toContain('line 3')
  expect(readErrors(pricing.replace('"pricing"', 'f"{fund}"'))).toContain('fixed')
  expect(readErrors(pricing + '\ntasks.new.argv: ["publish"]')).toBe('')
})

it('bounds stable numeric priorities on business tasks and automatic handoffs', () => {
  for (const owner of ['tasks.close', 'seeder']) {
    const errors = (value: string) => readErrors(pricing + '\n' + owner + '.priority: ' + value)
    for (const valid of ['0', '9999', '3_000', 'count + 1', '10000 if count else 1']) expect(errors(valid)).toBe('')
    for (const invalid of ['-1', '10_000', '0x2710', '(-1)']) expect(errors(invalid)).toContain('9999')
    for (const invalid of ['True', '3.5', '"900"']) expect(errors(invalid)).toContain('expects int')
  }
})

it('restricts market dates to task fields and checks the weekly skip predicate', () => {
  expect(readErrors(pricing + '\nnext_date: business_calendar.next_bd(as_of_date)')).toContain('task field')
  expect(readErrors(pricing + '\nlabel: f"{as_of_date}"')).toContain('task field')
  const helper = analyzeTemplate(pricing + '\nnext_date: (cal, d) -> cal.next_bd(d)')
  expect(helper.issues).toEqual([])
  expect(readErrors(pricing.replace('next_seeder_date', 'as_of_date'))).toContain('seed_next')
  expect(readErrors(pricing + '\ntasks.close.skip_when: business_calendar.is_bd(as_of_date)')).toContain('Only seeder')
  expect(helper.types.get('next_date')).toBe('callable(cal: BDCalendar, d: date) → date')
  expect(readErrors(pricing + '\ntasks.close.skip_when: desk_calendar.this_or_next_bd(as_of_date) != as_of_date')).toBe(
    '',
  )
  expect(readErrors(pricing + '\ntasks.close.skip_when: "False"')).toContain('expects bool')
})

function readErrors(source: string) {
  return analyzeTemplate(source)
    .issues.map((issue) => issue.message)
    .join('\n')
}

it('infers date, calendar, command and runtime input types across forward references without preview', () => {
  const result = analyzeTemplate(pricing)
  expect(result.issues).toEqual([])
  expect(Object.fromEntries(result.types)).toMatchObject({
    count: 'int',
    fund: 'str',
    prior: 'date',
    desk_calendar: 'BDCalendar',
    'tasks.close.argv': 'list[str]',
    'tasks.close.retry_delay': 'timedelta',
    identity_parameters: 'list[str]',
    'tasks.close.not_before': 'datetime',
    'tasks.close.expected_exit_codes': 'list[int]',
    'tasks.close.retries': 'int',
  })
})

it('treats the first-day comparison as a condition, not the type of the dependency', () => {
  const field = 'tasks.close.depends'
  const previous = 'groups.nav(fund).close(as_of_date=prior)'
  const source = pricing + '\n' + field + ': ' + previous + ' if as_of_date > prior else None'
  const report = analyzeTemplate(source)
  expect(report.issues).toEqual([])
  expect(report.types.get(field)).toBe('Dependency | None')
  expect(readErrors(source.replace('else None', 'else False'))).toContain('Dependency | bool')
  expect(readErrors(source.replace('else None', 'else ' + previous))).toBe('')
  expect(readErrors(source.replace('else None', 'else None if count else None'))).toBe('')
})

it('explains the obsolete prices field without flagging the weekday calendar', () => {
  const source =
    pricing.replaceAll('tasks.close.', 'tasks.prices.') + '\ntasks.prices.business_calendar: calendars.ALL_WEEKDAYS'
  expect(analyzeTemplate(source).issues).toEqual([
    expect.objectContaining({
      startColumn: 1,
      endColumn: 'tasks.prices.business_calendar'.length + 1,
      message: expect.stringContaining('seeder.business_calendar'),
    }),
  ])
  expect(readErrors(pricing.replace('to_ymd(prior)', 'f"{next_seeder_date}"'))).toContain('Only seeder')
  expect(readErrors(pricing + '\nseeder.expected_exit_codes: [3]')).toContain('[0]')
  expect(readErrors(pricing + '\nseeder.expected_exit_codes: [0]')).toBe('')
})

it.each(['"weekday"', '"weekdays"', 'calendars.WEEKDAY', 'weekday'])(
  'points the user to the native calendar when given %s',
  (value) => {
    const result = analyzeTemplate(
      pricing.replace('seeder.business_calendar: desk_calendar', 'seeder.business_calendar: ' + value),
    )
    expect(result.issues).toContainEqual(
      expect.objectContaining({
        startLineNumber: 16,
        message: expect.stringContaining('calendars.ALL_WEEKDAYS'),
      }),
    )
  },
)

it('flags invalid retry budgets, command values and unsupported exit code elements on their own lines', () => {
  const changed = pricing
    .replace('retries: count', 'retries: fund')
    .replace('[0, 2]', '[0, "2"]')
    .replace('"import", fund', '"import", count')
    .replace('default: 0', 'default: False')
  const errors = readErrors(changed)
  for (const field of [
    'tasks.close.retries',
    'tasks.close.expected_exit_codes',
    'tasks.close.argv',
    'parameters.count.default',
  ])
    expect(errors).toContain(field)
  expect(readErrors(pricing.replace('[0, 2]', '[]'))).toBe('')
  expect(readErrors(pricing.replace('[0, 2]', 'None'))).toBe('')
})

it('accepts disabled historical templates with incomplete task bodies while still checking syntax and identity', () => {
  const disabled = 'task_group_template_id: "prices"\nenabled: False\ntasks.fx.missing: stale'
  expect(readErrors(disabled)).toEqual('')
  expect(readErrors(disabled + '\nbad: ]')).toContain('closing bracket')
  expect(readErrors(disabled.replace('"prices"', '""'))).toContain('fixed')
  expect(readErrors(disabled.replace('False', '1'))).toContain('literal')
  expect(readErrors('enabled: false')).toEqual('')
})

it('keeps continuation lines, Unicode names, escaped strings and nested expressions in scope', () => {
  const desk =
    pricing +
    `
tasks.close.tags: ["closing", \\ # desk
 "europe"]
tasks.close.cwd: "C:\\\\desk#2"
tasks.close.env: {"FUND":fund}
tasks.close.depends: groups["market-close"](fund).publish(as_of_date=prior,required=status.Success)
tasks.close.initial_state: "Paused"
tasks.close.priority: 0
parameters.重试.type: 'float'
parameters.重试.default: .75
wire: b"abc"
marker!: 'label'
expiry: calendars.nth_business_day_of_month(desk_calendar, -1).this_or_prev_bd(prior)
day: calendars.ALL_DAYS.next_bd(prior)
window: (count + 1)
ratio: count / 2
valid: count > 0
invalid: not valid
holidays: ~desk_calendar
choices: {'a', 'b'}
args: [str(n) for n in range(count)]
label: fund if count else "empty"
open_day: prior + duration(days=1)
readable: text.join(",", [fund])
flags: 0x1e
escaped: f"{{strategy}} {fund}"
keys: ()
region: "str"
parameters.region_code.type: region
parameters.region_code.default: "UK"
`
  const result = analyzeTemplate(desk.replaceAll('\n', '\r\n'))
  expect(result.issues).toEqual([])
  expect(Object.fromEntries(result.types)).toMatchObject({
    expiry: 'date',
    day: 'date',
    window: 'int',
    ratio: 'float',
    valid: 'bool',
    invalid: 'bool',
    wire: 'bytes',
    marker: 'str',
    holidays: 'BDCalendar',
    choices: 'set[str]',
    args: 'unknown',
    label: 'str',
    open_day: 'unknown',
    readable: 'str',
    flags: 'int',
    'tasks.close.env': 'dict[str, str]',
    keys: 'tuple[()]',
    region_code: 'unknown',
  })
})

it.each([
  ['using "other.lclcfg"', 'one file'],
  ['calendar_tables: {}', 'calendars.ALL_WEEKDAYS'],
  ['calendars: {}', 'calendars.ALL_WEEKDAYS'],
  ['business_calendar: calendars.MONDAYS', 'reserved'],
  ['task_instance_id_template: "dup"', 'tasks.<name>'],
  ['tasks.close.depends: tasks.missing', 'local task name'],
  ['tasks.close.depends: {"rule":"ALL"}', 'dependency dictionary'],
  ['tasks.close.depends: tasks.close(required="Success")', 'status.Success'],
  ['tasks.close.depends: tasks.close(required=status.Pending)', 'terminal child'],
  ['tasks.close.depends: tasks.close(as_of_date="now")', 'date expression'],
  ['task_group_id_template: "old"', 'identity_parameters'],
  ['__LCL_VERSION__: 2', 'first declaration'],
  ['tasks.new.argv: ["run", missing]', 'Unknown name'],
  ['seeder.other.argv: []', 'seeder.<field>'],
  ['tasks.next_day_seeder.argv: []', 'seeder.argv'],
  ['tasks.new.argv: []', 'Provide a command'],
  ['tasks.new.retries: -1', 'positive integer'],
  ['tasks.new.initial_state: "Running"', 'Initialized'],
  ['tasks.new.command: "prices"', 'Unknown field'],
  ['tasks.new', 'colon'],
  ['tasks.new: ', 'expression'],
  ['tasks: []', 'Unknown field'],
  ['tasks.if.argv: []', 'reserved'],
  ['tasks.close.retries: 4', 'only once'],
  ['parameters.default.type: "str"', 'distinct parameter'],
  ['tasks.fx.argv: [f"export-{missing}"]', 'f-string'],
  ['tasks.fx.timeout: duration', 'callable'],
  ['parameters.task_id.type: "int"', 'distinct parameter'],
  ['parameters.group.type: "string"', '"str"'],
  ['parameters.group.default: "desk"', 'parameters.group.type'],
  ['count_flag: 1__2', 'literal'],
  ['condition: $', 'literal'],
  ['1: "unexpected"', 'reserved'],
  ['label: "unfinished', 'literal'],
  ['help: a +', 'Finish'],
  ['close_date: desk_calendar.pre_bd(as_of_date)', 'calendar member'],
  ['close_date: desk_calendar.prev_bd(as_of_date]', 'closing bracket'],
  ['close_date: business_calendar.prev_bd(as_of_date', 'Close this bracket'],
  ['close_date: \\', 'next line'],
  ['close_date: \\\n  # missing value', 'continuation line'],
])('reports %s in the current document', (line, hint) => {
  expect(readErrors(pricing + '\n' + line)).toContain(hint)
})

it('limits errors in damaged files and leaves cyclic or dynamically bound types to the Seeder', () => {
  const source =
    pricing +
    '\nfeed: target\ntarget: feed\nfield: [target]\n' +
    'rate: request()[0]\nunknown_call: invalid().date()\ncalc: 1 +\nvar: ' +
    '-'.repeat(30) +
    '42'
  expect(Object.fromEntries(analyzeTemplate(source).types)).toMatchObject({
    feed: 'unknown',
    target: 'unknown',
    field: 'list[unknown]',
    rate: 'unknown',
    var: 'unknown',
    unknown_call: 'unknown',
  })
  expect(analyzeTemplate('bad\n'.repeat(200)).issues).toHaveLength(100)
})
