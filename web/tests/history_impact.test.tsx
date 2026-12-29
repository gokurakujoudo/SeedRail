import React from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { HistoryComparison, type HistoryPlan } from '../src/seeders/history_comparison'
import { impactAt } from '../src/seeders/history_impact'
import { historyPlan, observed } from './history_fixture'

const fri = '2026-12-11',
  mon = '2026-12-14'
const task = 'fund_nav("UK").calculate_nav'
const original = {
  task_id: 'calculate_nav',
  priority: 3000,
  argv: ['nav', 'UK', fri],
  parameter_text: '{"portfolio":"UK","size":9007199254740992}',
  initial_state: 'Initialized',
  skip_when: false,
}
const exact = '{"portfolio":"UK","size":9007199254740993}'
const next = { ...original, argv: [...original.argv, '--rounding', 'half_even'], parameter_text: exact }
const overlap = {
  day: fri,
  task,
  key: 'opaque/last',
  version: 3,
  state: 'Running',
  decision: 'choose',
  latest_execution_id: 42,
  execution: 42,
  execution_number: 2,
  worker: 'ldn',
  requires_worker_stop: true,
  current_priority: 8000,
  latest_ever_dispatched: true,
  downstream: ['publish'],
  after: next,
  before: original,
  same: false,
}
const added = {
  day: mon,
  task,
  key: 'opaque/first',
  version: null,
  decision: 'add',
  downstream: ['publish'],
  after: { ...next, argv: ['nav', 'UK', mon], not_before: observed },
}
const options = {
  context: { official: 8, sequence: 12, origin_day: fri, origin_official: 7 },
  days: [mon, fri].map((day) => ({ day, group: 'fund_nav("UK")', omitted: ['fx_fix'], parameter_text: exact })),
}
const batch = () => historyPlan('frozen', [added, overlap], options)
const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name })
const click = (name: string) => fireEvent.click(button(name))
const swap = () => screen.getByLabelText<HTMLInputElement>('换版 ' + fri + ' ' + task)
const stop = () => screen.getByLabelText<HTMLInputElement>('已核对 1 条待停执行，整批将等待')
const title = '核对影响 · 2 项'
const finish = '确认整批登记'
const summary = '新增 1 · 自动换版 0 · 手选换版 0 · 保留 0 · 待决定 1'
function renderReview(plan = batch()) {
  const submit = vi.fn()
  const back = vi.fn()
  const draw = (plan: HistoryPlan, busy = false) => (
    <HistoryComparison plan={plan} busy={busy} back={back} submit={submit} range rechecked />
  )
  const view = render(draw(plan))
  return { submit, back, update: (next: HistoryPlan, busy = false) => view.rerender(draw(next, busy)) }
}
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

it('keeps Friday decisions, stop risks and unique consumer IDs visible in a Monday-only view', () => {
  const { submit } = renderReview()
  expect(document.activeElement).toBe(screen.getByRole('heading', { name: '核对补登记' }))
  expect(screen.getByText(summary)).toBeTruthy()
  expect(screen.getByText(/参数取自 2026-12-11.*主线 v7/)).toBeTruthy()
  expect(screen.getByText(/本次求值.*主线 v8.*激活序号 12/)).toBeTruthy()
  expect(screen.getByText('v3')).toBeTruthy()
  expect(screen.queryByRole('button', { name: fri + ' 待停 1 项' })).toBeNull()
  click(mon + ' 新增 1 项')
  expect(button('核对影响 · 1 项').disabled).toBe(true)
  expect(screen.getByText(/筛选外有 1 项重叠/)).toBeTruthy()
  click('定位待决定 1 项')
  expect(document.activeElement).toBe(swap())
  fireEvent.click(swap())
  expect(document.activeElement).toBe(button('显示全部'))
  expect(button(fri + ' 待停 1 项')).toBeTruthy()
  click('显示全部')
  fireEvent.click(swap())
  expect(button('核对影响 · 1 项').disabled).toBe(false)
  expect(screen.queryByRole('button', { name: fri + ' 待停 1 项' })).toBeNull()
  click(mon + ' 全部 1 项')
  click('反选全部重叠项')
  click(title)
  const confirmation = within(screen.getByRole('region', { name: '整批影响' }))
  expect(confirmation.getByText(/可见直接下游 1 个任务 ID/)).toBeTruthy()
  expect(confirmation.getByText(/2026-12-11 fund_nav.*ldn.*执行 ID 42/)).toBeTruthy()
  expect(confirmation.getByText(/2026-12-14 fund_nav/)).toBeTruthy()
  expect(button(finish).disabled).toBe(true)
  fireEvent.click(stop())
  click('返回选择')
  expect(document.activeElement).toBe(button(title))
  click(title)
  expect(stop().checked).toBe(false)
  fireEvent.click(stop())
  click(finish)
  click(finish)
  expect(submit).toHaveBeenCalledTimes(1)
  expect(submit).toHaveBeenCalledWith(['opaque/last'])
})

