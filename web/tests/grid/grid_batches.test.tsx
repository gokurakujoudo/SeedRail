import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { it, expect, vi, afterEach, beforeEach } from 'vitest'
import { SessionGate } from '../../src/session_gate'
import { makeNetwork, observed, fridayKey, taskKey, initialRun, logTime } from '../monitor_fixture'

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
const click = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }))
const change = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
const sameDay = { task_instance_id: 'custody', as_of_date: taskKey.as_of_date }
const quote = {
  key: fridayKey,
  group: 'prices.A',
  state: 'Interrupted',
  version: 2,
  not_before: logTime,
  offset: 1,
  parents: [],
  candidate_parents: [],
  evidence_parents: [],
  inputs: [],
}
const nav = {
  ...quote,
  key: taskKey,
  state: 'Success',
  offset: 0,
  version: 0,
  parents: [fridayKey],
  candidate_parents: [fridayKey],
  evidence_parents: [fridayKey],
}
const valuation = {
  ...quote,
  key: sameDay,
  state: 'Ready',
  parents: [taskKey],
  candidate_parents: [taskKey],
  evidence_parents: [],
}
const daily = {
  day: fridayKey.as_of_date,
  submission: 'desk.friday',
  official: 1,
  changes: [{ task: 'quotes', version: 1, restricted: false }],
}
const batch = {
  id: 'history.reprice',
  created: logTime,
  kind: 'history',
  days: [
    daily,
    {
      ...daily,
      day: taskKey.as_of_date,
      submission: 'desk.monday',
      changes: [{ task: taskKey.task_instance_id, version: 0, restricted: false }],
    },
  ],
}
const pending = {
  id: 'desk.wait',
  created: '',
  kind: 'manual',
  days: [{ ...daily, waiting: true, changes: [] }],
}
const snapshot = {
  ...observed,
  items: [nav, quote, valuation],
  registered_total: 800,
  next_page: { day: daily.day, task: 'quotes' },
  registered_counts: { Ready: 1, Success: 789, Overdue: 9, Interrupted: 1 },
  batches: [batch, pending],
  batches_incomplete: true,
}
const first = {
  ...initialRun,
  definition: { parameters: {}, argv: ['quote', 'primary'], registered_deadline: null, deadline: logTime },
}
const revised = { ...first, version: 1, definition: { ...first.definition, argv: ['quote', 'backup'], deadline: null } }
const later = { ...first, version: 2, definition: { ...first.definition, argv: ['do-not-compare'] } }
async function openGroup() {
  const net = makeNetwork()
  net.data.grid = snapshot
  net.data.executions = { ...observed, items: [first, revised, later] }
  history.replaceState({}, '', '/#page=tasks&grid=group&target=prices.A&focus=valuation.A&dayKey=2026-02-09')
  render(<SessionGate />)
  await screen.findByLabelText('登记批次')
  return net
}
it('keeps actual status, dispatch and selection while comparing precise registration versions', async () => {
  const net = await openGroup()
  expect(screen.getByText(/3\/800/)).toBeTruthy()
  expect(screen.getByText('部分登记来源不完整')).toBeTruthy()
  change('登记批次', pending.id)
  expect(screen.getByText('等待整批生效')).toBeTruthy()
  expect(document.querySelector('[data-batch-change]')).toBeNull()
  change('登记批次', batch.id)
  expect(document.querySelectorAll('[data-batch-change]')).toHaveLength(2)
  expect(document.querySelector('.matrixCell[aria-pressed=true]')?.getAttribute('data-state')).toBe('Success')
  expect(document.querySelector('path[data-direction=upstream]')).toBeTruthy()
  fireEvent.click(screen.getByText('本页 2 个每日回执'))
  expect(screen.getByText('desk.friday')).toBeTruthy()
  expect(screen.getByText('desk.monday')).toBeTruthy()
  await click(/quotes 2026-02-06 Interrupted 换版/)
  const dialog = within(await screen.findByRole('dialog', { name: '登记版本' }))
  expect(await dialog.findByText('登记前 v0')).toBeTruthy()
  expect(dialog.getByText('本批 v1')).toBeTruthy()
  expect(dialog.getByText(/backup/)).toBeTruthy()
  expect(dialog.getByText(/执行延期/)).toBeTruthy()
  expect(dialog.queryByText(/do-not-compare/)).toBeNull()
  expect(dialog.queryByText('启动截止')).toBeNull()
  await click('关闭登记版本')
  await click(/valuation.A 2026-02-09 Success 新增/)
  expect(await screen.findByText('本批 v0')).toBeTruthy()
  expect(screen.queryByText(/登记前/)).toBeNull()
  await click('关闭登记版本')
  net.data.executions = { ...observed, items: [first, { ...first, version: 1 }] }
  await click(/quotes 2026-02-06 Interrupted 换版/)
  expect(await screen.findByText('版本已更新，登记定义相同')).toBeTruthy()
  await click('关闭登记版本')
  await click('退出回看')
  expect(document.querySelector('[data-batch-change]')).toBeNull()
})
it('does not expose a missing side or leave the comparison open after revocation', async () => {
  const net = await openGroup()
  net.data.executions = { ...observed, items: [revised] }
  change('登记批次', batch.id)
  await click(/quotes 2026-02-06 Interrupted 换版/)
  expect(await screen.findByText(/登记版本不可用/)).toBeTruthy()
  expect(screen.queryByText(/backup/)).toBeNull()
  net.data.grid = {
    ...snapshot,
    batches: [{ ...batch, days: [{ ...daily, changes: [{ task: 'quotes', version: 1, restricted: true }] }] }],
  }
  await click('刷新视图')
  expect(await screen.findByText(/原版本受限/)).toBeTruthy()
  net.data.grid = { ...snapshot, batches: [] }
  await click('刷新视图')
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})
it('folds contiguous segments and natural weeks independently and keeps coordinates for filters', async () => {
  const net = await openGroup()
  const fold = (name: string, index: number) => {
    const menu = screen.getByLabelText(name) as HTMLSelectElement
    change(name, menu.options[index].value)
  }
  expect(screen.getByText(/Interrupted/, { selector: '.matrixLegend span' })).toBeTruthy()
  fold('自然周', 1)
  expect(screen.getByText(/折叠区有 1/)).toBeTruthy()
  fold('自然周', 1)
  fold('相对日', 1)
  expect(screen.getByText('选中项已折叠')).toBeTruthy()
  await click('全部展开')
  const marked = screen.getByLabelText('valuation.A 2026-02-09 Success')
  const origin = marked.style.cssText
  change('显示状态', 'Success')
  await waitFor(() => expect(screen.getByLabelText(/quotes 2026/).hasAttribute('disabled')).toBe(true))
  expect(marked.style.cssText).toBe(origin)
  net.data.grid = { ...snapshot, next_page: null }
  await click('下一页')
  await screen.findByText('回到首页')
  expect(net.handle.mock.calls.some(([url]) => url.includes('before=2026-02-06&before_id=quotes'))).toBe(true)
  await click('回到首页')
  await waitFor(() => expect(location.hash).not.toContain('before=2026'))
})
