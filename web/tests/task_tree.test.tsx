import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { SessionGate } from '../src/session_gate'
import { makeNetwork, observed, taskRow, initialRun, taskKey, profile } from './monitor_fixture'
import { readRoute } from '../src/desk_client'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
const click = async (name: string) => fireEvent.click(await screen.findByRole('button', { name }))
function browseTasks() {
  history.replaceState({}, '', '/#page=tasks&start=2026-02-01&end=2026-02-12')
  const net = makeNetwork()
  net.data.instances = {
    ...observed,
    group_total: 1,
    total: 2,
    items: [taskRow, { ...taskRow, state: 'Success', key: { ...taskKey, as_of_date: '2026-02-06' } }],
  }
  return net
}

it('collapses the portfolio and task independently and opens the chosen date in the dependency grid', async () => {
  const net = browseTasks()
  render(<SessionGate />)
  await screen.findByText('状态更新时间')
  const count = () => document.querySelectorAll('.taskRow').length
  await waitFor(() => expect(count()).toBe(2))
  await click('任务 ID valuation.A')
  expect(count()).toBe(0)
  await click('任务组 prices.A')
  expect(screen.queryByText('valuation.A', { selector: '.taskBranch b' })).toBeNull()
  await click('任务组 prices.A')
  expect(count()).toBe(0)
  await click('任务 ID valuation.A')
  expect(count()).toBe(2)
  await click('全部折叠')
  expect(count()).toBe(0)
  await click('全部展开')
  expect(count()).toBe(2)
  net.data.grid = { ...observed, items: [], total: 0 }
  await click('依赖 Grid valuation.A 2026-02-06')
  expect(readRoute()).toMatchObject({
    grid: 'anchor',
    target: 'valuation.A',
    center: '2026-02-06',
    centerId: 'valuation.A',
    dayKey: '2026-02-06',
    listStart: '2026-02-01',
    listEnd: '2026-02-12',
  })
  expect(readRoute().start).toBeUndefined()
})

it('clears unsubmitted business dates when the current query is already unfiltered', async () => {
  browseTasks()
  history.replaceState({}, '', '/#page=tasks')
  render(<SessionGate />)
  const start = await screen.findByLabelText('起始日')
  fireEvent.change(start, { target: { value: '2026-11-01' } })
  await click('清空筛选')
  expect((screen.getByLabelText('起始日') as HTMLInputElement).value).toBe('')
})

it('opens an instance DAG for its own business day without leaving the list', async () => {
  const net = browseTasks()
  net.data.grid = { ...observed, items: [{ ...taskRow, parents: [], evidence_parents: [], candidate_parents: [] }] }
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  render(<SessionGate />)
  await click('DAG valuation.A 2026-02-09')
  await screen.findByRole('dialog', { name: '任务 DAG' })
  expect(net.handle.mock.calls.some(([url]) => url.includes('start=2026-02-09&end=2026-02-09'))).toBe(true)
  await click('关闭任务 DAG')
  expect(screen.queryByRole('dialog')).toBeNull()
  await click('任务组 Grid prices.A')
  expect(readRoute()).toMatchObject({ grid: 'group', target: 'prices.A', center: '2026-02-09' })
})

it('keeps group actions independent of task viewing rights and temporary commands isolated', async () => {
  const net = browseTasks()
  net.data.session = { ...profile, rights: ['task_view', 'one_off_task_execute'] }
  net.data.instances = {
    ...observed,
    total: 2,
    group_total: 2,
    items: [
      { ...taskRow, template: null, limited: true, configurable: false, total_attempts: null },
      { ...taskRow, key: { ...taskKey, task_instance_id: 'custom' }, temporary: true, group: null },
    ],
  }
  render(<SessionGate />)
  await screen.findByRole('button', { name: '任务组 临时任务' })
  expect(screen.queryByRole('button', { name: /Seeder 配置|模板配置/ })).toBeNull()
  expect(screen.queryByRole('button', { name: '任务组 Grid 临时任务' })).toBeNull()
  expect(document.querySelector('.taskRow')?.textContent).toContain('—')
})

it('links to the recorded parameters or pre-fills a missing offline series without running it', async () => {
  const net = browseTasks()
  net.data.seeders = {
    source: 'run-a',
    groups: [],
    templates: [{ template: 'pricing', version: 'v1', published: 1, can_run: true }],
  }
  net.data['executions/2'] = {
    ...observed,
    ...initialRun,
    key: taskKey,
    execution_id: 2,
    definition: {
      template: 'pricing',
      group: 'prices.A',
      version: 'offline',
      parameters: { portfolio: 'A', ledger: 9007199254740992, tick: 0 },
    },
    parameter_literals: { ledger: '9007199254740993', tick: '-0.0' },
  }
  net.data['seeders/fields'] = {
    enabled: true,
    task_names: ['prices', 'seeder'],
    identity_parameters: ['portfolio'],
    parameters: { portfolio: { display_title: '组合', type: 'str' } },
  }
  render(<SessionGate />)
  await click('Seeder 配置 prices.A')
  expect(((await screen.findByLabelText('值 1')) as HTMLInputElement).value).toBe('A')
  expect(((await screen.findByLabelText('值 2')) as HTMLInputElement).value).toBe('9007199254740993')
  expect(((await screen.findByLabelText('值 3')) as HTMLInputElement).value).toBe('-0.0')
  expect(location.hash).not.toContain('portfolio')
  expect(net.handle.mock.calls.some(([url]) => url.endsWith('seeders/run'))).toBe(false)
  await click('返回')
  await screen.findByText('尚无 Seeder 运行记录')
})

it('does not fall back to an unrelated template if the imported source has no configuration', async () => {
  const net = browseTasks()
  net.data['config/status'] = { templates: [], folders: [], files: [], versions: [] }
  render(<SessionGate />)
  await click('模板配置 prices.A')
  await screen.findByText('找不到可访问的组模板 pricing')
})
