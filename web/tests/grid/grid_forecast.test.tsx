import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, afterEach, vi } from 'vitest'
import { SessionGate } from '../../src/session_gate'
import { makeNetwork, taskKey, observed, logTime } from '../monitor_fixture'
import { showTime } from '../../src/desk_client'
import { getQuery } from '../../src/grid/grid_order'

const actual = {
  key: taskKey,
  group: 'prices.A',
  version: 0,
  state: 'Success',
  parents: [],
  candidate_parents: [],
  evidence_parents: [],
  inputs: [],
  not_before: null,
}
const tomorrow = {
  key: { ...taskKey, as_of_date: '2026-02-10' },
  group: 'prices.A',
  seeder: { ...taskKey, task_instance_id: 'prices.A.seeder' },
  expected_at: logTime,
}
function openGrid(grid: 'group' | 'anchor', items: unknown[], forecasts: unknown[], counts?: Record<string, number>) {
  const net = makeNetwork()
  net.data.grid = {
    ...observed,
    items,
    forecasts,
    registered_counts: counts,
    range_start: '2026-02-02',
    range_end: '2026-02-16',
  }
  history.replaceState(
    {},
    '',
    '/#page=tasks&' +
      new URLSearchParams({
        grid,
        target: grid === 'anchor' ? taskKey.task_instance_id : actual.group,
        focus: taskKey.task_instance_id,
        dayKey: taskKey.as_of_date,
        center: taskKey.as_of_date,
        centerId: taskKey.task_instance_id,
      }),
  )
  render(<SessionGate />)
  return net
}
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('counts both successful outcomes once and preserves the missing continuation reason', async () => {
  const corrected = { ...actual, state: 'ManuallySucceeded' }
  const natural = { ...actual, key: tomorrow.seeder }
  const failed = { ...actual, key: { ...taskKey, task_instance_id: 'check' }, state: 'Failure' }
  const forecast = { ...tomorrow, blocked: corrected.state, blocked_by: tomorrow.seeder }
  const counts = { Success: 4, ManuallySucceeded: 2, Failure: 1 }
  openGrid('group', [corrected, natural, failed], [forecast], counts)
  const cell = await screen.findByRole('button', { name: 'valuation.A 2026-02-09 Success' })
  expect(cell.dataset.state).toBe('Success')
  expect(screen.getByLabelText('当前实例').textContent).toContain('Success')
  expect(screen.getByText('Success', { selector: '.matrixLegend span' }).textContent).toContain('2')
  expect(screen.getByRole('option', { name: 'Success' }).title).toContain('6')
  expect(screen.queryByRole('option', { name: corrected.state })).toBeNull()
  fireEvent.focus(cell)
  expect(screen.getByRole('tooltip').textContent).not.toContain('ManuallySucceeded')
  fireEvent.focus(screen.getByRole('button', { name: 'valuation.A 2026-02-10 未 Seed' }))
  expect(screen.getByRole('tooltip').textContent).toContain('已在系统外确认，但未登记后续任务')
  expect(screen.getByRole('tooltip').textContent).not.toContain('ManuallySucceeded')
  fireEvent.change(screen.getByLabelText('显示状态'), { target: { value: 'Success' } })
  await waitFor(() => expect(screen.getByLabelText(/check 2026/).hasAttribute('disabled')).toBe(true))
  expect(screen.getByText(/Success 共 6 项/)).toBeTruthy()
  expect(cell.hasAttribute('disabled')).toBe(false)
  expect(screen.getByLabelText(/prices.A.seeder 2026/).hasAttribute('disabled')).toBe(false)
  expect(corrected.state).toBe('ManuallySucceeded')
  expect(counts.Success).toBe(4)
})

