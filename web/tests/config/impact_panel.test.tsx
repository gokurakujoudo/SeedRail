import React from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { readRoute } from '../../src/desk_client'
import { ImpactPanel, describeIdentity } from '../../src/config/impact_panel'
import { useReferences } from '../../src/config/reference_peek'
import type { ConfigDesk } from '../../src/config/use_config_desk'

vi.mock('../../src/config/source_editor', () => ({
  SourceEditor: ({ value, initialLine }: { value: string; initialLine: number }) => (
    <pre data-testid="code">
      {initialLine} {value}
    </pre>
  ),
}))

const original = HTMLDialogElement.prototype.showModal
beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
})
afterEach(() => {
  HTMLDialogElement.prototype.showModal = original
  cleanup()
})

const proposal = 'tasks.close.argv: ["publish"]'
const day = '2026-12-04'
const key = { task_instance_id: 'nav().value', as_of_date: day }
const target = { task_instance_id: 'prices().publish', as_of_date: day }
const row = { template: 'nav', version: 'nav2', official: 2, task: 'publish', line: 2 }
const feed = { key, target, execution: 12, version: 0 }
const parent = { key, group: 'nav()', day }
const before = {
  enabled: true,
  parameters: { book: { type: 'str' } },
  identity_parameters: ['book'],
  task_names: ['publish'],
}
const report = {
  before,
  after: { enabled: true, task_names: ['close'] },
  official: 2,
  observation: 'current',
  restricted: true,
  references: [row, { ...row, template: 'quotes', pr: 1, task: '' }],
  runtime: {
    source: 'market',
    observed_at: '2026-12-04T08:00:00Z',
    future: [
      { ...parent, conflict: 'confirmed' },
      { ...parent, paused: true, conflict: 'possible' },
      { ...parent, problem: 'missing_source' },
      { ...parent, after: 'nav("UK")' },
      { ...parent, targets: [{ task: 'fix', target: 'nav().fix', day }] },
    ],
    candidates: [{ ...feed, condition: 'ANY' }],
    evidence: [{ ...feed, state: 'Success', number: 1, target_version: 0, target_number: 2 }],
  },
}
function createDesk() {
  const catalog = { files: [{ template: 'nav', published: 'nav2' }], versions: [row] }
  return {
    catalog,
    text: proposal,
    template: 'prices',
    leaveEditor: () => true,
    callConfig: vi.fn(async (action: string) => (action === 'status' ? catalog : report)),
    readVersion: vi.fn(async () => ({ ...row, source: 'tasks.value.argv: ["publish"]' })),
  } as unknown as ConfigDesk
}
function Files({ desk }: { desk: ConfigDesk }) {
  const {
    navigation: { jump },
    controls,
  } = useReferences(desk)
  return (
    <>
      {controls}
      <button onClick={() => jump({ template: 'prices', task: 'close' }, false)}>本地</button>
      <button onClick={() => jump({ template: 'nav', task: 'value' }, false)}>上游</button>
      <button onClick={() => jump({ template: 'nav', task: '' }, false)}>上游组</button>
      <button onClick={() => jump({ template: 'prices', task: 'close' }, true)}>下游</button>
      <button onClick={() => jump({ template: '', task: '' }, true)}>动态</button>
      <button onClick={() => jump({ template: 'prices', task: 'deleted' }, false)}>已删除</button>
    </>
  )
}
async function clickAction(name: string | RegExp) {
  fireEvent.click(await screen.findByRole('button', { name }))
}

