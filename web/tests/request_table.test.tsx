import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { logTime, makeNetwork, receipt, taskKey } from './monitor_fixture'
import { SessionGate } from '../src/session_gate'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
const click = async (name: string | RegExp) =>
  fireEvent.click(await screen.findByRole('button', { name }, { timeout: 4500 }))
const fill = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
const batch = {
  ...receipt,
  kind: 'seed',
  at: logTime,
  action: 'seed',
  status: 'registered',
  version: 3,
  request_id: 'Seed-72',
  end_day: '2026-02-14',
  items: [
    { key: taskKey, choice: 'add', state: 'Paused', target: 0, reason: 'New portfolio' },
    { key: { ...taskKey, as_of_date: '2026-02-10' }, choice: 'keep', version: 1, target: 1 },
  ],
}
const recovery = {
  ...batch,
  kind: 'cascade',
  action: 'cascade',
  status: 'waiting',
  request_id: 'Repair-53',
  items: [
    {
      key: taskKey,
      before: 'Running',
      version: 2,
      state: 'Interrupted',
      execution_id: 523,
      execution_number: 3,
      deadline: logTime,
      paused: false,
      reason: 'Awaiting release',
    },
  ],
}
function setup() {
  const net = makeNetwork()
  history.replaceState({}, '', '/#page=requests')
  net.data.operations = { items: [batch, recovery, { ...receipt, kind: 'operation' }], total: 101, partial: true }
  render(<SessionGate />)
  return net
}

it('preserves expanded request identities across sorting and navigates to the assigned execution', async () => {
  const net = setup()
  await click(/valuation.A · Seed-72/)
  await click(/valuation.A · Repair-53/)
  expect(screen.getByText('New portfolio')).toBeTruthy()
  expect(screen.getByText('Awaiting release')).toBeTruthy()
  expect(screen.getByText(/部分请求/)).toBeTruthy()
  await click('版本')
  await click('版本 ↑')
  await screen.findByText('版本 ↓')
  expect(await screen.findByText('New portfolio')).toBeTruthy()
  expect(screen.getByText('Awaiting release')).toBeTruthy()
  await click(/valuation.A · Seed-72/)
  expect(screen.queryByText('New portfolio')).toBeNull()
  await click(/执行 #3 · 查看实例/)
  await waitFor(() => expect(location.hash).toContain('run=523'))
  expect(net.handle.mock.calls.every(([p, opts]) => p === '/v1/session/bind' || opts.method === 'GET')).toBe(true)
})

it('converts submission dates to a half-open local day interval and preserves the business date', async () => {
  const net = setup()
  const last = () =>
    new URL(net.handle.mock.calls.filter(([p]) => p.startsWith('/v1/operations?')).at(-1)![0], 'http://desk')
      .searchParams
  await screen.findByText(/共 101 笔/)
  await click('下一页')
  await waitFor(() => expect(last().get('offset')).toBe('50'))
  await click('上一页')
  fill('搜索请求', ' valuation.A ')
  fill('操作类型', 'seed')
  fill('请求进度', 'registered')
  fill('业务日期', '2026-02-09')
  fill('起始日', '2026-02-20')
  fill('截至', '2026-02-22')
  await click('筛选')
  await waitFor(() =>
    expect(Object.fromEntries(last())).toMatchObject({
      action: 'seed',
      status: 'registered',
      q: 'valuation.A',
      as_of_date: '2026-02-09',
      start: new Date(2026, 1, 20).toISOString(),
      end: new Date(2026, 1, 23).toISOString(),
    }),
  )
  await click('重置')
  await waitFor(() => expect(last().has('as_of_date')).toBe(false))
  expect((screen.getByLabelText('业务日期') as HTMLInputElement).value).toBe('')
})

it('distinguishes the interrupted command from the later external confirmation on its receipt', async () => {
  const net = setup()
  net.data['operations/retry'] = {
    ...receipt,
    action: 'interrupt',
    execution: { ...receipt.execution, outcome: 'Interrupted', state: 'ManuallySucceeded' },
  }
  await click(/valuation.A · retry/)
  expect((await screen.findByText(/执行 #1/)).textContent).toContain('原始结果 Interrupted · 当前 ManuallySucceeded')
})

it('keeps the original receipt separate from the latest state and links to its own execution', async () => {
  const net = setup()
  net.data['operations/retry'] = {
    ...receipt,
    processed_at: logTime,
    expected_version: 2,
    version: 3,
    previous_state: 'Paused',
    state: 'Ready',
  }
  await click(/valuation.A · retry/)
  expect(await screen.findByText(/v2 → v3.*Paused → Ready/)).toBeTruthy()
  expect(screen.getByText(/执行 #1.*Failure/)).toBeTruthy()
  await click('查看实例')
  await waitFor(() => expect(location.hash).toContain('run=1'))
})
