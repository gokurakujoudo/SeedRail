import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { SessionGate } from '../src/session_gate'
import { readRoute, showTime } from '../src/desk_client'
import { resolveDates } from '../src/overview/overview_data'
import { makeNetwork, observed, taskKey, profile, logTime, workerRow } from './monitor_fixture'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
function makeShift(extra: Record<string, unknown> = {}, path = '', rights = profile.rights) {
  const net = makeNetwork()
  const item = {
    key: taskKey,
    state: 'Ready',
    state_changed_at: '2026-02-09T09:04:00Z',
    incident: 'Failure',
    first: logTime,
    occurrences: 2,
    reason: 'retry',
    version: 0,
  }
  const snapshot = {
    ...observed,
    config_at: logTime,
    monitor_at: logTime,
    reasons: { retry: 1 },
    states: { Ready: 1, Failure: 0 },
    folders: { market: '英国' },
    pending: 1,
    outside: 1,
    total: 55,
    items: [item],
    workers: [workerRow, { name: 'London', connected: false, blocked_reason: 'Storage blocked', tags: ['fx'] }],
    seeders: { broken: 1, none: 1 },
    scheduler: {
      cycle: '2026-02-08T09:00:00Z',
      frames: 2,
      last: [4, logTime],
      samples: 1,
      since: logTime,
      decision_ms: 1.24,
      commit_ms: 2,
      dispatches: 1,
      stopping: 0,
      due: 0,
      future: 4,
      hooks: { alert: 3 },
    },
    flow: {
      started: 3,
      finished: 1,
      interrupted: 1,
      replaced: 0,
      delay_seconds: 600,
      unknown: 2,
      minutes: Array.from({ length: 60 }, (_, i) => ({
        at: new Date(Date.parse(logTime) + i * 60000).toISOString(),
        started: 2,
        finished: 1,
      })),
    },
    ...extra,
  }
  net.data.overview = snapshot
  net.data.session = { ...profile, rights }
  history.replaceState({}, '', '/#page=overview' + path)
  render(<SessionGate />)
  return net
}
const clickButton = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }))

it('follows the local business date across midnight unless an operator fixed the range', () => {
  const chosen = { start: '2026-12-07', end: '2026-12-21' }
  expect(resolveDates({}, '2026-12-14')).toEqual(chosen)
  expect(resolveDates({}, '2026-12-15')).toEqual({ start: '2026-12-08', end: '2026-12-22' })
  expect(resolveDates(chosen, '2026-12-15')).toEqual(chosen)
})

it('filters acknowledgements, pages and historical alerts after each completed request', async () => {
  makeShift()
  expect(await screen.findByText('Failure × 2')).toBeTruthy()
  expect(screen.getByText(showTime('2026-02-09T09:04:00Z'))).toBeTruthy()
  expect(screen.getByText(/最长回报延迟 600/)).toBeTruthy()
  expect(screen.getByText(/观测过期/)).toBeTruthy()
  fireEvent.change(screen.getByLabelText('筛选目录'), { target: { value: 'market' } })
  await waitFor(() => expect(readRoute().folder).toBe('market'))
  await clickButton('下一页')
  await waitFor(() => expect(readRoute().offset).toBe('50'))
  await clickButton('上一页')
  await waitFor(() => expect(readRoute().offset).toBe('0'))
  await waitFor(() => expect((screen.getByRole('button', { name: '上一页' }) as HTMLButtonElement).disabled).toBe(true))
  for (const [name, mode] of [
    [/等待重试 1/, 'reason'],
    [/Ready 1/, 'state'],
    [/全部实例/, 'all'],
    [/段外待处理/, 'outside'],
    [/^待处理 1$/, 'pending'],
  ] as const) {
    await clickButton(name)
    await screen.findByRole('button', { name, pressed: true })
    expect(readRoute().mode).toBe(mode)
  }
}, 20000)

it('keeps the selected desk and scope when opening a retry and returning', async () => {
  makeShift({}, '&folder=market&mode=pending')
  await clickButton('valuation.A')
  expect(readRoute().overviewBack).toContain('folder=market')
  await clickButton('返回总览')
  await screen.findByRole('heading', { name: '系统总览' })
  expect((await screen.findByRole('row', { name: /valuation\.A/ })).className).toBe('isSelected')
  expect(readRoute().folder).toBe('market')
}, 15000)

