import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { makeNetwork, observed, taskKey, workerRow, profile, initialRun } from './monitor_fixture'
import { SessionGate } from '../src/session_gate'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const click = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }))
function openWorker(limited = false) {
  const net = makeNetwork()
  const row = { ...initialRun, key: taskKey, can_stop: true, can_open: true, dispatch_seq: 2, state: 'Running' }
  if (limited) net.data.session = { ...profile, rights: [], folders: { uk: ['task_execute'] } }
  net.data.workers = {
    ...observed,
    limited,
    items: [workerRow],
    current: [row],
    history: [
      { ...row, execution_id: 6, version: 2, execution_number: 2, state: 'Success', can_stop: false },
      { ...row, execution_id: 7, state: 'reassigned', can_stop: false, can_open: false },
    ],
    total: 72,
  }
  history.replaceState({}, '', '/#page=workers')
  render(<SessionGate />)
  vi.stubGlobal('confirm', vi.fn().mockReturnValue(true))
  return net
}
it('filters a scoped node, pins the exact guard and explains reassignment before a stop', async () => {
  const net = openWorker(true)
  await click('查看 market')
  expect(screen.queryByText('总容量')).toBeNull()
  await screen.findByText('未受理，已改派')
  net.data.control = { status: 'rejected', reason: 'Execution 1 was reassigned.' }
  await click('停止执行')
  await screen.findByText(/未执行.*已改派/)
  const sent = net.handle.mock.calls.find(([path]) => path.endsWith('/operations'))!
  expect(JSON.parse(String(sent[1].body))).toMatchObject({
    expected_source: 'run-a',
    expected_version: 0,
    guarded_binding: { worker: 'market', execution_id: 1, dispatch_seq: 2 },
  })
  net.data.control = { status: 'stopping' }
  await click('停止执行')
  await screen.findByText(/等待 Worker 确认/)
  await click('下一页')
  await waitFor(() => expect(net.handle.mock.calls.some(([path]) => path.includes('offset=50'))).toBe(true))
  await click('上一页')
  await click('返回节点')
  await screen.findByText('执行节点')
})
it('opens the historical valuation execution even when a newer attempt exists', async () => {
  openWorker()
  await click('查看 market')
  await click('查看 valuation.A #2')
  expect(location.hash).toContain('run=6')
})
it('does not move keyboard focus from a completed dispatch to its automatic retry', async () => {
  const net = openWorker()
  await click('查看 market')
  const stop = await screen.findByRole('button', { name: '停止执行' })
  stop.focus()
  const activity = net.data.workers as { current: Record<string, unknown>[] }
  net.data.workers = {
    ...activity,
    current: [{ ...activity.current[0], execution_id: 9, execution_number: 3, dispatch_seq: 1 }],
  }
  await click('刷新视图')
  await screen.findByRole('button', { name: '查看 valuation.A #3' })
  expect(stop.isConnected).toBe(false)
  expect(document.activeElement).not.toBe(screen.getByText('停止执行'))
  expect(net.handle.mock.calls.some(([path]) => path.endsWith('/operations'))).toBe(false)
})

it.each(['Success', 'Cancelled'])(
  'tracks the actual %s stop outcome outside the current history page',
  async (state) => {
    const net = openWorker()
    await click('查看 market')
    await click('下一页')
    const stop = { status: 'stopping', request_id: 'stop-valuation', source: observed.source, execution_id: 1 }
    vi.stubGlobal('crypto', { randomUUID: () => stop.request_id })
    net.data.control = stop
    net.data['operations/stop-valuation'] = { ...stop, execution: { ...initialRun, finished_at: null } }
    await click('停止执行')
    await screen.findByText(/等待 Worker 确认/)
    expect(screen.getByRole<HTMLButtonElement>('button', { name: '停止执行' }).disabled).toBe(true)
    const activity = net.data.workers as { current: Record<string, unknown>[] }
    net.data.workers = { ...activity, current: [] }
    net.data['operations/stop-valuation'] = { ...stop, execution: { ...initialRun, state, outcome: state } }
    await click('刷新视图')
    await screen.findByText('原执行已结束 · ' + state)
    expect(screen.queryByText(/等待 Worker 确认/)).toBeNull()
    expect(net.handle.mock.calls.filter(([path]) => path.endsWith('/operations'))).toHaveLength(1)
  },
)