it('keeps the instance date as the range center when inspecting another task and allows replacement', async () => {
  const other = { ...actual, key: { ...taskKey, task_instance_id: 'other' } }
  const net = openGrid('group', [actual, other], [])
  fireEvent.click(await screen.findByRole('button', { name: 'other 2026-02-09 Success' }, { timeout: 4500 }))
  await waitFor(() => expect(location.hash).toContain('focus=other'))
  const request = net.handle.mock.calls.find(([url]) => url.includes('group=prices.A'))!
  const params = new URL(request[0], 'http://desk').searchParams
  expect(params.get('center')).toBe(taskKey.as_of_date)
  expect(params.get('center_id')).toBe(taskKey.task_instance_id)
  expect(screen.getByDisplayValue('2026-02-02')).toBeTruthy()
  expect(screen.getByDisplayValue('2026-02-16')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '选择日期段' }))
  for (const name of ['2026-02-06', '2026-02-09']) fireEvent.click(screen.getByRole('button', { name }))
  fireEvent.click(screen.getByRole('button', { name: '应用日期' }))
  fireEvent.click(screen.getByRole('button', { name: '应用范围' }))
  await waitFor(() => expect(location.hash).toContain('start=2026-02-06'))
  expect(location.hash).not.toContain('center=2026')
  expect(
    getQuery({ grid: 'group', target: 'prices.A', start: '2026-02-09', center: '2026-02-09', centerId: 'other' }).has(
      'center',
    ),
  ).toBe(false)
})

it('shows the source Seeder and local earliest creation time without inventing a state or execution', async () => {
  const net = openGrid('anchor', [actual], [tomorrow, { ...tomorrow, key: actual.key }])
  const box = await screen.findByRole('button', { name: 'valuation.A 2026-02-10 待 Seed' })
  expect(document.querySelectorAll('.matrixCell')).toHaveLength(1)
  expect(document.querySelectorAll('.matrixForecast')).toHaveLength(1)
  expect(screen.getByText(/1\/1 实例/)).toBeTruthy()
  fireEvent.focus(box)
  const tip = screen.getByRole('tooltip')
  expect(tip.textContent).toContain('prices.A.seeder')
  expect(tip.textContent).toContain(taskKey.as_of_date)
  expect(tip.textContent).toContain(showTime(logTime))
  fireEvent.click(box)
  fireEvent.doubleClick(box)
  await waitFor(() => expect(box.getAttribute('aria-pressed')).toBe('true'))
  expect(screen.queryByRole('button', { name: 'DAG' })).toBeNull()
  expect(new URLSearchParams(location.hash.slice(1)).has('id')).toBe(false)
  expect(net.handle.mock.calls.some(([url]) => url.includes('/instances/detail'))).toBe(false)
  net.data.grid = { ...observed, items: [actual, { ...actual, key: tomorrow.key }], forecasts: [tomorrow] }
  fireEvent.click(screen.getByRole('button', { name: '刷新视图' }))
  const created = await screen.findByRole('button', { name: 'valuation.A 2026-02-10 Success' })
  expect(created.getAttribute('aria-pressed')).toBe('true')
  expect(screen.queryByRole('tooltip')).toBeNull()
  expect(document.querySelectorAll('.matrixForecast')).toHaveLength(0)
})

it('renders forecast-only dates without offering an instance action or promising a creation time', async () => {
  openGrid('group', [], [{ ...tomorrow, expected_at: null }])
  const box = await screen.findByRole('button', { name: 'valuation.A 2026-02-10 待 Seed' })
  expect(screen.queryByText('该范围内没有可见实例')).toBeNull()
  expect(screen.queryByRole('button', { name: 'DAG' })).toBeNull()
  fireEvent.mouseEnter(box)
  expect(screen.getByRole('tooltip').textContent).toContain('时间未定')
  fireEvent.keyDown(box, { key: 'Escape' })
  expect(screen.queryByRole('tooltip')).toBeNull()
})

