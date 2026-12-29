import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { SessionGate } from '../src/session_gate'
import { initialRun, logTime, makeNetwork, observed, taskKey, taskRow } from './monitor_fixture'

const failed = {
  ...initialRun,
  key: taskKey,
  version: 3,
  execution_id: 41,
  stop_pending: false,
  corrections: [],
}
const retry = {
  ...failed,
  execution_id: 42,
  execution_number: 2,
  worker: null,
  started_at: null,
  finished_at: null,
  state: 'WaitTime',
  exit_code: null,
  assignments: [],
  inputs: [],
}
const waiting = {
  ...taskRow,
  version: 3,
  active_id: 42,
  latest_id: 42,
  correction_count: 0,
  state: 'WaitTime',
  reason: 'retry_at',
  actions: ['cancel', 'mark_as_ready'],
  can_recover: true,
  priority: 3000,
  normal_retries: 2,
  remaining_retries: 1,
  retry_at: '2026-02-09T09:05:00Z',
  deadline: '2026-02-09T09:30:00Z',
  registered_deadline: '2026-02-09T09:30:00Z',
}
const overdue = { ...failed, execution_id: 43, execution_number: 3, state: 'Overdue', worker: null, assignments: [] }
const terminal = {
  ...waiting,
  active_id: null,
  latest_id: 43,
  state: 'Overdue',
  outcome: 'Overdue',
  actions: ['force_rerun'],
  remaining_retries: null,
  restricted: true,
  dependencies: null,
}
let net: ReturnType<typeof makeNetwork>
const button = (name: string | RegExp) => screen.findByRole<HTMLButtonElement>('button', { name })
const click = async (name: string | RegExp) => fireEvent.click(await button(name))
const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const sent = () =>
  net.handle.mock.calls
    .filter(([path, options]) => path === '/v1/operations' && options.method === 'POST')
    .map(([, options]) => JSON.parse(String(options.body)))

