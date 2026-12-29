import React from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { render, fireEvent, screen, cleanup, waitFor, act } from '@testing-library/react'
import { SourcePanel } from '../../src/config/source_panel'
import { analyzeTemplate } from '../../src/config/lcl_analysis'
import type { ConfigDesk } from '../../src/config/use_config_desk'

vi.mock('../../src/config/lcl_language', () => ({
  getAnalysis: (model) => analyzeTemplate(model.getValue()),
  createLclModel: (api, source, refresh) => {
    refresh(analyzeTemplate(source).keys)
    return api.editor.createModel(source)
  },
}))
const draft = [
  'task_group_template_id:"pricing"',
  'parameters.desk.type:"str"',
  'parameters.desk.default:"HK"',
  'previous:(cal,d)->cal.prev_bd(d)',
  'seeder.business_calendar:calendars.ALL_WEEKDAYS',
  'tasks.主行情.argv: ["main", \\',
  '  desk]',
  'tasks.backup.argv: ["backup"]',
  'tasks.主行情.priority:9999',
].join('\n')

function openDraft(mine = true, upstream?: () => Promise<unknown>) {
  const callConfig = vi.fn()
  const editText = vi.fn()
  const opened = { template: 'pricing', version: 'a', stamp: 'first', branch: 'HK', source: draft, owner: 'Alice' }
  const desk = { opened, mine, rows: [opened], text: draft, callConfig, editText } as unknown as ConfigDesk
  let cursor: (e: unknown) => void
  let scroll: (e: unknown) => void
  let change: () => void
  let source = upstream ? draft + '\ntasks.backup.depends: groups.market(desk).missing' : draft,
    seq = 1
  if (upstream)
    Object.assign(desk, {
      text: source,
      catalog: {
        files: [{ template: 'market', published: 'v2' }],
        versions: [{ template: 'market', version: 'v2', official: 2 }],
      },
      readVersion: upstream,
    })
  const model = {
    isDisposed: vi.fn(() => false),
    getValue: () => source,
    getVersionId: () => seq,
    dispose: vi.fn(),
    getFullModelRange: () => ({ startLineNumber: 1, endLineNumber: 9 }),
  }
  const control = {
    getModel: () => model,
    updateOptions: vi.fn(),
    focus: vi.fn(),
    dispose: vi.fn(),
    getVisibleRanges: () => [{ startLineNumber: 8 }],
    setPosition: vi.fn(),
    revealLineInCenter: vi.fn(),
    onDidChangeCursorPosition: (fn) => (cursor = fn),
    onDidScrollChange: (fn) => (scroll = fn),
    onDidChangeModelContent: (fn) => (change = fn),
    createDecorationsCollection: vi.fn(() => ({ clear: vi.fn() })),
    pushUndoStop: vi.fn(),
    executeEdits: vi.fn((_, edits) => {
      seq++
      source = edits[0].text
      change()
    }),
  }
  const markers = vi.fn()
  vi.stubGlobal('monaco', {
    MarkerSeverity: { Warning: 4 },
    editor: { create: () => control, createModel: () => model, setModelMarkers: markers },
  })
  const { rerender } = render(<SourcePanel desk={desk} />)
  return {
    setBusy: (busy: boolean) => rerender(<SourcePanel desk={{ ...desk, busy }} />),
    callConfig,
    control,
    model,
    markers,
    editText,
    move: (lineNumber: number) => act(() => cursor({ position: { lineNumber } })),
    scrollDown: () => act(() => scroll({ scrollTopChanged: true })),
    revise: () => {
      seq++
    },
  }
}

const button = (name: string | RegExp) => screen.getByRole('button', { name })
const click = (name: string | RegExp) => fireEvent.click(button(name))
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('keeps the navigation and undo model alive while a preview temporarily locks the source', async () => {
  const { control, model, setBusy } = openDraft()
  await screen.findByText('主行情')
  click(/^backup/)
  setBusy(true)
  expect(control.dispose).not.toHaveBeenCalled()
  expect(control.updateOptions).toHaveBeenLastCalledWith({ readOnly: true })
  setBusy(false)
  expect(control.updateOptions).toHaveBeenLastCalledWith({ readOnly: false })
  expect(model.dispose).not.toHaveBeenCalled()
  expect(button(/^backup/).getAttribute('aria-current')).toBe('location')
})

it('marks stale upstream names in the current draft without turning warnings into errors', async () => {
  const upstream = vi.fn(async () => ({ source: 'tasks.daily.argv: ["ingest"]' }))
  const { markers, model } = openDraft(true, upstream)
  await waitFor(() =>
    expect(markers).toHaveBeenCalledWith(
      model,
      'seedrail-references',
      expect.arrayContaining([
        expect.objectContaining({
          message: expect.stringContaining('no task named missing'),
          severity: 4,
          source: 'SeedRail',
        }),
      ]),
    ),
  )
  expect(upstream).toHaveBeenCalledOnce()
})

