import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { makeNetwork, taskKey, taskRow, observed, logTime, initialRun } from './monitor_fixture'
import { SessionGate } from '../src/session_gate'

const day = taskKey.as_of_date
const task = { ...taskRow, state: 'Running', can_recover: true, actions: ['interrupt'] }
const active = {
  ...initialRun,
  key: taskKey,
  state: 'Running',
  execution_id: 2,
  execution_number: 2,
  finished_at: null,
  stop_pending: false,
  exit_code: null,
  corrections: [],
}
const item = {
  id: 2,
  key: taskKey,
  state: 'Running',
  version: 0,
  execution_number: 2,
  action: 'interrupt',
  worker: 'market',
  reason: '',
  required: true,
  parents: [],
  actual: [],
  deadline: '2040-02-09T09:00:00Z',
}
const downstream = {
  ...item,
  id: 3,
  key: { ...taskKey, task_instance_id: 'NAV' },
  state: 'Success',
  action: 'new',
  required: false,
  parents: [2, 9],
  actual: [9],
  current_actual: [9],
  conditions: { n: 1, children: [2, 9] },
}
const plan = {
  source: observed.source,
  roots: [2],
  token: 'snapshot',
  missing: ['Restricted successor'],
  items: [
    item,
    downstream,
    {
      ...downstream,
      id: 4,
      key: { ...taskKey, task_instance_id: 'report' },
      parents: [3],
      actual: [3],
      current_actual: [3],
      conditions: 3,
      state: 'Paused',
      deadline: null,
      action: 'reuse',
    },
    {
      ...downstream,
      id: 9,
      key: { ...taskKey, task_instance_id: 'fallback' },
      parents: [],
      actual: [],
      action: 'context',
    },
  ],
}
const click = async (name: string | RegExp) =>
  fireEvent.click(await screen.findByRole('button', { name }, { timeout: 4500 }))