it('opens a plan from an unregistered task without treating Seeder creation as a dependency', async () => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  const planned = { ...tomorrow, parents: [actual.key] }
  const child = { ...tomorrow, key: { ...tomorrow.key, task_instance_id: 'report' }, parents: [tomorrow.key] }
  const other = { ...actual, key: tomorrow.seeder }
  const net = openGrid('anchor', [actual, other], [planned, child])
  fireEvent.click(await screen.findByRole('button', { name: 'valuation.A 2026-02-10 待 Seed' }))
  fireEvent.click(await screen.findByRole('button', { name: '计划推算' }))
  const dialog = await screen.findByRole('dialog', { name: '任务 DAG' })
  expect(dialog.textContent).toContain('计划推算')
  expect(dialog.textContent).not.toMatch(/prices.A.seeder|派发依据/)
  expect(dialog.querySelectorAll('.dagNode')).toHaveLength(3)
  expect(dialog.querySelectorAll('path[stroke-dasharray]')).toHaveLength(2)
  expect(net.handle.mock.calls.some(([url]) => url.includes('/dispatch?'))).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: '关闭任务 DAG' }))
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('stops projection at a masked neighbor and omits parents outside the selected range', async () => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  const masked = { ...actual, key: tomorrow.seeder, group: 'hidden', masked: true, candidate_parents: [actual.key] }
  const absent = { ...taskKey, task_instance_id: 'unavailable' }
  const plan = { ...tomorrow, parents: [masked.key, absent] }
  openGrid('anchor', [actual, masked], [plan, { ...tomorrow, key: { ...taskKey, task_instance_id: 'other' } }])
  fireEvent.click(await screen.findByRole('button', { name: 'valuation.A 2026-02-10 待 Seed' }))
  fireEvent.click(await screen.findByRole('button', { name: '计划推算' }))
  const dialog = await screen.findByRole('dialog', { name: '任务 DAG' })
  expect(dialog.querySelectorAll('.dagNode')).toHaveLength(2)
  expect(dialog.querySelectorAll('.dagNode:disabled')).toHaveLength(1)
  expect(dialog.textContent).not.toMatch(/hidden|other|unavailable/)
})

it('distinguishes the predicted immediate Seeder from a failed or cancelled predecessor', async () => {
  const net = openGrid('anchor', [actual], [])
  const next = {
    ...tomorrow,
    projected: true,
    seeder: { ...tomorrow.seeder, as_of_date: '2026-02-10' },
    key: { ...tomorrow.key, as_of_date: '2026-02-11' },
    blocked_by: tomorrow.seeder,
  }
  const forecast = { ...next, blocked: 'Failure' }
  const cancelled = { ...tomorrow, blocked: 'Cancelled', blocked_by: tomorrow.seeder }
  await screen.findByRole('button', { name: 'valuation.A 2026-02-09 Success' })
  net.data.grid = { ...observed, items: [actual], forecasts: [forecast, cancelled], forecasts_truncated: true }
  fireEvent.click(screen.getByRole('button', { name: '刷新视图' }))
  await screen.findByText('仅显示部分预计任务')
  const blocked = screen.getByRole('button', { name: 'valuation.A 2026-02-11 未 Seed' })
  expect(blocked.dataset.blocked).toBe('Failure')
  fireEvent.mouseEnter(blocked)
  const tip = screen.getByRole('tooltip').textContent
  for (const value of ['按激活模板推算', '2026-02-10', '2026-02-09', '接续中断', 'Failure'])
    expect(tip).toContain(value)
  fireEvent.mouseLeave(blocked)
  const stop = screen.getByRole('button', { name: 'valuation.A 2026-02-10 未 Seed' })
  expect(stop.dataset.blocked).toBe('Cancelled')
  fireEvent.mouseEnter(stop)
  expect(screen.getByRole('tooltip').textContent).toContain('已取消')
  expect(screen.getByRole('tooltip').textContent?.match(/prices\.A\.seeder/g)).toHaveLength(1)
})