it('separates verified collisions from suspended paths and opens the exact dispatch', async () => {
  const desk = createDesk()
  render(<ImpactPanel desk={desk} template="prices" source={proposal} auto />)
  await clickAction(/下游影响.*范围受限/)
  expect(await screen.findByText('同组同日冲突')).toBeTruthy()
  expect(screen.getByText('恢复后可能冲突')).toBeTruthy()
  expect(screen.getByText('目标改变')).toBeTruthy()
  expect(screen.getByText(/仅列有权查看/)).toBeTruthy()
  expect(screen.getByText('ANY')).toBeTruthy()
  expect(screen.getByText('Success')).toBeTruthy()
  const buttons = screen.getAllByRole('button', { name: key.task_instance_id })
  fireEvent.click(buttons[1])
  expect(readRoute()).toMatchObject({ id: key.task_instance_id, date: day, run: '12', source: 'market' })
  await clickAction('返回')
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('distinguishes offline, failed and restricted scans from no impact', async () => {
  const desk = createDesk()
  expect(describeIdentity({})).toContain('未激活')
  expect(describeIdentity({ error: 'bad input' })).toContain('bad input')
  vi.mocked(desk.callConfig)
    .mockRejectedValueOnce(Error('unreachable'))
    .mockResolvedValueOnce({ ...report, observation: 'offline', runtime: null })
    .mockResolvedValueOnce({ ...report, observation: 'restricted', runtime: null })
  render(<Files desk={desk} />)
  await clickAction('下游影响')
  await screen.findByText(/未核实.*unreachable/)
  await clickAction('重新核对')
  await screen.findByText(/Scheduler 暂不可用/)
  await clickAction('重新核对')
  await screen.findByText(/需要对应目录/)
  await clickAction('nav')
  expect((await screen.findByTestId('code')).textContent).toContain('2 tasks.value')
  fireEvent.keyDown(await screen.findByRole('dialog', { name: '关联源码' }), { key: 'Escape' })
  await clickAction('返回')
})

it('keeps a local draft while peeking at live definitions and reverse references', async () => {
  const desk = createDesk()
  render(<Files desk={desk} />)
  await clickAction('本地')
  expect((await screen.findByTestId('code')).textContent).toContain(proposal)
  await clickAction(/返回 · Esc/)
  await clickAction('上游')
  expect((await screen.findByTestId('code')).textContent).toContain('1 tasks.value')
  await clickAction(/返回 · Esc/)
  await clickAction('下游')
  await screen.findByText('动态或间接引用 · 待核实')
  expect(screen.queryByText('Success')).toBeNull()
  await clickAction('返回')
  await clickAction('动态')
  await screen.findByText(/未能定位静态/)
  await clickAction(/返回 · Esc/)
  await clickAction('已删除')
  await screen.findByText(/仍引用原 ID/)
  expect(desk.text).toBe(proposal)
})

it('never substitutes an active publication for unresolved history or a changed branch', async () => {
  const desk = createDesk()
  Object.assign(desk, { opened: { official: 1, version: 'v1' }, file: { published: 'v2' } })
  render(<Files desk={desk} />)
  await clickAction('本地')
  await screen.findByTestId('code')
  await clickAction('上游')
  await screen.findByText(/历史版本没有固定/)
  expect(desk.readVersion).not.toHaveBeenCalled()
  const actions = await screen.findAllByRole('button', { name: /返回 · Esc/ })
  fireEvent.click(actions.at(-1)!)
  await clickAction(/返回 · Esc/)
  await clickAction('下游影响')
  vi.mocked(desk.readVersion).mockRejectedValueOnce(Error('version_changed'))
  await clickAction('nav')
  await waitFor(() => expect(screen.getByText(/来源不可用或已变化/)).toBeTruthy())
})

it('reports a clean review, a task removal and an incomplete activation separately', async () => {
  const desk = createDesk()
  const full = { ...report, restricted: false, before, after: before, references: [{ ...row, active: true, line: 0 }] }
  const api = vi.mocked(desk.callConfig)
  api.mockResolvedValue(full)
  const view = render(<ImpactPanel desk={desk} template="prices" source="same" auto />)
  await clickAction(/下游影响.*已核对/)
  await screen.findByText(/main · v2 · 激活/)
  const dialog = await screen.findByRole('dialog', { name: '下游影响' })
  fireEvent.keyDown(dialog, { key: 'Tab' })
  expect(dialog.hasAttribute('open')).toBeTruthy()
  fireEvent.keyDown(dialog, { key: 'Escape' })
  expect(screen.queryByRole('dialog')).toBeNull()
  api.mockResolvedValue({ ...full, after: { ...before, task_names: [] } })
  view.rerender(<ImpactPanel desk={desk} template="prices" source="remove" auto />)
  await screen.findByRole('button', { name: /下游影响.*有变更/ })
  api.mockResolvedValue({ ...full, after: { error: 'invalid_group_preview' } })
  view.rerender(<ImpactPanel desk={desk} template="prices" source="invalid" auto />)
  await screen.findByRole('button', { name: /下游影响.*范围受限/ })
  api.mockRejectedValue(Error('offline'))
  view.rerender(<ImpactPanel desk={desk} template="prices" source="pending" auto />)
  await screen.findByRole('button', { name: /下游影响.*未核实/ })
})

it('releases stale responses after an operator compares another activation target', async () => {
  const desk = createDesk()
  let resolve!: (row: unknown) => void, reject!: (reason: Error) => void
  const api = vi.mocked(desk.callConfig)
  api
    .mockReturnValueOnce(
      new Promise((done) => {
        resolve = done
      }),
    )
    .mockReturnValueOnce(
      new Promise((_, fail) => {
        reject = fail
      }),
    )
  const view = render(<ImpactPanel desk={desk} template="prices" source="older" auto />)
  view.rerender(<ImpactPanel desk={desk} template="prices" source="older2" auto />)
  view.rerender(<ImpactPanel desk={desk} template="prices" source="new" auto />)
  await screen.findByRole('button', { name: /下游影响.*范围受限/ })
  await act(async () => {
    resolve({ ...report, restricted: false })
    reject(Error('invalid'))
  })
  expect(screen.getByRole('button', { name: /下游影响.*范围受限/ })).toBeTruthy()
})

it('opens the group definition and prevents a late live version or access error from replacing a newer position', async () => {
  const desk = createDesk()
  render(<Files desk={desk} />)
  await clickAction('上游组')
  expect((await screen.findByTestId('code')).textContent).toContain('1 tasks.value')
  // React mounts the editor before the effect that opens its native dialog.
  fireEvent.keyDown(await screen.findByRole('dialog', { name: '关联源码' }), { key: 'Tab' })
  await clickAction(/返回 · Esc/)
  for (const denied of [true, false]) {
    let finish!: () => void
    const reads = vi.mocked(desk.readVersion)
    reads.mockClear()
    reads.mockImplementationOnce(
      () =>
        new Promise((resolve, reject) => {
          finish = () =>
            denied ? reject(Error('revoked')) : resolve({ ...row, source: 'tasks.value.argv: ["old"]' } as any)
        }),
    )
    await clickAction('上游')
    await waitFor(() => expect(reads).toHaveBeenCalledOnce())
    await clickAction('本地')
    await act(async () => {
      finish()
    })
    expect(screen.getAllByRole('dialog')).toHaveLength(1)
    expect(screen.getByTestId('code').textContent).toContain(proposal)
    await clickAction(/返回 · Esc/)
  }
})

it('follows a visible future Seeder only after the user agrees to leave an unsaved draft', async () => {
  const desk = createDesk()
  const leave = vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true)
  Object.assign(desk, { leaveEditor: leave })
  history.replaceState({}, '', '/#page=config')
  const runtime = { ...report.runtime, future: [{ ...parent, day: '', after: parent.group }], truncated: true }
  vi.mocked(desk.callConfig).mockResolvedValue({ ...report, official: null, before: {}, restricted: false, runtime })
  render(<ImpactPanel desk={desk} template="prices" source={proposal} />)
  await clickAction('下游影响')
  await clickAction('nav()')
  expect(readRoute().page).toBe('config')
  await clickAction('nav()')
  expect(readRoute().id).toBe(key.task_instance_id)
})