it('compares positional argv, exact database literals, live priority and additions, then restores focus', () => {
  renderReview()
  click(fri + ' 实参与范围')
  expect(screen.getByText(exact)).toBeTruthy()
  expect(screen.getByText(/未选 · fx_fix/)).toBeTruthy()
  click('比较版本')
  expect(screen.getByText(/当前执行 8000.*版本 3000.*拟登记 3000/)).toBeTruthy()
  expect(screen.getByText(/参数 3.*新增.*--rounding/)).toBeTruthy()
  expect(screen.getByText(/参数 4.*新增.*half_even/)).toBeTruthy()
  expect(screen.getByText(original.parameter_text)).toBeTruthy()
  expect(screen.getAllByText(exact)).toHaveLength(2)
  fireEvent.keyDown(button('关闭比较'), { key: 'Escape' })
  expect(document.activeElement).toBe(button('比较版本'))
  click('查看拟登记 v0')
  expect(screen.getByRole('columnheader', { name: /拟登记.*v0/ })).toBeTruthy()
  expect(screen.queryByLabelText('仅看差异')).toBeNull()
  click('关闭比较')
  expect(document.activeElement).toBe(button('查看拟登记 v0'))
  click(fri + ' 实参与范围')
  expect(screen.queryByText(exact)).toBeNull()
})

it('retains the five exclusive categories and ignores time risks on held, paused and skipped tasks', () => {
  const closing = { ...overlap, current_priority: 3000, requires_worker_stop: false, worker: null }
  const window = { ...next, deadline: observed, not_before: observed }
  const rows = [
    { ...closing, state: 'WaitTime', after: window },
    {
      ...added,
      key: 'auto',
      decision: 'replace',
      execution: 13,
      state: 'WaitTime',
      after: { ...window, initial_state: 'Paused' },
    },
    { ...added, key: 'skip', after: { ...window, skip_when: true } },
    { ...added, key: 'future', after: { ...next, not_before: '2027-01-01T00:00:00Z' } },
    { ...added, key: 'old', after: null, decision: 'keep', invalid_window: true },
  ]
  const plan = historyPlan('choices', rows)
  const at = Date.parse(observed)
  const selected = new Map([[closing.key, true]])
  expect(impactAt(plan, selected, at).total).toMatchObject({
    add: 2,
    replace: 1,
    manual: 1,
    keep: 1,
    pending: 0,
    closing: 2,
    stop: 0,
    eligible: 1,
    expired: 0,
    conflict: 0,
  })
  expect(impactAt(plan, selected, at + 1).total).toMatchObject({ eligible: 0, expired: 1 })
  expect(impactAt(plan, new Map(), at + 1).total).toMatchObject({ manual: 0, pending: 1, expired: 0 })
  const { submit } = renderReview(plan)
  click('全部重叠项换版')
  click('核对影响 · 4 项')
  expect(screen.getByText(/曾派发，当前无在途派发/)).toBeTruthy()
  expect(screen.getByText(/将结束旧执行 2 项/)).toBeTruthy()
  expect(screen.queryByLabelText(/已核对.*待停/)).toBeNull()
  click(finish)
  expect(submit).toHaveBeenCalledWith([closing.key])
})

it('rechecks both edges of the same UTC window during confirmation using one simulated clock', () => {
  vi.useFakeTimers({ toFake: ['performance', 'setTimeout', 'clearTimeout'] })
  const edge = '2026-12-14T16:50:30.000Z'
  const plan = historyPlan('time', [{ ...added, after: { ...next, not_before: edge, deadline: edge } }])
  renderReview(plan)
  click('核对影响 · 1 项')
  const panel = within(screen.getByRole('region', { name: '整批影响' }))
  expect(panel.getByText(/已到启动窗口 0 项.*预计过期 0 项/)).toBeTruthy()
  act(() => {
    vi.advanceTimersByTime(30000)
  })
  expect(panel.getByText(/已到启动窗口 1 项.*预计过期 0 项/)).toBeTruthy()
  act(() => {
    vi.advanceTimersByTime(1)
  })
  expect(panel.getByText(/已到启动窗口 0 项.*预计过期 1 项/)).toBeTruthy()
})

it('allows a receipt without scheduling and isolates removed keys and unselected names', () => {
  const removed = { ...added, key: 'legacy', task: 'obsolete', decision: 'keep', after: null, before: original }
  const { submit } = renderReview(historyPlan('keep', [overlap, removed]))
  click('保留')
  expect(screen.getByText('旧键保留')).toBeTruthy()
  expect(screen.getByText(/模板已移除/)).toBeTruthy()
  click('核对影响 · 0 项')
  expect(screen.getByText('保留原任务，仅记回执')).toBeTruthy()
  click(finish)
  expect(submit).toHaveBeenCalledWith([])
})
