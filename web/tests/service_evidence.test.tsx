import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { PreviewPanel } from '../src/config/preview_panel'
import type { PreviewReport } from '../src/config/config_client'
import { readRoute } from '../src/desk_client'
import { SessionGate } from '../src/session_gate'
import { logTime, makeNetwork, observed, profile, workerRow } from './monitor_fixture'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function openShift() {
  const net = makeNetwork()
  net.data.overview = {
    ...observed,
    config_at: logTime,
    monitor_at: logTime,
    states: {},
    reasons: {},
    folders: { market: '英国' },
    pending: 0,
    outside: 0,
    total: 0,
    items: [],
    workers: [{ name: 'Market', connected: false, heartbeat: logTime }],
    scheduler: null,
    flow: null,
    seeders: null,
  }
  net.data.workers = {
    ...observed,
    limited: true,
    current: [],
    history: [],
    total: 0,
    items: [{ ...workerRow, name: 'Market', connected: false }],
  }
  net.data.session = { ...profile, rights: ['task_view'] }
  history.replaceState({}, '', '/#page=overview&folder=market&start=2026-02-06&end=2026-02-09')
  render(<SessionGate />)
  return net
}

it('keeps the last heartbeat separate from completion and returns to the original dates', async () => {
  openShift()
  fireEvent.click(await screen.findByRole('button', { name: '运行健康' }))
  expect(await screen.findByText(/该节点暂不接新派发/)).toBeTruthy()
  expect(screen.queryByText(/预约 \d|可接 \d|业务命令已停止/)).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: /Market/ }))
  await screen.findByText(/当前没有可见执行/)
  expect(readRoute()).toMatchObject({ host: 'Market', source: observed.source })
  fireEvent.click(screen.getByRole('button', { name: '返回总览' }))
  await waitFor(() =>
    expect(readRoute()).toMatchObject({
      page: 'overview',
      folder: 'market',
      start: '2026-02-06',
      end: '2026-02-09',
      source: observed.source,
    }),
  )
})

it('requires independent evidence before attributing a network outage to Management', async () => {
  const net = openShift()
  await screen.findByText(/该节点暂不接新派发/)
  net.data.overview = new Error('offline')
  fireEvent.click(screen.getByRole('button', { name: '刷新总览' }))
  await screen.findByText(/连接失败，服务状态待核实/)
  expect(screen.getByText(/仅在本机确认 Management 停机后/)).toBeTruthy()
  expect(screen.queryByText(/Management 已停机|业务命令已停止/)).toBeNull()
})

it('distinguishes a failed Scheduler query from a browser connection error', async () => {
  const net = openShift()
  await screen.findByText(/该节点暂不接新派发/)
  net.data.overview = Response.json({ code: 'scheduler_unreachable' }, { status: 503 })
  fireEvent.click(screen.getByRole('button', { name: '刷新总览' }))
  await screen.findByText(/派发和容量暂时无法更新/)
  expect(screen.queryByText(/本机确认 Management/)).toBeNull()
})

const sample = {
  group: 'pricing("UK")',
  date: '2026-02-09',
  tasks: [{ task_id: 'prices', tags: ['UK'] }, { task_id: 'seeder' }],
}
const london = {
  task: 'prices',
  tags: ['UK'],
  alias: 'LondonQuotes',
  team: 'London Market Data',
  manual: 'Pricing',
  revision: 4,
  verify: 'feed',
  official: 1,
} as const

function preview(report: PreviewReport) {
  return <PreviewPanel busy={false} report={report} simulateGroup={vi.fn()} />
}

it('clears a declared source when changing versions or simulating a different tag set', () => {
  const panel = render(preview({ preview: sample, access_notes: [{ ...london, tags: ['UK'] }] }))
  expect(screen.getByText(/LondonQuotes/)).toBeTruthy()
  expect(screen.getByText(/London Market Data/)).toBeTruthy()
  expect(screen.getByText(/Pricing · 修订 4/)).toBeTruthy()
  expect(screen.getByText(/未探测连接/)).toBeTruthy()
  expect(screen.queryByText(/已连通|已取得凭据/)).toBeNull()
  panel.rerender(preview({ preview: sample }))
  expect(screen.getByText(/预期来源未知/)).toBeTruthy()
  expect(screen.queryByText(/LondonQuotes|Pricing/)).toBeNull()
  panel.rerender(preview({ preview: sample, access_notes: [{ ...london, tags: ['US'] }] }))
  expect(screen.queryByText(/LondonQuotes/)).toBeNull()
  panel.rerender(preview({ preview: sample, access_notes: [] }))
  expect(screen.getByText(/预期来源未知/)).toBeTruthy()
})
