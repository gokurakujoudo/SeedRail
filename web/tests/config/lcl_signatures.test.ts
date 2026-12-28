import { expect, it } from 'vitest'
import { analyzeTemplate } from '../../src/config/lcl_analysis'
import { highlightLine } from '../../src/config/lcl_scanner'

const valuation = `task_group_template_id: "fund_nav"
task_group_id_template: f"{task_group_template_id}.{portfolio}"
parameters.portfolio.type: "str"
parameters.portfolio.default: "UK"
seeder.business_calendar: calendars.ALL_WEEKDAYS
seeder.not_before: at_time(as_of_date, "18:00+00:00")
seeder.argv: seed_next(next_seeder_date)
tasks.nav.task_instance_id_template: f"{task_group_id}.{task_id}"
tasks.nav.argv: demo(task_id, portfolio, as_of_date) + [f"{previous_day(calendars.ALL_DAYS, as_of_date)}"]
demo: (name, book, day) -> ["prices", name, book, f"{day}"]
previous_day: (cal, d) -> cal.prev_bd(d)
`
function inspectDraft(source: string) {
  return analyzeTemplate(valuation + source)
}
function getErrors(source: string) {
  return inspectDraft(source)
    .issues.map((i) => i.message)
    .join('\n')
}

it('infers helper signatures from later definitions, callers and calendar constraints without evaluating a template', () => {
  const result = inspectDraft('tasks.nav.env: {"BOOK":portfolio}\ntasks.nav.tags: ["cash", portfolio]')
  expect(result.issues).toEqual([])
  expect(Object.fromEntries(result.types)).toMatchObject({
    demo: 'callable(name: str, book: str, day: date) → list[str]',
    previous_day: 'callable(cal: BDCalendar, d: date) → date',
    'tasks.nav.argv': 'list[str]',
    'tasks.nav.env': 'dict[str, str]',
    'tasks.nav.tags': 'list[str]',
  })
})

it('reports the exact call or incorrect argument on its physical line, including inside interpolated strings', () => {
  const result = inspectDraft('tasks.next.task_instance_id_template: "next"\ntasks.next.argv: demo()')
  expect(result.issues).toEqual([
    expect.objectContaining({
      startLineNumber: 13,
      startColumn: 18,
      endColumn: 22,
      message: expect.stringMatching(/demo.*name.*book.*day/),
    }),
  ])
  expect(getErrors('tasks.nav.cwd: f"{previous_day(42, as_of_date)}"')).toMatch(/previous_day.*cal.*BDCalendar.*int/)
  expect(getErrors('tasks.nav.deadline: at_time("20261220", 12)')).toMatch(/at_time.*day.*date.*str/)
  expect(getErrors('tasks.nav.env: {"BOOK":42}')).toContain('dict[str, str]')
  expect(getErrors('tasks.nav.tags: demo("nav", 1, as_of_date)')).toContain('list[str | int]')
})

it('uses a different shape for each nested value and validates native variadic parameters', () => {
  const result = inspectDraft('days: [1, 2]\nregion: {"UK": days}\nids: ("UK", 1)\nflags: {1,2}\nbook: {"x":[[2],[1]]}')
  expect(result.issues).toEqual([])
  expect(Object.fromEntries(result.types)).toMatchObject({
    region: 'dict[str, list[int]]',
    ids: 'tuple[str, int]',
    flags: 'set[int]',
    book: 'dict[str, list[list[int]]]',
  })
  expect(getErrors('day: calendars.nth_business_day_of_month(calendars.ALL_DAYS, "1")')).toMatch(/n.*int.*str/)
})

it('binds keyword arguments, defaults, variadic tails and named arguments after a tail', () => {
  const source = `emit: (name, book="UK", *args, suffix, **kwargs) -> [name, book, suffix]
run: emit("check", suffix="file")
extra: emit("check", "US", 1, 2, suffix="close", color="green")
first: x -> x
currency: first("USD")
amount: first(20)
command: () -> ["check"]
check: command()
day: parse_ymd(ymd="20261217")
next_day: calendars.MONDAYS.next_bd(d=day)
`
  const report = inspectDraft(source)
  expect(report.issues).toEqual([])
  expect(report.types.get('run')).toBe('list[str]')
  expect(report.types.get('extra')).toBe('list[str]')
  expect(report.types.get('first')).toBe('callable(x: str | int) → str | int')
  expect(report.types.get('currency')).toBe('str')
  expect(report.types.get('amount')).toBe('int')
  expect(report.types.get('check')).toBe('list[str]')
  expect(report.types.get('next_day')).toBe('date')
  expect(getErrors(source + 'bad: emit("check")')).toContain('suffix')
  expect(getErrors(source + 'bad: command(1)')).toContain('at most 0')
  expect(getErrors(source + 'bad: emit("a", name="b", suffix="file")')).toContain('only once')
  expect(getErrors(source + 'bad: first(tag="UK")')).toContain('no parameter named tag')
  expect(getErrors(source + 'bad: first(*args)\nargs: [0]')).toBe('')
})

