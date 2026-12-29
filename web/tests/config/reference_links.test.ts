import type * as Monaco from 'monaco-editor'
import { expect, it, vi } from 'vitest'
import type { ConfigDesk } from '../../src/config/use_config_desk'
import { inspectReferences } from '../../src/config/reference_signatures'
import { analyzeTemplate } from '../../src/config/lcl_analysis'
import {
  bridges,
  describeGroup,
  completeLinks,
  locateTask,
  readActive,
  resolveLink,
} from '../../src/config/reference_links'
import { bindNavigation } from '../../src/config/editor_navigation'

const code = [
  'seeder.argv: seed_next(next_seeder_date)',
  'tasks.nav.argv: ["publish-nav"]',
  'tasks.nav.depends: tasks.open & groups["market-close"](to_code(portfolio)).close',
  'prices: groups.market(portfolio)',
  'tasks.nav.depends: prices.publish | groups.market(portfolio).publish',
  '# tasks.closed',
  '"tasks.closed"',
  'tasks.nav.depends: groups.market( \\',
  '    portfolio \\',
  ').prior',
].join('\n')
const model = { getValue: () => code } as Monaco.editor.ITextModel

it('never jumps from a dynamically chosen upstream to the local Seeder or a local parameter', () => {
  const source = [
    'seeder.business_calendar: calendars.ALL_DAYS',
    'parameters.book.type: "str"',
    'tasks.nav.depends: groups[venue](book).seeder',
    'tasks.close.depends: groups.market(book).publish',
    'tasks.delta.depends: groups[venue](book).book',
  ].join('\n')
  for (const line of [3, 5]) {
    expect(resolveLink(source, line, source.split('\n')[line - 1].length, 'nav')).toBeUndefined()
  }
  expect(resolveLink(source, 3, source.split('\n')[2].indexOf('book') + 1, 'nav')).toEqual({
    template: 'nav',
    task: '',
    line: 2,
  })
})

it('keeps optional upstream members out of the local Seeder namespace', () => {
  const header = 'seeder.business_calendar: calendars.ALL_DAYS'
  for (const owner of ['groups[venue]', 'groups.market', 'groups["asia-fx"]']) {
    const line = 'tasks.close.depends: ' + owner + '(book)?.seeder'
    const link = resolveLink(header + '\n' + line, 2, line.indexOf('seeder') + 1, 'nav')
    if (owner === 'groups[venue]') expect(link).toBeUndefined()
    else expect(link).toEqual({ template: owner === 'groups.market' ? 'market' : 'asia-fx', task: 'seeder' })
  }
})

it('verifies optional members against the upstream template and suggests its tasks', async () => {
  const link = { desk: createDesk(), jump: vi.fn() }
  const local = { getValue: () => code } as Monaco.editor.ITextModel
  bridges.set(local, () => link)
  const completions = new Map()
  await completeLinks(local, 'groups.market()?.', completions)
  expect([...completions.keys()]).toEqual(['publish', 'seeder'])
  const source = analyzeTemplate('tasks.close.depends: groups.market()?.previous')
  expect(source.issues.some((issue) => issue.message.includes('Unknown name'))).toBe(false)
  expect(source.types.get('tasks.close.depends')).toBe('Dependency')
  const notices = await inspectReferences(link, source)
  expect(notices.at(-1)?.message).toContain('no task named previous')
})

function createDesk() {
  const files = [
    { template: 'market', published: 'live' },
    { template: 'market-close', published: 'daily' },
    { template: 'off', published: 'v1', disabled: true },
    { template: 'old' },
  ]
  const catalog = { files, versions: [{ template: 'market', version: 'live', official: 2 }] }
  return {
    catalog,
    template: 'nav',
    callConfig: vi.fn(async () => catalog),
    readVersion: vi.fn(async () => ({ official: 2, source: 'tasks.publish.argv: ["write"]' })),
  } as unknown as ConfigDesk
}

it('finds nested group calls, aliases and multiline targets without navigating arbitrary text', () => {
  const target = (line: number, search: string) =>
    resolveLink(code, line, code.split('\n')[line - 1].indexOf(search) + 1, 'nav')
  expect(target(1, 'seeder')).toEqual({ template: 'nav', task: 'seeder' })
  expect(target(2, 'nav')).toEqual({ template: 'nav', task: 'nav' })
  expect(target(3, 'open')).toEqual({ template: 'nav', task: 'open' })
  expect(target(3, '.close')?.task).toBeUndefined()
  expect(target(3, ').close')).toBeUndefined()
  expect(resolveLink(code, 3, code.split('\n')[2].length, 'nav')).toEqual({ template: 'market-close', task: 'close' })
  expect(target(5, 'publish')).toEqual({ template: 'market', task: 'publish' })
  expect(target(5, 'groups.market')).toEqual({ template: 'market', task: '' })
  expect(target(3, 'market-close')).toEqual({ template: 'market-close', task: '' })
  expect(resolveLink(code, 5, code.split('\n')[4].length, 'nav')).toEqual({ template: 'market', task: 'publish' })
  expect(target(6, 'closed')).toBeUndefined()
  expect(target(7, 'closed')).toBeUndefined()
  expect(target(10, 'prior')).toEqual({ template: 'market', task: 'prior' })
  const remote = 'day: groups.market(book).seeder.business_calendar.prev_bd(as_of_date)'
  expect(resolveLink(remote, 1, remote.indexOf('calendar') + 1, 'nav')).toEqual({ template: 'market', task: 'seeder' })
  expect(locateTask(code, 'seeder')).toBe(1)
  expect(locateTask(code, 'nav')).toBe(2)
  expect(locateTask(code, 'prior')).toBe(0)
})