function update(detail: object, items: object[]) {
  net.data['instances/detail'] = detail
  net.data.executions = { ...observed, items }
}
function open(id = 42) {
  history.replaceState(
    {},
    '',
    '/#page=tasks&group=prices.A&offset=25&id=valuation.A&date=2026-02-09&source=run-a&run=' + id,
  )
  render(<SessionGate />)
}
beforeEach(() => {
  net = makeNetwork()
  vi.stubGlobal('BroadcastChannel', undefined)
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  update(waiting, [failed, retry])
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('pins the failed attempt across a retry, switches only after a read and restores the list', async () => {
  update({ ...terminal, state: 'Failure', latest_id: 41 }, [failed])
  open(41)
  await click('stderr')
  await screen.findByText('ABC')
  const stream = screen.getByRole('button', { name: 'stderr' })
  stream.focus()
  update(waiting, [failed, retry])
  await click('刷新视图')
  await button('转到当前')
  expect(document.activeElement).toBe(stream)
  expect(stream.getAttribute('aria-pressed')).toBe('true')
  expect(document.querySelector('.executionTarget')?.textContent).toMatch(/ID 41.*ID 42/)
  for (const name of ['取消执行', '直接放行', '级联重跑', '核对本项等待']) {
    expect(screen.queryByRole('button', { name })).toBeNull()
  }
  const count = net.handle.mock.calls.length
  await click('转到当前')
  await button('取消执行')
  const reads = net.handle.mock.calls.slice(count).map(([p]) => p.split('?')[0])
  expect(reads).toEqual(expect.arrayContaining(['/v1/instances/detail', '/v1/executions']))
  expect(document.activeElement?.textContent).toContain('ID 42')
  expect(location.hash).toContain('run=42')
  await click('回看 ID 41')
  await button('转到当前')
  expect(location.hash).toContain('run=41')
  expect(screen.getByRole('button', { name: 'stdout' }).getAttribute('aria-pressed')).toBe('true')
  await click('返回列表')
  expect(location.hash).toContain('group=prices.A')
  expect(location.hash).toContain('offset=25')
  expect(sent()).toHaveLength(0)
})

it('keeps 41 selected when 43 has replaced 42 during the read', async () => {
  open(41)
  await button('转到当前')
  update(terminal, [failed, overdue])
  await click('转到当前')
  await screen.findByText(/已出现 ID 43/)
  expect(location.hash).toContain('run=41')
  expect(screen.queryByText('强制一次')).toBeNull()
  expect(sent()).toEqual([])
})

it.each(['state', 'version', 'finished', 'corrections', 'order', 'date', 'id', 'priority'])(
  'refuses controls on conflicting %s evidence',
  async (kind) => {
    const items: object[] = [
      failed,
      {
        ...retry,
        ...{
          state: { state: 'Ready' },
          version: { version: 2 },
          finished: { finished_at: logTime },
          corrections: { corrections: [{}] },
          date: { key: { ...taskKey, as_of_date: '2026-02-06' } },
          priority: { dispatch_priority: 9000 },
          order: {},
          id: {},
        }[kind],
      },
    ]
    if (kind === 'order') items.push(overdue)
    update(kind === 'id' ? { ...waiting, active_id: 41 } : waiting, items)
    open()
    await screen.findByText(/数据更新中/)
    expect(screen.queryByRole('button', { name: '直接放行' })).toBeNull()
    expect(screen.queryByRole('button', { name: '级联重跑' })).toBeNull()
    expect(sent()).toEqual([])
  },
)

it('requires the exact observed state, attempt and correction in a release request', async () => {
  open()
  await click('直接放行')
  const form = screen.getByRole('dialog')
  expect(form.textContent).toMatch(/v3 #2.*ID 42/)
  expect(form.textContent).toContain('quotes')
  expect(form.textContent).toContain('最多再自动重试 1 次')
  change('临时优先级', '9000')
  expect(form.textContent).toContain('旧执行记为 Abolished')
  expect(form.textContent).toContain('最多自动重试 2 次')
  change('临时优先级', '3000')
  await click('确认直接放行')
  await waitFor(() => expect(sent()).toHaveLength(1))
  expect(sent()[0]).toMatchObject({
    key: taskKey,
    expected_execution_id: 42,
    expected_correction: 0,
    expected_state: 'WaitTime',
    expected_version: 3,
    expected_source: 'run-a',
    action: 'mark_as_ready',
    priority: 3000,
  })
})

it('does not downgrade an older reply without a correction count', async () => {
  update({ ...waiting, correction_count: undefined, normal_retries: undefined, remaining_retries: undefined }, [
    failed,
    retry,
  ])
  open()
  expect((await button('直接放行')).disabled).toBe(true)
  expect(screen.getByText(/缺少.*修正/)).toBeTruthy()
  expect((await button('取消执行')).disabled).toBe(false)
})

it('compares the effective override, rejects hidden changes at submit and keeps the observed target invalid', async () => {
  update({ ...waiting, priority: 8000 }, [failed, retry])
  open()
  await click('直接放行')
  change('临时优先级', '3000')
  expect(screen.getByRole('dialog').textContent).toContain('新建 v4')
  update(waiting, [failed, retry])
  await click('刷新视图')
  const old = await button('确认直接放行')
  await waitFor(() => expect(old.disabled).toBe(true))
  fireEvent.submit(old.form!)
  update({ ...waiting, priority: 8000 }, [failed, retry])
  await click('刷新视图')
  await screen.findByText('派发优先级 8000')
  expect(old.disabled).toBe(true)
  await click('返回')
  expect(document.activeElement).toBe(await button('直接放行'))
  expect(sent()).toEqual([])
})

it('never posts a stale cancellation once another attempt has appeared', async () => {
  open()
  await click('取消执行')
  const old = await button('确认取消执行')
  update(terminal, [failed, overdue])
  await click('刷新视图')
  await waitFor(() => expect(old.disabled).toBe(true))
  fireEvent.submit(old.form!)
  expect(sent()).toHaveLength(0)
})

it('requires a fresh risk check after every edit, locks double submits and links the actual receipt', async () => {
  update(terminal, [failed, overdue])
  open(43)
  await click('强制一次')
  const form = within(screen.getByRole('dialog'))
  await form.findByText(/存在受限依赖，本次也将跳过检查/)
  const submit = await button('确认强制一次')
  const risk = form.getByLabelText('已核对重复写入风险') as HTMLInputElement
  expect(submit.disabled).toBe(true)
  fireEvent.submit(submit.form!)
  expect(sent()).toEqual([])
  fireEvent.click(risk)
  change('临时优先级', '9000')
  expect(risk.checked).toBe(false)
  fireEvent.click(risk)
  change('操作原因', '已核对伦敦行情')
  expect(risk.checked).toBe(false)
  fireEvent.click(risk)
  expect(submit.disabled).toBe(false)
  const posted = submit.form!
  net.data.control = () => ({
    status: 'accepted',
    source: 'run-a',
    key: taskKey,
    request_id: sent()[0].request_id,
    version: 4,
    execution_id: 86,
    execution_number: 1,
    priority: 9000,
    remaining_retries: 0,
  })
  const active = { ...retry, version: 4, execution_id: 86, execution_number: 1, state: 'Ready' }
  update({ ...waiting, version: 4, active_id: 86, latest_id: 86, state: 'Ready' }, [failed, overdue, active])
  fireEvent.submit(posted)
  fireEvent.submit(posted)
  await button('查看本次执行')
  expect(sent()).toHaveLength(1)
  expect(sent()[0]).toMatchObject({
    expected_execution_id: 43,
    expected_state: 'Overdue',
    expected_correction: 0,
    action: 'force_rerun',
    priority: 9000,
  })
  expect(location.hash).toContain('run=43')
  await click('查看本次执行')
  expect(location.hash).toContain('run=86')
})

it('keeps a successful HTTP reply with pending_lookup under its original number across pages', async () => {
  open()
  net.data.control = () => ({ request_id: sent()[0].request_id, status: 'pending_lookup' })
  await click('直接放行')
  await click('确认直接放行')
  await button(/核对原请求/)
  expect((await button('取消执行')).disabled).toBe(true)
  fireEvent.click(screen.getByRole('link', { name: 'Worker' }))
  await screen.findByText('Worker 状态')
  await click(/核对原请求/)
  expect(location.hash).toContain('request=' + sent()[0].request_id)
  await screen.findByText(/尚未核实原运行库的回执/)
  expect(sent()).toHaveLength(1)
})