it('checks native signatures in nested and continued calls, including named and optional parameters', () => {
  for (const [expression, warning] of [
    ['at_time(1,"07:00+08:00")', 'day: date'],
    ['at_time(as_of_date, 8)', 'clock: str'],
    ['at_time(as_of_date, "08:00+00:00", "UK")', 'at most 2'],
    ['duration(minutes="10")', 'minutes: number'],
    ['duration(minutes=1,mins=3)', 'no parameter named mins'],
    ['calendars.ALL_WEEKDAYS.minus(23)', 'another: BDCalendar'],
    ['calendars.ALL_DAYS.next_bd("20261224")', 'd: date'],
    ['text.join("-", [1,2])', 'Iterable[str]'],
    ['text.lines("x", True)', 'at most 1'],
    ['text.lines("x", keep_ends=2)', 'keep_ends: bool'],
    ['demo(task_id, portfolio, as_of_date, "extra")', 'at most 3'],
    ['previous_day(calendars.ALL_WEEKDAYS, 20261225)', 'd: date'],
    ['calendars.MONDAYS()', 'is a value'],
    ['portfolio()', 'is a value'],
    ['demo()', 'name, book, day'],
  ])
    expect(getErrors('tasks.nav.deadline: ' + expression)).toContain(warning)
  expect(getErrors('tasks.nav.timeout: duration(seconds=0.5)')).toBe('')
  const issues = inspectDraft('tasks.nav.tags: ' + String.fromCharCode(92) + '\n    demo()').issues
  expect(issues[0]).toMatchObject({ startLineNumber: 13, startColumn: 5 })
})

it('preserves parameter and nested types when composing commands from containers', () => {
  const result = inspectDraft(`directory: {"UK": ["LSE", "GBP"]}
symbols: directory["UK"]
primary: symbols[0]
local: symbols[:1]
listing: tuple(symbols)
ordered: sorted(symbols, reverse=True)
currencies: set(symbols)
joined: text.join(", ", listing)
more: ["print", *symbols]
years: list(range(12))
codes: list(b"ab")
chars: set("UK")
book: dict(directory)
empty_mapping: dict()
pick: iter.first(symbols)
defaulted: iter.first(symbols, "NA")
market: data.lookup(directory, "London", [])
pair: ("GBP", 1)
index: pair[1]
manual: (1,)
optional: portfolio or "UK"
letters: text.lines(portfolio, keep_ends=True)
comp: calendars.ALL_DAYS.gen_year(2026)
annual: calendars.ALL_DAYS.get_dependency_ids()
daily: calendars.nth_day_of_month(1, -1)
`)
  expect(result.issues).toEqual([])
  expect(Object.fromEntries(result.types)).toMatchObject({
    listing: 'tuple[str, ...]',
    symbols: 'list[str]',
    primary: 'str',
    local: 'list[str]',
    currencies: 'set[str]',
    joined: 'str',
    more: 'list[str]',
    ordered: 'list[str]',
    years: 'list[int]',
    codes: 'list[int]',
    chars: 'set[str]',
    book: 'dict[str, list[str]]',
    empty_mapping: 'dict[unknown, unknown]',
    pick: 'str | None',
    defaulted: 'str',
    market: 'list[str] | list[unknown]',
    index: 'int',
    manual: 'tuple[int]',
    optional: 'str',
    letters: 'list[str]',
    comp: 'dict[date, DayType]',
    annual: 'set[str]',
    daily: 'BDCalendar',
  })
})

it('distinguishes expressions from direct parameter constraints and preserves default types at each call', () => {
  const report = inspectDraft(`as_date: row -> parse_ymd(row["day"])
market_day: calendars.DayType("BusinessDay")
session_day: as_date({"day":"20261222"})
emit: (name="UK") -> [name]
codes: emit(1)
tasks.nav.tags: emit()
path: ["x"] if True else [1]
value: path[0]
all_items: list(path)
price: iter.first(default="NA", values=[1])
book: data.lookup(key="UK",mapping={"UK":"LSE"})
tasks.nav.cwd: iter.first(["UK"]) ?? "US"
`)
  expect(report.issues).toEqual([])
  expect(Object.fromEntries(report.types)).toMatchObject({
    as_date: 'callable(row: dict[str, str]) → date',
    market_day: 'DayType',
    session_day: 'date',
    codes: 'list[int]',
    'tasks.nav.tags': 'list[str]',
    value: 'str | int',
    all_items: 'list[str | int]',
    price: 'int | str',
    book: 'str | None',
    'tasks.nav.cwd': 'str',
  })
})

it('leaves unresolved helper cycles and incomplete edits bounded', () => {
  const result = inspectDraft(
    'recur: x -> recur(x)\nentry: recur(1)\nloop: x -> loop(x)\narchive: {**data}\nunsupported: (x,*) -> 1',
  )
  expect(result.types.get('entry')).toBe('unknown')
  expect(result.types.get('archive')).toBe('dict[unknown, unknown]')
  expect(result.types.get('unsupported')).toBe('unknown')
})

it('keeps true type names distinct from calendar values and factories', () => {
  expect(highlightLine('seeder.business_calendar: calendars.ALL_WEEKDAYS').at(-1)?.scopes).toBe('predefined')
  expect(highlightLine('alias: calendars.at').at(-1)?.scopes).toBe('predefined')
  expect(highlightLine('alias: business_calendar').at(-1)?.scopes).toBe('predefined')
  expect(highlightLine('params: int').at(-1)?.scopes).toBe('type')
})
