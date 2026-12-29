import type * as Monaco from 'monaco-editor'
import { expect, it, vi } from 'vitest'
import { createLclModel } from '../../src/config/lcl_language'

const group = `task_group_template_id: "pricing"
identity_parameters: ["组合"]
seeder.argv: seed_next(next_seeder_date)
tasks.prices.expected_exit_codes: [0]
tasks.prices.argv: ["prices", 组合]
parameters.组合.type: "str"
prior: parse_ymd("20261218")
# closing prices
seeder.business_calendar: calendars.ALL_WEEKDAYS
seeder.not_before: at_time(as_of_date,"17:00+00:00")
`

function createDesk() {
  let completion: Monaco.languages.CompletionItemProvider
  let hover: Monaco.languages.HoverProvider
  let colors: Monaco.languages.TokensProvider
  let update: () => void, dispose: () => void
  const markers = vi.fn(),
    release = vi.fn(),
    register = vi.fn()
  let source = group
  const api = {
    MarkerSeverity: { Error: 8 },
    editor: {
      defineTheme: vi.fn(),
      createModel: (text: string, language: string) => ({
        language,
        getValue: () => source,
        getLineContent: (line: number) => source.split('\n')[line - 1],
        getWordUntilPosition: ({ column }: Monaco.Position) => ({ startColumn: column, endColumn: column }),
        onDidChangeContent: (callback) => {
          update = callback
          return { dispose: release }
        },
        onWillDispose: (callback) => {
          dispose = callback
        },
      }),
      setModelMarkers: markers,
    },
    languages: {
      register,
      setLanguageConfiguration: vi.fn(),
      CompletionItemKind: { Function: 1, Keyword: 2, Field: 3 },
      CompletionItemInsertTextRule: { InsertAsSnippet: 4 },
      registerCompletionItemProvider: (_, provider) => {
        completion = provider
      },
      registerHoverProvider: (_, provider) => {
        hover = provider
      },
      setTokensProvider: (_, provider) => {
        colors = provider
      },
    },
  } as unknown as typeof Monaco
  const model = createLclModel(api, source)
  function getSuggestions(line: string, column = line.split('\n').at(-1)!.length + 1) {
    source = group + line
    update()
    return completion.provideCompletionItems(model, { lineNumber: 10 + line.split('\n').length, column }, {}, {})!
      .suggestions
  }
  function inspectWord(lineNumber: number, column: number) {
    return hover
      .provideHover(model, { lineNumber, column }, {}, {})
      ?.contents.map((entry) => entry.value)
      .join(' ')
  }
  function tokenizeLine(text: string) {
    const initial = colors.getInitialState()
    const result = colors.tokenize(text, initial)
    expect(result.endState.equals(initial.clone())).toBe(true)
    return result.tokens.map((item) => [item.startIndex, item.scopes])
  }
  return {
    getSuggestions,
    inspectWord,
    tokenizeLine,
    release,
    markers,
    register,
    api,
    model,
    closeDesk: () => dispose(),
  }
}

