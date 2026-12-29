import React from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { HistoryComparison, type HistoryPlan } from '../src/seeders/history_comparison'
import { historyPlan } from './history_fixture'

const day = '2026-12-11'
const original = { task_id: 'publish_nav', priority: 3000, restricted: true }
const old = {
  day,
  key: 'input',
  task: 'publish_nav',
  version: 3,
  decision: 'choose',
  before: original,
  after: original,
  execution: 10,
  worker: 'ldn',
  requires_worker_stop: true,
  latest_ever_dispatched: true,
  reason: 'This task has a previous attempt or dispatch.',
}
const newDay = {
  day: '2026-12-14',
  key: 'output',
  task: 'calculate_nav',
  decision: 'add',
  version: null,
  after: { task_id: 'calculate_nav' },
}
const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name })
const click = (name: string) => fireEvent.click(button(name))
function inspect(plan: HistoryPlan) {
  const back = vi.fn(),
    submit = vi.fn()
  const draw = (plan: HistoryPlan, busy = false) => <HistoryComparison {...{ plan, back, submit, busy }} rechecked />
  const view = render(draw(plan))
  return { back, submit, update: (next: HistoryPlan, busy = false) => view.rerender(draw(next, busy)) }
}
afterEach(cleanup)

it('discards confirmed risks on re-preview and only reports changes in currently visible rows', () => {
  const now = historyPlan('first', [old, newDay])
  const { update, submit } = inspect(now)
  click('全部重叠项换版')
  click('核对影响 · 2 项')
  fireEvent.click(screen.getByLabelText(/已核对 1 条待停/))
  update(now, true)
  expect(button('确认整批登记').disabled).toBe(true)
  expect(button('返回选择').disabled).toBe(true)
  const changes: HistoryPlan['changes'] = {
    official: 1,
    sequence: 1,
    days: [
      { day, parameters: 'changed' },
      { day: newDay.day, parameters: 'unknown' },
      { day: '1998-01-01', parameters: 'same' },
    ],
    stops_added: ['input', 'private'],
    stops_removed: ['output'],
  }
  update(
    historyPlan('first', [old, newDay], {
      reference: 'fresh',
      context: { ...now.context, sequence: 2 },
      changes,
    }),
  )
  expect(screen.getByText(/主线 v1 → v1.*激活序号 1 → 2/)).toBeTruthy()
  expect(screen.getByText(/2026-12-11.*实参变化/)).toBeTruthy()
  expect(screen.getByText(/2026-12-14.*实参无法核对/)).toBeTruthy()
  expect(screen.getByText(/新增待停风险.*publish_nav/)).toBeTruthy()
  expect(screen.getByText(/解除待停风险.*calculate_nav/)).toBeTruthy()
  expect(screen.queryByText(/1998-01-01|private/)).toBeNull()
  expect(screen.queryByLabelText(/已核对 1 条待停/)).toBeNull()
  expect(button('核对影响 · 1 项').disabled).toBe(true)
  expect(submit).not.toHaveBeenCalled()
  update(
    historyPlan('changed-worker', [{ ...old, execution: 12 }, newDay], {
      changes: { ...changes, stops_added: ['input'], stops_removed: ['input'] },
    }),
  )
  expect(screen.getByText(/待停执行已变化.*执行 ID 12/)).toBeTruthy()
  expect(screen.queryByText(/新增待停风险|解除待停风险/)).toBeNull()
  click('比较可见项')
  expect(screen.getByText(/双方均不比较/)).toBeTruthy()
  expect(screen.getByText(/还有不可展示的差异/)).toBeTruthy()
  update(historyPlan('new', [newDay]))
  expect(screen.queryByText(/解除待停风险|新增待停风险|publish_nav|关闭比较/)).toBeNull()
  expect(screen.getByText(/无法对照上次预览/)).toBeTruthy()
})

it.each([
  [old, { ...newDay, requires_worker_stop: undefined }],
  [old, { ...newDay, key: old.key }],
  [{ ...old, execution: null }],
  [{ ...newDay, after: null }],
])('rejects a malformed or ambiguous review before rendering any definitions', (...rows) => {
  const { back } = inspect(historyPlan('bad', rows))
  expect(screen.getByRole('alert').textContent).toContain('重新预览')
  expect(screen.queryByRole('button', { name: /核对影响/ })).toBeNull()
  expect(screen.queryByText(/publish_nav|calculate_nav/)).toBeNull()
  click('调整范围')
  expect(back).toHaveBeenCalledOnce()
})

it('finds a blocking addition on a filtered date and keeps bulk decisions global', () => {
  const conflict = { ...newDay, invalid_window: true }
  const { update } = inspect(historyPlan('invalid', [old, conflict]))
  click(day + ' 全部 1 项')
  click('全部重叠项保留')
  expect(button('核对影响 · 1 项').disabled).toBe(true)
  expect(screen.getByText(/筛选外仍有 0 项待决定、1 项时间冲突/)).toBeTruthy()
  click('定位时间冲突 1 项')
  expect(document.activeElement).toBe(button('查看拟登记 v0'))
  expect(screen.queryByLabelText('换版 ' + day + ' publish_nav')).toBeNull()
  click('显示全部')
  update(historyPlan('repaired', [old, newDay]))
  expect(screen.queryByRole('alert')).toBeNull()
  click(day + ' 待决定 1 项')
  click(day + ' 待决定 1 项')
  expect(screen.queryByText('显示全部')).toBeNull()
  click('全部重叠项保留')
  click('核对影响 · 1 项')
  expect(screen.getByText(/2026-12-11.*保留 1 项/)).toBeTruthy()
  expect(screen.queryByLabelText(/已核对.*待停/)).toBeNull()
})

it('supports keyboard navigation from day 25 back to the unfiltered review', () => {
  const rows = Array.from({ length: 25 }, (_, index) => ({
    ...newDay,
    key: 'row' + index,
    day: '2026-11-' + String(index + 1).padStart(2, '0'),
  })).reverse()
  inspect(historyPlan('monthly', rows))
  const calendar = within(screen.getByRole('region', { name: '按业务日核对' }))
  expect(calendar.getAllByRole('button', { name: /全部 1 项/ })[0].textContent).toContain('2026-11-01')
  const toggle = calendar.getByRole('button', { name: '2026-11-25 按分类筛选' })
  fireEvent.click(toggle)
  expect(toggle.getAttribute('aria-expanded')).toBe('true')
  fireEvent.click(toggle)
  expect(toggle.getAttribute('aria-expanded')).toBe('false')
  const last = calendar.getByRole('button', { name: '2026-11-25 全部 1 项' })
  const first = calendar.getByRole('button', { name: '2026-11-01 全部 1 项' })
  first.focus()
  fireEvent.keyDown(first, { key: 'End' })
  expect(document.activeElement).toBe(last)
  fireEvent.keyDown(last, { key: 'Home' })
  expect(document.activeElement).toBe(first)
  fireEvent.keyDown(first, { key: 'End' })
  fireEvent.click(last)
  expect(document.activeElement).toBe(last)
  click('查看拟登记 v0')
  click('关闭比较')
  expect(document.activeElement).toBe(button('查看拟登记 v0'))
  click('显示全部')
  expect(screen.getAllByText('查看拟登记 v0')).toHaveLength(25)
  click('核对影响 · 25 项')
  expect(screen.getByRole('region', { name: '整批影响' }).textContent).toContain('2026-11-25')
  click('返回选择')
  expect(document.activeElement).toBe(button('核对影响 · 25 项'))
})