const fill = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
let net: ReturnType<typeof makeNetwork>
beforeEach(() => {
  net = makeNetwork()
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  net.data['instances/detail'] = task
  net.data.executions = { ...observed, items: [initialRun, active] }
  net.data['cascades/preview'] = plan
  net.data['cascades/run'] = { status: 'waiting' }
  history.replaceState({}, '', '/#page=tasks')
  render(<SessionGate />)
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
const runs = () => net.handle.mock.calls.filter(([p]) => p === '/v1/cascades/run')
it(
  'traces selected consumers explicitly and interrupts only the verified holding calculation',
  { timeout: 17000 },
  async () => {
    await click('级联重跑')
    await click('预览影响')
    await screen.findByText('Restricted successor')
    expect(screen.queryByLabelText(/^report ·/)).toBeNull()
    expect((screen.getByLabelText(/^fallback ·/) as HTMLButtonElement).disabled).toBe(true)
    await click(/^NAV ·/)
    expect(await screen.findByText(/本次采用 · fallback/)).toBeTruthy()
    await click(/^展开 NAV/)
    await click(/^report ·/)
    expect((screen.getByLabelText(/^初态 NAV/) as HTMLSelectElement).value).toBe('paused')
    fill(/^初态 NAV/, 'wait')
    fireEvent.click(screen.getByLabelText(/^延期 NAV/))
    vi.stubGlobal('confirm', vi.fn().mockReturnValue(false))
    await click(/^NAV ·/)
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('report'))
    fill('延长分钟', '0')
    expect((screen.getByRole('button', { name: '核对 3 项' }) as HTMLButtonElement).disabled).toBe(true)
    fill('延长分钟', '60')
    await click('核对 3 项')
    await click('返回调整')
    await click('核对 3 项')
    expect(runs()).toHaveLength(0)
    await click('确认级联重跑')
    await screen.findByText(/等待原执行停止/)
    expect(runs()).toHaveLength(1)
    const body = JSON.parse(String(runs()[0][1].body))
    expect(body).toMatchObject({
      key: taskKey,
      start: day,
      end: day,
      minutes: 60,
      token: 'snapshot',
      items: [
        { id: 2, extend: true, paused: false },
        { id: 3, extend: false, paused: false },
        { id: 4, extend: false, paused: true },
      ],
    })
    await click('查看请求')
    await waitFor(() => expect(location.hash).toContain('request=' + body.request_id))
    expect(runs()).toHaveLength(1)
  },
)
it(
  'honors date boundaries, isolates a stale database and never retries an uncertain submission',
  { timeout: 17000 },
  async () => {
    await click('级联重跑')
    fill('起点开始日', '2026-02-06')
    fill('追踪截止日', '2026-02-07')
    await click('预览影响')
    await screen.findByText(/完整填写起点/)
    fill('追踪截止日', '2026-02-10')
    net.data['cascades/preview'] = { ...plan, source: 'other' }
    await click('预览影响')
    await screen.findByText(/运行库已更换/)
    net.data['cascades/preview'] = plan
    await click('预览影响')
    await click('调整范围')
    await click('预览影响')
    await screen.findByText('延期')
    fill('延期方式', 'target')
    fill('目标时刻', '2040-02-10 12:00:05')
    await click('核对 1 项')
    net.data['cascades/run'] = new Error('reply lost')
    await click('确认级联重跑')
    await screen.findByText(/原请求的结果尚未核实/)
    expect(runs()).toHaveLength(1)
    expect(JSON.parse(String(runs()[0][1].body))).toMatchObject({
      start: '2026-02-06',
      end: day,
      until: '2026-02-10',
      target: new Date('2040-02-10T12:00:05').toISOString(),
    })
    expect(screen.queryByText('确认级联重跑')).toBeNull()
    await click(/核对原请求/)
    expect(location.hash).toContain('kind=cascade')
    expect(runs()).toHaveLength(1)
  },
)
it(
  'keeps explicit choices when toggling other downstream branches and confirms descendants before pruning',
  { timeout: 17000 },
  async () => {
    await click('级联重跑')
    await click('预览影响')
    await click(/^NAV ·/)
    await click(/^展开 NAV/)
    await click(/^report ·/)
    vi.stubGlobal('confirm', () => true)
    await click(/^NAV ·/)
    expect(screen.queryByLabelText(/^report ·/)).toBeNull()
    fireEvent.click(screen.getByLabelText(/^延期 valuation/))
    await click('核对 1 项')
    net.data['cascades/run'] = { status: 'applied' }
    await click('确认级联重跑')
    await screen.findByText(/已生效，请查看/)
    expect(JSON.parse(String(runs()[0][1].body)).minutes).toBeUndefined()
  },
)
it(
  'captures the exact execution, effective state and correction count before a manual correction',
  { timeout: 15000 },
  async () => {
    const failed = {
      ...active,
      state: 'Failure',
      finished_at: logTime,
      outcome: 'Error',
      corrections: [{ at: logTime, principal: 'Alice', previous: 'Error', state: 'Failure', reason: 'NAV' }],
    }
    net.data.executions = { ...observed, items: [initialRun, failed] }
    net.data['instances/detail'] = {
      ...task,
      active_id: null,
      state: 'Failure',
      actions: ['mark_as_success'],
      correction_count: 1,
      outcome: 'Error',
      release_candidates: [downstream.key],
    }
    const trigger = await screen.findByRole('button', { name: '人工确认成功' }, { timeout: 5500 })
    await waitFor(() => expect((trigger as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(trigger)
    await screen.findByText(/可能放行/)
    fill('操作原因', '  ')
    const form = screen.getByLabelText('操作原因').closest('form')!
    fireEvent.submit(form)
    const writes = () => net.handle.mock.calls.filter(([p, o]) => p === '/v1/operations' && o.method === 'POST')
    expect(writes()).toHaveLength(0)
    fill('操作原因', 'External valuation confirmed')
    fireEvent.submit(form)
    await waitFor(() => expect(writes()).toHaveLength(1))
    expect(JSON.parse(String(writes()[0][1].body))).toMatchObject({
      action: 'mark_as_success',
      expected_execution_id: 2,
      expected_state: 'Failure',
      expected_correction: 1,
      reason: 'External valuation confirmed',
    })
  },
)

it('leaves an in-flight stop visible but unselectable and shows a refresh warning after submission', async () => {
  net.data['cascades/preview'] = {
    ...plan,
    items: [item, { ...downstream, action: 'blocked', reason: 'A stop is already pending.' }],
  }
  net.data['cascades/run'] = { status: 'refresh' }
  await click('级联重跑')
  await click('预览影响')
  await screen.findByText(/正在等待停止确认/)
  expect((screen.getByLabelText(/^NAV ·/) as HTMLButtonElement).disabled).toBe(true)
  await click('核对 1 项')
  await click('确认级联重跑')
  await screen.findByText(/检查中断结果/)
  expect(runs()).toHaveLength(1)
})
it('never selects another day of the same valuation by default in a multi-day search', async () => {
  const friday = {
    ...item,
    id: 8,
    key: { ...taskKey, as_of_date: '2026-02-06' },
    state: 'Ready',
    action: 'reuse',
    bypassed: true,
  }
  net.data['cascades/preview'] = { ...plan, items: [friday, item], roots: [8, 2] }
  await click('级联重跑')
  fill('起点开始日', friday.key.as_of_date)
  await click('预览影响')
  await screen.findByText('已选 1 项')
  expect(screen.getByLabelText('valuation.A · 2026-02-06').getAttribute('aria-pressed')).toBe('false')
  await click('调整范围')
  fill('起点结束日', '2026-02-08')
  net.data['cascades/preview'] = { ...plan, items: [friday], roots: [8] }
  await click('预览影响')
  await screen.findByText('已选 0 项')
  await click('valuation.A · 2026-02-06')
  await screen.findByText('已选 1 项')
  expect(screen.getByText('已直接放行')).toBeTruthy()
  fill(/^初态 valuation/, 'paused')
  expect(screen.getByText(/恢复后重新检查原时间和依赖/)).toBeTruthy()
})