it('keeps calendar hints, member completions, parameter types and read-only field help in sync', () => {
  const desk = createDesk()
  expect(desk.api.editor.defineTheme).toHaveBeenCalledWith(
    'seedrail-lcl',
    expect.objectContaining({ base: 'vs', inherit: true }),
  )
  const labels = (line: string) => desk.getSuggestions(line).map((item) => item.label)
  expect(desk.inspectWord(3, 6)).toContain('接续日期')
  expect(desk.inspectWord(7, 1)).toContain('prior · date')
  expect(desk.inspectWord(7, 15)).toContain('解析 YYYYMMDD')
  expect(desk.inspectWord(2, 24)).toContain('str')
  expect(desk.inspectWord(8, 4)).toBeUndefined()
  expect(desk.inspectWord(11, 4)).toBeUndefined()
  expect(desk.inspectWord(5, 20)).toBeUndefined()
  expect(labels('# no changes')).toEqual([])
  expect(labels('task_')).toContain('identity_parameters')
  expect(labels('tasks.')).toContain('prices')
  expect(labels('tasks.prices.')).toContain('expected_exit_codes')
  expect(labels('parameters.组合.')).toContain('display_title')
  expect(labels('parameters.组合.type: ')).toEqual(['"str"', '"int"', '"bool"', '"float"'])
  expect(labels('tasks.prices.')).toContain('skip_when')
  expect(labels('helper: ')).not.toContain('as_of_date')
  expect(labels('tasks.prices.skip_when: ')).not.toContain('business_calendar')
  expect(labels('seeder.')).toContain('business_calendar')
  expect(labels('seeder.argv: ')).toContain('next_seeder_date')
  expect(labels('market.type: ')).toContain('prior')
  expect(labels('tasks.prices.initial_state: "P')).toEqual(['Initialized', 'Paused'])
  expect(labels('seeder.argv: ')).toContain('calendars.ALL_WEEKDAYS')
  expect(labels('seeder.argv: calendars.')).toEqual(
    expect.arrayContaining([
      'ALL_DAYS',
      'ALL_WEEKDAYS',
      'MONDAYS',
      'TUESDAYS',
      'WEDNESDAYS',
      'THURSDAYS',
      'FRIDAYS',
      'SATURDAYS',
      'SUNDAYS',
      'BEGIN_OF_MONTHS',
      'END_OF_MONTHS',
      'BEGIN_OF_YEARS',
      'END_OF_YEARS',
      'nth_business_day_of_month',
    ]),
  )
  expect(labels('market: calendars.ALL_WEEKDAYS.')).toContain('prev_bd')
  expect(labels('shift: prior.')).toContain('isoformat')
  expect(labels('shift: other.')).toEqual([])
  expect(labels('tasks.prices.argv: [f"{')).toEqual(expect.arrayContaining(['组合', 'prior', 'if']))
  expect(desk.getSuggestions('out: text.')).toContainEqual(expect.objectContaining({ insertText: 'join($0)' }))
  expect(desk.getSuggestions('out: prior.')).toContainEqual(expect.objectContaining({ insertText: 'isoformat()' }))
  expect(desk.getSuggestions('out: prior.(', 12)).toContainEqual(expect.objectContaining({ insertText: 'isoformat' }))
  desk.closeDesk()
})

it('renders comments, LCL literals, field names and f-string placeholders with independent scopes', () => {
  const desk = createDesk()
  expect(desk.tokenizeLine('enabled: True # on')).toEqual([
    [0, 'attribute.name'],
    [7, 'delimiter'],
    [9, 'keyword'],
    [14, 'comment'],
  ])
  expect(desk.tokenizeLine('name: f"{{}}{task_id}"')).toContainEqual([13, 'predefined'])
  expect(desk.tokenizeLine('value: int(0x1e)')).toContainEqual([7, 'type'])
  expect(desk.tokenizeLine('parameters.fund.type: "str"')).toContainEqual([22, 'type'])
  expect(desk.tokenizeLine('ratio: .75')).toContainEqual([7, 'number'])
  expect(desk.tokenizeLine('input: NEED_OVERRIDE')).toContainEqual([7, 'constant'])
  expect(desk.tokenizeLine('  tasks.行情.argv: ["tasks.行情.argv"]')).toEqual([
    [2, 'attribute.name'],
    [8, 'task.name'],
    [10, 'attribute.name'],
    [15, 'delimiter'],
    [17, 'delimiter'],
    [18, 'string'],
    [33, 'delimiter'],
  ])
  expect(desk.tokenizeLine('alias: tasks.行情.argv')).not.toContainEqual([13, 'task.name'])
  desk.getSuggestions('seeder.priority: 0')
  expect(desk.inspectWord(11, 3)).toContain('3000')
  expect(desk.inspectWord(11, 3)).toContain('9999')
  desk.closeDesk()
})

