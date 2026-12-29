import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { makeNetwork, profile, observed, taskRow, workerRow, fridayKey, initialRun } from './monitor_fixture'
import { SessionGate } from '../src/session_gate'
import { changeView } from '../src/desk_client'

it('explains why an external price correction satisfies only the allowed success conditions', async () => {
  const data = startDesk('tasks')
  data['instances/detail'] = {
    ...taskRow,
    state: 'WaitDependency',
    dependencies: {
      rule: 'ALL',
      children: ['SuccessGroup', 'Success', 'ManuallySucceeded'].map((required) => ({ target: fridayKey, required })),
    },
    decision: { verdict: 'IMPOSSIBLE', evidence: [{ key: fridayKey, state: 'ManuallySucceeded' }] },
  }
  await screen.findByRole('button', { name: /要求 成功组.*ManuallySucceeded.*已满足/ })
  expect(screen.getByRole('button', { name: /仅 Success.*自然成功.*ManuallySucceeded.*未满足/ })).toBeTruthy()
  expect(screen.getByRole('button', { name: /仅 ManuallySucceeded.*人工成功.*ManuallySucceeded.*已满足/ })).toBeTruthy()
})

it('tracks an idle stdout stream and a missing Friday result separately', async () => {
  const data = startDesk('tasks')
  const waiting = {
    ...taskRow,
    state: 'WaitDependency',
    reason: 'quotes',
    not_before: null,
    retry_at: '2026-02-09T10:00:00Z',
    decision: { verdict: 'WAITING', evidence: [{ key: fridayKey, state: null }] },
  }
  data['instances/detail'] = waiting
  data['executions/2/logs'] = { ...observed, stream: 'stdout', execution_id: 2, data: '', ended: false, next_offset: 0 }
  await screen.findByText(/等待上游登记/)
  expect(screen.queryByText(/Abolished · v0/)).toBeNull()
  await screen.findByText('暂无新字节')
  fireEvent.click(document.querySelector('.taskRow')!)
  await screen.findByText('返回列表')
  data['instances/detail'] = { ...waiting, retry_at: null, deadline: '2026-02-10T00:00:00Z', decision: null }
  await refreshView()
  await screen.findByText(/截止.*2026/)
  expect(screen.queryByText(/等待上游登记/)).toBeNull()
})
it('rejects malformed request errors and clears a private preview when permission expires', async () => {
  const data = startDesk('new&preview=tmp77')
  await screen.findByText(/check.exe/)
  data['temporary-tasks/previews/tmp77'] = Response.json({}, { status: 403 })
  fireEvent(document, new Event('visibilitychange'))
  await screen.findByText('服务请求失败')
  expect(screen.queryByText(/check.exe/)).toBeNull()
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
it(
  'allows an operator to confirm a corrected valuation on the same page after an interrupt settles',
  { timeout: 15000 },
  async () => {
    HTMLDialogElement.prototype.showModal = function () {
      this.open = true
    }
    HTMLDialogElement.prototype.close = function () {
      this.open = false
    }
    const data = startDesk('tasks')
    data['instances/detail'] = { ...taskRow, state: 'Running', actions: ['interrupt'] }
    data.executions = {
      ...observed,
      items: [
        { ...initialRun, execution_id: 2, execution_number: 2, state: 'Running', finished_at: null, exit_code: null },
      ],
    }
    data.control = { status: 'stopping', execution_id: 2 }
    const trigger = await screen.findByRole('button', { name: '中断运行' }, { timeout: 5500 })
    await waitFor(() => expect((trigger as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(trigger)
    fireEvent.click(await screen.findByRole('button', { name: '确认中断运行' }))
    await screen.findByText('等待停止确认')
    const interrupted = {
      ...initialRun,
      execution_id: 2,
      execution_number: 2,
      reason: 'interrupt',
      state: 'Interrupted',
    }
    data['instances/detail'] = { ...taskRow, state: 'Interrupted', active_id: null, actions: ['mark_as_success'] }
    data.executions = { ...observed, items: [interrupted] }
    await refreshView()
    const confirm = await screen.findByRole('button', { name: '人工确认成功' })
    await waitFor(() => expect((confirm as HTMLButtonElement).disabled).toBe(false))
    expect(screen.queryByText('核对回执')).toBeNull()
    data.executions = { ...observed, items: [{ ...interrupted, state: 'ManuallySucceeded', outcome: 'Interrupted' }] }
    data['instances/detail'] = { ...taskRow, state: 'ManuallySucceeded', active_id: null, actions: ['abolish'] }
    await refreshView()
    await screen.findByRole('button', { name: '废弃成功结果' })
    expect(screen.queryByText(/尚未结算依赖/)).toBeNull()
  },
)
function startDesk(page: string) {
  const network = makeNetwork()
  history.replaceState({}, '', '/#page=' + page)
  vi.stubGlobal('BroadcastChannel', undefined)
  render(<SessionGate />)
  return network.data
}
async function refreshView() {
  fireEvent.click(await screen.findByLabelText('刷新视图'))
}
it('does not clear a storage fault while refreshing a Worker that subsequently disconnects', async () => {
  const data = startDesk('workers')
  data.workers = { ...observed, items: [{ ...workerRow, reason: 'storage_blocked', blocked_reason: 'disk full' }] }
  await screen.findByText('disk full')
  data.workers = new Error()
  await refreshView()
  await screen.findByText(/连接中断/)
  expect(screen.getByText('disk full')).toBeTruthy()
  data.workers = {
    ...observed,
    items: [{ ...workerRow, reason: 'offline', tags: [], connected: false, capacity: null }],
  }
  fireEvent.click(await screen.findByRole('button', { name: '重新核对并刷新' }))
  await screen.findByText(/已断开.*无标签/)
  data.workers = { ...observed, items: [] }
  await refreshView()
  await screen.findByText('尚未配置 Worker')
})
it('keeps an audit-only receipt readable without offering to resend a trade', async () => {
  const data = startDesk('requests&request=lost')
  data['operations/lost'] = { status: 'confirmation_required', request_id: 'lost', can_reconfirm: false }
  await screen.findByText('未受理，等待人工确认')
  expect(screen.queryByText('确认重新发送原请求')).toBeNull()
})

it('distinguishes old pending receipts from an unavailable request list and empty audit', async () => {
  const data = startDesk('requests&request=lost')
  data.operations = { items: [] }
  data['operations/lost'] = { status: 'pending_lookup', request_id: 'lost' }
  await screen.findByText('待核对')
  await screen.findByText('尚未提交请求')
  expect(screen.queryByText('确认重新发送原请求')).toBeNull()
  data.operations = new Error()
  await refreshView()
  await screen.findByText(/连接中断/)
  data.operations = { items: [] }
  fireEvent.click(await screen.findByRole('button', { name: '重新核对并刷新' }))
  await screen.findByText('尚未提交请求')
  data.audit = { items: [] }
  changeView({ page: 'audit' })
  await screen.findByText('未找到匹配记录')
  data.audit = { items: [{ operation: 'login', result: 'denied', seq: 1 }] }
  await refreshView()
  await screen.findByText(/未认证.*login/)
  data.audit = new Error()
  await refreshView()
  await screen.findByText(/连接中断/)
})
it('keeps the original task until the new version invalidates an open dialog', async () => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  const data = startDesk('tasks')
  const paused = {
    ...taskRow,
    group: null,
    owner: 'Alice',
    active_id: null,
    latest_id: 1,
    state: 'Failure',
    priority: 3000,
    not_before: null,
    actions: ['force_rerun'],
    dependencies: { target: fridayKey, required: 'Success' },
    decision: { verdict: 'IMPOSSIBLE', evidence: [{ key: fridayKey, state: null }] },
  }
  data.instances = { ...observed, items: [paused], total: 1 }
  data['instances/detail'] = paused
  data.executions = {
    ...observed,
    items: [{ ...initialRun, worker: null, exit_code: null, inputs: [], assignments: [] }],
  }
  await screen.findByText(/未登记/)
  fireEvent.click(await screen.findByRole('button', { name: '强制一次' }))
  fireEvent.click(await screen.findByLabelText('已核对重复写入风险'))
  data['instances/detail'] = { ...paused, version: 1, dependencies: null, decision: null }
  await refreshView()
  await screen.findByText(/版本已变更/)
  expect((screen.getByText('确认强制一次') as HTMLButtonElement).disabled).toBe(true)
  fireEvent(screen.getByRole('dialog'), new Event('cancel'))
  data.instances = new Error()
  await refreshView()
  await screen.findByText(/快照已过时/)
  data.instances = { ...observed, items: [], total: 0 }
  fireEvent.click(await screen.findByRole('button', { name: '重新核对并刷新' }))
  await screen.findByText('没有匹配的任务实例')
})
it('recovers a submitted preview on reconnect without a broadcast channel or any automatic write', async () => {
  const data = startDesk('new&preview=tmp77')
  await screen.findByText(/check.exe/)
  data['temporary-tasks/previews/tmp77'] = { status: 'pending_lookup', request_id: 'retry' }
  fireEvent(window, new Event('online'))
  await screen.findByText('待核对')
  expect(screen.queryByText(/check.exe/)).toBeNull()
  expect(screen.queryByText('确认提交')).toBeNull()
})
it('locks idle pages and rejects an unprivileged direct link', async () => {
  const net = makeNetwork()
  net.data.session = { ...profile, rights: [], expires_at: Date.now() / 1000 + 0.5 }
  history.replaceState({}, '', '/#page=tasks')
  render(<SessionGate />)
  await screen.findByText('最近提交与待处理请求')
  await waitFor(() => expect(screen.getByText('登录 SeedRail')).toBeTruthy())
  expect(net.handle.mock.calls.some(([path]) => path.startsWith('/v1/instances'))).toBe(false)
})