it('retains a natural success in the stop notice if the operator has since abolished the price', async () => {
  const net = openWorker()
  const stop = { status: 'stopping', request_id: 'quote-stop', source: observed.source, execution_id: 1 }
  vi.stubGlobal('crypto', { randomUUID: () => stop.request_id })
  net.data.control = stop
  net.data['operations/quote-stop'] = {
    ...stop,
    execution: { ...initialRun, exit_code: 0, outcome: 'Success', state: 'Abolished' },
  }
  await click('查看 market')
  await click('停止执行')
  expect((await screen.findByText(/原执行已结束/)).textContent).toContain('原始结果 Success · 当前 Abolished')
})

it('never treats an outdated or uncertain stop as a cancellation', async () => {
  const net = openWorker()
  await click('查看 market')
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  await click('停止执行')
  expect(net.handle.mock.calls.filter(([path]) => path.endsWith('/operations'))).toHaveLength(0)
  for (const [reason, message] of [
    ['Execution 1 ended.', '原执行已结束'],
    ['Requested version 1', '已经换版'],
    ['Execution 1 is already stopping.', '已在等待停止'],
    ['Worker disconnected', 'Worker disconnected'],
  ]) {
    net.data.control = { status: 'rejected', reason }
    await click('停止执行')
    await screen.findByText(new RegExp(message))
    await waitFor(() => expect((screen.getByText('停止执行') as HTMLButtonElement).disabled).toBe(false))
  }
  net.data.control = { status: 'accepted' }
  await click('停止执行')
  await screen.findByText(/已受理停止请求/)
  net.data.control = { status: 'confirmation_required' }
  await click('停止执行')
  await screen.findByText(/结果待核实/)
  net.data.control = new Error()
  await click('停止执行')
  await screen.findByText(/原请求的结果尚未核实/)
  const writes = () =>
    net.handle.mock.calls.filter(([path, options]) => path.endsWith('/operations') && options.method === 'POST')
  const original = writes()
  await click(/核对原请求/)
  await screen.findByText(/尚未核实原运行库的回执/)
  const sent = JSON.parse(String(original.at(-1)![1].body))
  expect(new URLSearchParams(location.hash.slice(1)).get('request')).toBe(sent.request_id)
  expect(writes()).toHaveLength(original.length)
})
it('keeps a pending stop attached to the exact dispatch until the request is resolved', async () => {
  const net = openWorker()
  await click('查看 market')
  net.data.control = { status: 'pending_lookup' }
  await click('停止执行')
  await screen.findByText(/原请求的结果尚未核实/)
  expect(vi.mocked(window.confirm).mock.calls[0][0]).toContain('ID 1 · 派发序号 2')
  expect(screen.getByRole<HTMLButtonElement>('button', { name: '停止执行' }).disabled).toBe(true)
  const operations = net.handle.mock.calls.filter(([path, opts]) => path === '/v1/operations' && opts.method === 'POST')
  expect(operations).toHaveLength(1)
  const submitted = JSON.parse(String(operations[0][1].body))
  net.data.operations = {
    items: [
      {
        ...observed,
        request_id: submitted.request_id,
        kind: 'operation',
        at: observed.observed_at,
        key: taskKey,
        action: 'cancel',
        status: 'pending_lookup',
      },
    ],
    total: 1,
  }
  net.data['operations/' + submitted.request_id] = { request_id: submitted.request_id, status: 'pending_lookup' }
  await click(/核对原请求/)
  await screen.findByText('原回执', { exact: false })
  expect(screen.getByText(/原请求的结果尚未核实/)).toBeTruthy()
  expect(location.hash).toContain('request=' + submitted.request_id)
})

it('limits a read-only snapshot to eligible Worker rows', async () => {
  const net = openWorker(true)
  net.data.workers = {
    ...observed,
    limited: true,
    items: [{ name: 'market', connected: true }],
    current: [],
    history: [{ key: taskKey, version: 0, state: 'Success' }],
    total: 1,
  }
  await click('查看 market')
  await screen.findByText('当前没有可见执行')
  expect(screen.queryByText('详情')).toBeNull()
  expect(screen.queryByText('停止执行')).toBeNull()
  net.data.workers = { ...observed, limited: true, items: [], current: [], history: [], total: 0 }
  await click('返回节点')
  await screen.findByText('暂无可见节点')
})