it('drills into the active node and restores daily filters on Grid navigation', async () => {
  makeShift({}, '&start=2026-02-01&end=2026-02-15')
  await clickButton('应用日期段')
  await clickButton('依赖 Grid valuation.A')
  expect(readRoute()).toMatchObject({
    page: 'tasks',
    grid: 'anchor',
    target: 'valuation.A',
    start: '2026-02-01',
    end: '2026-02-15',
  })
})

it('returns to the original selection when the task changed versions', async () => {
  makeShift({ items: [{ key: taskKey, state: 'Ready', version: 9 }] }, '&mode=outside')
  await clickButton('valuation.A')
  expect(await screen.findByText(/所选任务已换版/)).toBeTruthy()
  expect(readRoute().mode).toBe('outside')
})

it('keeps the status-only view free of historical counts and opens a scoped host', async () => {
  makeShift(
    {
      items: [{ key: taskKey, state: 'Ready' }],
      workers: [{ name: 'market', connected: true }],
      flow: null,
      seeders: null,
      scheduler: null,
      reasons: {},
      config_at: null,
    },
    '&mode=reason&value=retry&offset=50',
    ['task_view'],
  )
  expect(await screen.findByText(/配置 不可用/)).toBeTruthy()
  expect(screen.getByRole('button', { name: /全部实例/, pressed: true })).toBeTruthy()
  expect((screen.getByRole('button', { name: '上一页' }) as HTMLButtonElement).disabled).toBe(true)
  expect(screen.queryByText('状态更新')).toBeNull()
  expect(screen.queryByText('待处理原因')).toBeNull()
  await clickButton('运行健康')
  await clickButton(/market/)
  await waitFor(() => expect(readRoute().host).toBe('market'))
})

it('retains a stale display during connection failure and removes it on revocation', async () => {
  const net = makeShift()
  await clickButton('实例与告警')
  net.data.overview = new Error('offline')
  await clickButton('刷新总览')
  expect(await screen.findByText(/上次观测已过期/)).toBeTruthy()
  expect(screen.getByText('valuation.A').closest('fieldset')?.disabled).toBe(true)
  net.data.overview = Response.json({ code: 'grants_changed' }, { status: 403 })
  await clickButton('重新核对并刷新')
  await screen.findByRole('button', { name: '重新核对权限' })
  await waitFor(() => expect(screen.queryByText('valuation.A')).toBeNull())
})

it('separates a weekend without frames from a broken Seeder', async () => {
  makeShift({
    items: [],
    total: 0,
    flow: { started: 0, finished: 0, minutes: [], delay_seconds: null },
    scheduler: { samples: 0, hooks: {} },
  })
  expect(await screen.findByText(/所选范围没有/)).toBeTruthy()
  await clickButton('跟随今天')
  await clickButton('编排详情')
  expect(readRoute().page).toBe('seeders')
})
it('shows one recovery receipt, its selected DAG and the exact automatic retry in a separate tab', async () => {
  const id = 'cash-repair'
  const task = {
    key: taskKey,
    version: 3,
    execution_id: 21,
    execution_number: 2,
    state: 'Ready',
    priority: 7700,
    parents: [],
    used: [],
  }
  const repair = {
    id,
    actor: 'deskA',
    at: logTime,
    status: 'applied',
    counts: { Ready: 1 },
    first: taskKey,
    tasks: [task],
  }
  const page = { total: 11, items: [repair] }
  const net = makeShift({ recoveries: page })
  const open = vi.fn()
  vi.stubGlobal('open', () => ({ opener: null, location: { replace: open } }))
  await clickButton(/级联重跑 11/)
  await clickButton(/deskA/)
  await screen.findByLabelText('批次任务 DAG')
  expect(readRoute().recovery).toBe(id)
  expect(net.handle.mock.calls.some(([p]) => p.includes('recovery=cash-repair'))).toBe(true)
  await clickButton(/查看执行 #2/)
  expect(open.mock.calls[0][0]).toContain('run=21')
  await clickButton(/deskA/)
  await waitFor(() => expect(screen.queryByLabelText('批次任务 DAG')).toBeNull())
  await clickButton('下一页批次')
  await waitFor(() => expect(readRoute().recovery_offset).toBe('10'))
  await waitFor(() => expect((screen.getByLabelText('上一页批次') as HTMLButtonElement).disabled).toBe(false))
  await clickButton('上一页批次')
  await waitFor(() => expect(readRoute().recovery_offset).toBe('0'))
  await clickButton(/全部实例/)
  await waitFor(() => expect(screen.queryByLabelText('批次任务 DAG')).toBeNull())
})