it('warns on changed upstream identity types, arity and task names without treating absent tasks as syntax errors', async () => {
  const desk = createDesk()
  const link = { desk, jump: vi.fn() }
  const source = [
    'identity_parameters: ["book", "year"]',
    'parameters.book.type: "str"',
    'parameters.year.type: "int"',
    'tasks.publish.argv: ["close"]',
  ].join('\n')
  vi.mocked(desk.readVersion).mockResolvedValue({ source } as any)
  const rules = [
    'parameters.book.type: "str"',
    'tasks.nav.depends: groups.market(book, 2026).publish',
    'tasks.missing.depends: groups.market(book).publish',
    'tasks.options.depends: groups.market(book, True).publish',
    'tasks.unlisted.depends: groups.market("UK", "2026").archive',
    'tasks.late.depends: groups.unknown().publish',
    'tasks.experiment.depends: groups[name](book).close',
  ].join('\n')
  const notices = await inspectReferences(link, rules)
  bridges.set(model, () => link)
  const signature = await describeGroup(model, 'tasks.nav.depends: groups.market(choose("a","b"),')
  expect(signature?.value.activeParameter).toBe(1)
  expect(signature?.value.signatures[0].label).toBe('groups.market(book: str, year: int)')
  signature?.dispose()
  expect(await describeGroup(model, 'groups.market(book, year).publish(')).toBeUndefined()
  expect(notices.map((n) => n.startLineNumber)).toEqual([3, 4, 5, 5, 6, 7])
  expect(notices[0].message).toContain('book: str, year: int')
  expect(notices[3].message).toContain('no task named archive')
  expect(notices.at(-1)?.message).toContain('dynamic')
  expect(desk.readVersion).toHaveBeenCalledOnce()
  const history = await inspectReferences({ ...link, historical: true }, rules)
  expect(history[0].message).toContain('historical')
  expect(desk.readVersion).toHaveBeenCalledOnce()
})

it('restricts completions to active groups and reads the correct permitted version', async () => {
  const desk = createDesk()
  const listeners: Record<string, any> = {}
  const control = {
    onKeyDown: (cb: unknown) => (listeners.key = cb),
    createDecorationsCollection: () => ({ clear: vi.fn() }),
    getPosition: () => ({ lineNumber: 2, column: 8 }),
  }
  const jump = vi.fn()
  const reveal = vi.fn()
  bindNavigation(control as unknown as Monaco.editor.IStandaloneCodeEditor, model, () => ({ desk, jump }), reveal)
  const keys = async (text: string) => {
    const entries = new Map()
    await completeLinks(model, text, entries)
    return [...entries.keys()]
  }
  expect(await keys('tasks.fix.depends: tasks.')).toEqual(['nav'])
  expect(await keys('groups.')).toEqual(['market', 'off', 'old'])
  expect(await keys('groups[')).toEqual(['"market"', '"market-close"', '"off"', '"old"'])
  expect(await keys('groups["')).toEqual(['market', 'market-close', 'off', 'old'])
  expect(await keys('groups.market(portfolio).')).toEqual(['publish', 'seeder'])
  expect(await keys('groups.unknown().')).toEqual([])
  await expect(readActive(desk, 'off')).rejects.toThrow(/无法定位/)
  listeners.key({ browserEvent: { key: 'Home' } })
  listeners.key({ browserEvent: { key: 'F12' }, shiftKey: true, preventDefault: vi.fn(), stopPropagation: vi.fn() })
  expect(jump).toHaveBeenCalledWith({ template: 'nav', task: 'nav' }, true)
  listeners.key({ browserEvent: { key: 'F12' }, shiftKey: false, preventDefault: vi.fn(), stopPropagation: vi.fn() })
  expect(reveal).toHaveBeenCalledWith(2, 1)
  expect(jump).toHaveBeenCalledOnce()
})