it.each(['edited', 'disposed', 'closed'])(
  'drops a late warning when the market draft has been %s',
  async (condition) => {
    let resolve!: (item: unknown) => void
    const load = vi.fn(
      () =>
        new Promise((done) => {
          resolve = done
        }),
    )
    const { markers, model, revise } = openDraft(true, load)
    await waitFor(() => expect(load).toHaveBeenCalledOnce())
    markers.mockClear()
    if (condition === 'edited') revise()
    if (condition === 'disposed') model.isDisposed.mockReturnValue(true)
    if (condition === 'closed') cleanup()
    await act(async () => {
      resolve({ source: 'tasks.daily.argv: ["ingest"]' })
    })
    expect(markers).not.toHaveBeenCalled()
  },
)

it('resolves the price section against the current text while outline updates are pending', async () => {
  const { control } = openDraft()
  await screen.findByText('主行情')
  control.executeEdits('insert', [{ text: '# London\n' + draft }])
  click(/^主行情/)
  expect(control.setPosition).toHaveBeenLastCalledWith({ lineNumber: 7, column: 1 })
  control.executeEdits('replace', [{ text: 'seeder.enabled: False' }])
  click(/^主行情/)
  expect(control.setPosition).toHaveBeenCalledTimes(1)
})

it('jumps to a single heading per setup section and follows individual pricing tasks', async () => {
  const { control, move, scrollDown } = openDraft(false)
  await screen.findByText('主行情')
  expect(screen.queryByText('格式化')).toBeNull()
  for (const [index, label] of ['组定义', '参数', '中间变量', 'Seeder'].entries()) {
    const item = button(new RegExp('^' + label))
    expect(item.hasAttribute('aria-expanded')).toBe(false)
    fireEvent.click(item)
    expect(control.setPosition).toHaveBeenLastCalledWith({ lineNumber: [1, 2, 4, 5][index], column: 1 })
  }
  move(3)
  expect(button(/^参数/).getAttribute('aria-current')).toBe('location')
  for (const field of ['desk', 'previous', 'business_calendar', 'task_group_template_id'])
    expect(screen.queryByText(field)).toBeNull()
  click(/^主行情/)
  expect(control.setPosition).toHaveBeenCalledWith({ lineNumber: 6, column: 1 })
  expect(control.createDecorationsCollection).toHaveBeenCalledTimes(5)
  scrollDown()
  expect(button(/^backup/).getAttribute('aria-current')).toBe('location')
  move(7)
  expect(button(/^主行情/).getAttribute('aria-current')).toBe('location')
  move(9)
  expect(button(/^主行情/).getAttribute('aria-current')).toBe('location')
  click(/^任务/)
  expect(screen.queryByText('主行情')).toBeNull()
  click('收起大纲')
  expect(screen.queryByText('主行情')).toBeNull()
  click('展开大纲')
  expect(screen.queryByText('desk')).toBeNull()
  expect(screen.queryByText('主行情')).toBeNull()
  click(/^任务/)
  expect(screen.getByText('主行情')).toBeTruthy()
})

it('replaces the unsaved buffer once and keeps a newer edit when formatting finishes late', async () => {
  const { callConfig, editText, control, revise } = openDraft()
  await screen.findByText('主行情')
  const text = draft.replace(':"pricing"', ': "pricing"')
  callConfig.mockResolvedValueOnce({ source: text })
  click('格式化')
  await waitFor(() => expect(editText).toHaveBeenCalledWith(text))
  expect(control.pushUndoStop).toHaveBeenCalledTimes(2)
  expect(callConfig).toHaveBeenCalledWith('format', {
    template: 'pricing',
    version: 'a',
    stamp: 'first',
    source: draft,
  })
  callConfig.mockResolvedValueOnce({ source: text })
  click('格式化')
  await screen.findByText('已符合格式。')
  callConfig.mockResolvedValueOnce({ issue: 'syntax', line: 6 })
  click('格式化')
  await screen.findByText(/第 6 行/)
  expect(control.setPosition).toHaveBeenCalledWith({ lineNumber: 6, column: 1 })
  callConfig.mockImplementationOnce(async () => {
    revise()
    return { source: draft }
  })
  click('格式化')
  await screen.findByText(/内容已变化/)
  callConfig.mockRejectedValueOnce(Error('支线已更新'))
  click('格式化')
  await screen.findByText('支线已更新')
  expect(control.executeEdits).toHaveBeenCalledTimes(1)
})
