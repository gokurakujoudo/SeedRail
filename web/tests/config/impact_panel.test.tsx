import React from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { readRoute } from '../../src/desk_client'
import { openDocument } from '../../src/document_navigation'
import { ImpactPanel, describeIdentity } from '../../src/config/impact_panel'
import { useReferences } from '../../src/config/use_references'
import type { ConfigDesk } from '../../src/config/use_config_desk'
import { before, createDesk, day, key, parent, proposal, report, row } from './impact_fixture'

vi.mock('../../src/document_navigation', () => ({ openDocument: vi.fn() }))

const original = HTMLDialogElement.prototype.showModal
beforeEach(() => {
  vi.mocked(openDocument).mockReset().mockReturnValue(true)
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
})
afterEach(() => {
  HTMLDialogElement.prototype.showModal = original
  cleanup()
})

function Files({ desk }: { desk: ConfigDesk }) {
  const {
    navigation: { jump, cancelPending },
    controls,
  } = useReferences(desk)
  return (
    <>
      {controls}
      <button onClick={() => jump({ template: 'nav', task: 'value' }, false)}>上游</button>
      <button onClick={() => jump({ template: 'nav', task: '' }, false)}>上游组</button>
      <button onClick={() => jump({ template: 'nav', task: 'value' }, true)}>上游的引用</button>
      <button onClick={cancelPending}>本地</button>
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
  expect(openDocument).toHaveBeenCalledWith({
    page: 'tasks',
    id: key.task_instance_id,
    date: day,
    run: '12',
    source: 'market',
  })
  expect(screen.getByRole('dialog')).toBeTruthy()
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
  expect(openDocument).toHaveBeenCalledWith({
    page: 'config',
    template: 'nav',
    version: 'nav2',
    stamp: 'saved',
    line: '2',
  })
  expect(screen.queryByRole('dialog', { name: '关联源码' })).toBeNull()
  await clickAction('返回')
})

it('keeps a local draft while opening live definitions and reverse references', async () => {
  const desk = createDesk()
  render(<Files desk={desk} />)
  await clickAction('上游')
  expect(openDocument).toHaveBeenCalledWith({ page: 'config', template: 'nav', definition: 'value' })
  expect(screen.queryByRole('dialog')).toBeNull()
  await clickAction('下游')
  await screen.findByText('动态或间接引用 · 待核实')
  expect(screen.queryByText('Success')).toBeNull()
  await clickAction('返回')
  await clickAction('动态')
  await screen.findByText(/未能定位静态/)
  await clickAction('已删除')
  await screen.findByText(/仍引用原 ID/)
  expect(desk.text).toBe(proposal)
})

it('never substitutes an active publication for unresolved history', async () => {
  const desk = createDesk()
  Object.assign(desk, { opened: { official: 1, version: 'v1' }, file: { published: 'v2' } })
  render(<Files desk={desk} />)
  await clickAction('上游')
  await screen.findByText(/历史版本没有固定/)
  expect(desk.readVersion).not.toHaveBeenCalled()
  expect(openDocument).not.toHaveBeenCalled()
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

it('opens the group definition synchronously and keeps the draft if a new tab is blocked', async () => {
  const desk = createDesk()
  render(<Files desk={desk} />)
  await clickAction('上游组')
  expect(openDocument).toHaveBeenCalledWith({ page: 'config', template: 'nav', definition: '' })
  vi.mocked(openDocument).mockReturnValue(false)
  await clickAction('上游')
  await screen.findByText(/拦截/)
  expect(desk.text).toBe(proposal)
})

it('keeps the impact dialog and unsaved draft when following a future Seeder', async () => {
  const desk = createDesk()
  const leave = vi.fn()
  Object.assign(desk, { leaveEditor: leave })
  history.replaceState({}, '', '/#page=config')
  const runtime = { ...report.runtime, future: [{ ...parent, day: '', after: parent.group }], truncated: true }
  vi.mocked(desk.callConfig).mockResolvedValue({ ...report, official: null, before: {}, restricted: false, runtime })
  render(<ImpactPanel desk={desk} template="prices" source={proposal} />)
  await clickAction('下游影响')
  vi.mocked(openDocument).mockReturnValueOnce(false)
  await clickAction('nav()')
  await screen.findByText(/拦截/)
  expect(readRoute().page).toBe('config')
  await clickAction('nav()')
  expect(openDocument).toHaveBeenCalledWith({
    page: 'tasks',
    id: key.task_instance_id,
    date: day,
    source: 'market',
    runVersion: '0',
  })
  expect(leave).not.toHaveBeenCalled()
  expect(screen.queryByText(/拦截/)).toBeNull()
})

it('shows indeterminate progress and shares an in-flight check with the publication dialog', async () => {
  const desk = createDesk()
  let resolve!: (value: unknown) => void
  vi.mocked(desk.callConfig).mockReturnValueOnce(
    new Promise((done) => {
      resolve = done
    }),
  )
  render(<ImpactPanel desk={desk} template="prices" source={proposal} auto />)
  await clickAction(/下游影响.*核对中/)
  expect(screen.getByRole('progressbar').hasAttribute('value')).toBe(false)
  await act(async () => resolve(report))
  await waitFor(() => expect(screen.queryByRole('progressbar')).toBeNull())
  await clickAction('返回')
  expect(desk.callConfig).toHaveBeenCalledOnce()
  await clickAction(/下游影响/)
  expect(desk.callConfig).toHaveBeenCalledTimes(2)
})

it('drops late reads of upstream source after the user has selected a different reference', async () => {
  const desk = createDesk()
  let finish!: () => void
  const read = vi.mocked(desk.readVersion)
  read.mockImplementationOnce(
    () =>
      new Promise((done) => {
        finish = () => done({ ...row, source: 'tasks.value.argv: ["nav"]' } as any)
      }),
  )
  render(<Files desk={desk} />)
  await clickAction('上游的引用')
  await waitFor(() => expect(read).toHaveBeenCalledOnce())
  await clickAction('本地')
  await act(async () => finish())
  expect(screen.queryByRole('dialog')).toBeNull()
  await clickAction('上游的引用')
  await screen.findByText(/nav.value · 下游影响/)
  expect(desk.callConfig).toHaveBeenCalledWith('impact', { template: 'nav', source: 'tasks.value.argv: ["publish"]' })
})