it('keeps historical or inaccessible templates out of live signature help and navigation', async () => {
  const desk = createDesk()
  const local = { getValue: () => code } as Monaco.editor.ITextModel
  const completions = new Map()
  expect(await describeGroup(local, 'groups.market(')).toBeUndefined()
  bridges.set(local, () => ({ desk, jump: vi.fn(), historical: true }))
  expect(await describeGroup(local, 'groups.market(')).toBeUndefined()
  await completeLinks(local, 'groups.market().', completions)
  expect(completions.size).toBe(0)
  bridges.set(local, () => ({ desk, jump: vi.fn() }))
  expect(await describeGroup(local, 'tasks.mark.depends: tasks.close(')).toBeUndefined()
  expect(await describeGroup(local, 'groups.old(')).toBeUndefined()
  expect(desk.readVersion).not.toHaveBeenCalled()
  vi.mocked(desk.readVersion).mockRejectedValueOnce(Error('access_denied'))
  expect(await describeGroup(local, 'groups.market(')).toBeUndefined()
  expect(await describeGroup(local, 'groups.market(')).toBeDefined()
  expect(desk.readVersion).toHaveBeenCalledTimes(2)
  const alias = 'feed: other(book)\ntasks.mark.depends: feed.close'
  expect(resolveLink(alias, 2, 23, 'nav')).toEqual({ template: 'nav', task: '', line: 1 })
  expect(resolveLink(alias, 2, 28, 'nav')).toBeUndefined()
  expect(resolveLink('x: other(book).value', 1, 16, 'nav')).toBeUndefined()
  expect(resolveLink('x: groups[code](book).value', 1, 6, 'nav')).toBeUndefined()
  const scoped = 'parameters.book.type: "str"\ndemo: (book) -> [book]'
  expect(resolveLink(scoped, 2, 18, 'nav')).toEqual({ template: 'nav', task: '', line: 2 })
  expect(resolveLink(scoped.replace('->', '-> \\\n'), 3, 3, 'nav')).toEqual({ template: 'nav', task: '', line: 2 })
  expect(resolveLink('', 3, 1, 'nav')).toBeUndefined()
})

it.each(['enabled: False', 'identity_parameters: fields', 'identity_parameters: [book]'])(
  'does not guess a signature when a published source contains %s',
  async (source) => {
    const desk = createDesk()
    vi.mocked(desk.readVersion).mockResolvedValue({ source } as any)
    const notices = await inspectReferences(
      { desk, jump: vi.fn() },
      'tasks.nav.depends: groups["market"]("UK").publish',
    )
    expect(notices).toHaveLength(1)
    expect(notices[0].message).toContain('Cannot verify')
  },
)

it('leaves dynamic identity arguments for preview and handles calls while they are being typed', async () => {
  const desk = createDesk()
  const link = { desk, jump: vi.fn(), template: 'nav' }
  const source = 'identity_parameters: ["desk"]\ntasks.publish.argv: ["daily"]'
  vi.mocked(desk.readVersion).mockResolvedValue({ source } as any)
  const code = [
    'local: groups.market(normalize(book))',
    'tasks.nav.depends: groups.market("HK").publish',
    'tasks.alert.depends: groups.market(unresolved).seeder',
    'tasks.prior.depends: groups.market',
    'tasks.fix.depends: groups.market(',
  ].join('\n')
  expect(await inspectReferences(link, code)).toEqual([])
  const other = createDesk()
  const calls = await inspectReferences({ desk: other, jump: vi.fn() }, 'tasks.nav.depends: groups.market().publish')
  expect(calls).toEqual([])
  Object.assign(other, { opened: { official: 1, version: 'old' }, file: { published: 'live' } })
  const history = await inspectReferences({ desk: other, jump: vi.fn() }, 'tasks.nav.depends: groups.market().publish')
  expect(history[0].message).toContain('historical')
})

it('resolves a safe local task reference without mistaking another receiver for the task namespace', () => {
  for (const text of ['tasks?.close', 'tasks . close']) {
    const local = 'tasks.report.depends: ' + text
    expect(resolveLink(local, 1, local.length, 'nav')).toEqual({ template: 'nav', task: 'close' })
    const member = 'tasks.report.depends: other.' + text
    expect(resolveLink(member, 1, member.length, 'nav')).toBeUndefined()
  }
})

it('handles F12 on a dynamic dependency without jumping to an unrelated template', () => {
  const desk = createDesk()
  const jump = vi.fn()
  const key = vi.fn()
  const control = {
    onKeyDown: key,
    getPosition: () => ({ lineNumber: 6, column: 7 }),
  } as unknown as Monaco.editor.IStandaloneCodeEditor
  const local = { getValue: () => code } as Monaco.editor.ITextModel
  bindNavigation(control, local, () => ({ desk, jump, template: 'nested' }), vi.fn())
  const handler = key.mock.calls[0][0]
  handler({ browserEvent: { key: 'F12' }, shiftKey: false, preventDefault: vi.fn(), stopPropagation: vi.fn() })
  expect(jump).toHaveBeenCalledWith({ template: '', task: '' }, false)
})