it('distinguishes creation from dependencies, even if the same handoff is also a candidate input', async () => {
  const seeder = { ...actual, key: tomorrow.seeder }
  const consumer = {
    ...tomorrow,
    parents: [actual.key, seeder.key],
    official: 5,
    key: { ...tomorrow.key, task_instance_id: 'fx.close' },
  }
  const report = { ...tomorrow, parents: [consumer.key] }
  openGrid('group', [actual, seeder], [consumer, report])
  const box = await screen.findByRole('button', { name: 'fx.close 2026-02-10 待 Seed' })
  fireEvent.click(box)
  await waitFor(() => expect(box.getAttribute('aria-pressed')).toBe('true'))
  expect(document.querySelectorAll('path[data-direction=upstream][stroke-dasharray]')).toHaveLength(2)
  expect(document.querySelectorAll('path[data-direction=downstream][stroke-dasharray]')).toHaveLength(1)
  const line = document.querySelector('path[data-direction=creation]')!
  expect(line.getAttribute('stroke-width')).toBe('3')
  expect(line.hasAttribute('stroke-dasharray')).toBe(true)
  fireEvent.focus(box)
  expect(screen.getByRole('tooltip').textContent).toContain('main v5')
  expect(document.querySelector('.matrixAxis [data-selected=true]')!.textContent).toContain('fx.close')
  fireEvent.click(screen.getByRole('button', { name: 'prices.A.seeder 2026-02-09 Success' }))
  await waitFor(() => expect(document.querySelectorAll('path[data-direction=creation]')).toHaveLength(2))
})

it('keeps only verified Seeder creations solid and shows the original generating attempt', async () => {
  const seeder = { ...actual, key: tomorrow.seeder }
  const prices = { ...actual, key: tomorrow.key, created_by: { key: seeder.key, version: 0, execution_number: 2 } }
  openGrid('group', [prices, seeder], [])
  const box = await screen.findByRole('button', { name: 'valuation.A 2026-02-10 Success' })
  fireEvent.click(box)
  await waitFor(() => expect(box.getAttribute('aria-pressed')).toBe('true'))
  const line = document.querySelector('path[data-direction=creation]')!
  expect(line.hasAttribute('stroke-dasharray')).toBe(false)
  expect(document.querySelector('path[data-direction=upstream]')).toBeNull()
  fireEvent.focus(box)
  expect(screen.getByRole('tooltip').textContent).toContain('prices.A.seeder')
  expect(screen.getByRole('tooltip').textContent).toContain('v0 #2')
  fireEvent.focus(screen.getByRole('button', { name: 'prices.A.seeder 2026-02-09 Success' }))
  expect(screen.getByRole('tooltip').textContent).toContain('Seeder · 实际创建')
})

it('keeps projected expansion read-only and marks dependencies beyond the permitted view', async () => {
  const quote = {
    ...tomorrow,
    key: { ...tomorrow.key, task_instance_id: 'fx.prices' },
    group: 'fx',
    restricted: true,
    blocked: 'Paused',
    expandable: ['upstream'],
  }
  const net = openGrid('anchor', [actual, { ...actual, key: tomorrow.seeder }], [quote])
  const box = await screen.findByRole('button', { name: 'fx.prices 2026-02-10 未 Seed' })
  fireEvent.click(box)
  const plus = await screen.findByRole('button', { name: '展开直接上游' })
  expect(screen.getByLabelText('预计任务').textContent).toContain('接续中断 · Paused')
  fireEvent.focus(box)
  expect(screen.getByRole('tooltip').textContent).toContain('部分依赖受限')
  fireEvent.focus(screen.getByRole('button', { name: 'prices.A.seeder 2026-02-09 Success' }))
  expect(screen.getByRole('tooltip').textContent).toContain('Seeder · 预计创建')
  fireEvent.click(plus)
  await waitFor(() => expect(location.hash).toContain('expand='))
  expect(JSON.parse(new URLSearchParams(location.hash.slice(1)).get('expand')!)).toEqual([
    { key: quote.key, direction: 'upstream' },
  ])
  expect(net.handle.mock.calls.some(([url]) => url.includes('/instances/detail'))).toBe(false)
  fireEvent.change(screen.getByRole('combobox', { name: '显示任务组' }), { target: { value: 'prices.A' } })
  await waitFor(() => expect(screen.queryByRole('button', { name: 'fx.prices 2026-02-10 未 Seed' })).toBeNull())
})