it('distinguishes dependency argument names from dates, comparisons and values inside formatted strings', () => {
  const desk = createDesk()
  for (const line of [
    'tasks.nav.depends: tasks.prices(as_of_date=previous_day(calendars.ALL_WEEKDAYS, as_of_date))',
    '    as_of_date = previous_day(calendars.ALL_WEEKDAYS, as_of_date),',
    'tasks.nav.argv: [f"{format_date(as_of_date = as_of_date)}"]',
  ]) {
    desk.getSuggestions(line)
    const label = line.indexOf('as_of_date')
    const value = line.lastIndexOf('as_of_date')
    expect(desk.inspectWord(11, label + 2)).toBeUndefined()
    expect(desk.inspectWord(11, value + 2)).toContain('业务日期')
    expect(desk.tokenizeLine(line)).toContainEqual([label, 'argument.name'])
    expect(desk.tokenizeLine(line)).toContainEqual([value, 'predefined'])
  }
  const check = 'tasks.nav.skip_when: as_of_date == prior'
  desk.getSuggestions(check)
  expect(desk.inspectWord(11, check.indexOf('as_of_date') + 2)).toContain('业务日期')
  const binding = 'tasks.prices.argv: [render(组合=组合)]'
  desk.getSuggestions(binding)
  expect(desk.inspectWord(11, binding.indexOf('组合') + 1)).toBeUndefined()
  expect(desk.inspectWord(11, binding.lastIndexOf('组合') + 1)).toContain('str')
  desk.closeDesk()
})

it('shows named and typed functions in completions and hovers even after formatting', () => {
  const desk = createDesk()
  const helper = 'demo: (name, book, day) -> ["python", name, book, f"{day}"]'
  const signature = 'callable(name: str, book: str, day: date) → list[str]'
  const source = [
    helper,
    'tasks.nav.argv: demo(task_id, 组合, as_of_date)',
    'tasks.nav.tags: ' + String.fromCharCode(92),
    '    de',
  ].join('\n')
  expect(desk.getSuggestions(source)).toContainEqual(
    expect.objectContaining({ label: 'demo', detail: signature, insertText: 'demo($0)' }),
  )
  expect(desk.inspectWord(11, 3)).toContain(signature)
  expect(desk.inspectWord(11, 10)).toContain('name · str')
  expect(desk.inspectWord(12, 18)).toContain(signature)
  expect(desk.inspectWord(12, 2)).toContain('list[str]')
  expect(desk.inspectWord(7, 10)).toContain('callable(ymd: str) → date')
  desk.getSuggestions('tasks.nav.env: {"A":1}')
  expect(desk.inspectWord(11, 2)).toContain('dict[str, int]')
  expect(desk.inspectWord(11, 2)).toContain('字段类型 `dict[str, str]`')
  desk.getSuggestions('parameters.组合.default: 10')
  expect(desk.inspectWord(11, 2)).toContain('字段类型 `str`')
  desk.getSuggestions('date_key: f"{{ref}} {to_ymd(prior)}"')
  expect(desk.inspectWord(11, 24)).toContain('callable(d: date) → str')
  expect(desk.inspectWord(11, 13)).toContain('str')
  desk.getSuggestions('prior_date: (cal, day) -> cal.prev_bd(day)')
  expect(desk.inspectWord(11, 31)).toContain('callable(d: date) → date')
  desk.closeDesk()
})

it('clears stale diagnostics after correcting a draft and cancels work on disposal', () => {
  vi.useFakeTimers()
  try {
    const desk = createDesk()
    expect(desk.markers).toHaveBeenCalledWith(desk.model, 'seedrail-lcl', [])
    desk.getSuggestions('tasks.fx.argv: [')
    vi.advanceTimersByTime(200)
    expect(desk.markers.mock.lastCall![2][0]).toMatchObject({ severity: 8, startLineNumber: 11, startColumn: 16 })
    desk.getSuggestions('tasks.prices.initial_state: "Paused"')
    vi.advanceTimersByTime(200)
    expect(desk.markers.mock.lastCall![2]).toEqual([])
    desk.getSuggestions('tasks.')
    desk.closeDesk()
    vi.runAllTimers()
    expect(desk.release).toHaveBeenCalledOnce()
    expect(desk.markers).toHaveBeenCalledTimes(3)
    createLclModel(desk.api, group)
    expect(desk.register).toHaveBeenCalledOnce()
    desk.closeDesk()
  } finally {
    vi.useRealTimers()
  }
})
