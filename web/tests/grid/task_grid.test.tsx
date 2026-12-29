import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { it, expect, vi, afterEach } from 'vitest'
import { SessionGate } from '../../src/session_gate'
import { makeNetwork, observed, fridayKey, taskKey, taskRow, initialRun, logTime } from '../monitor_fixture'
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
const click = async (name: string | RegExp) =>
  fireEvent.click(await screen.findByRole('button', { name }, { timeout: 3500 }))
const change = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
function openGrid() {
  const net = makeNetwork()
  const quote = {
    key: fridayKey,
    group: 'quotes',
    state: 'Success',
    version: 1,
    not_before: logTime,
    offset: 1,
    parents: [],
    candidate_parents: [],
    evidence_parents: [],
    inputs: [],
  }
  const second = { ...quote, key: { task_instance_id: 'other', as_of_date: taskKey.as_of_date }, group: 'prices.A' }
  const nav = {
    ...second,
    key: taskKey,
    parents: [fridayKey, second.key],
    candidate_parents: [fridayKey, second.key],
    evidence_parents: [fridayKey],
    restricted: true,
    state: 'Ready',
    attempts: 2,
    state_changed_at: logTime,
    total_attempts: 4,
    retry_at: logTime,
    switching: true,
    inputs: [{ run: 2, input: initialRun.inputs[0] }],
    more: true,
  }
  net.data.grid = { ...observed, total: 3, truncated: true, items: [nav, second, quote] }
  history.replaceState({}, '', '/#page=tasks')
  render(<SessionGate />)
  return net
}
it('anchors Monday valuation, shows the Friday price once and explains its release', async () => {
  const net = openGrid()
  await click('依赖 Grid')
  await screen.findByText(/部分结果/)
  expect(document.querySelectorAll('.matrixCell')).toHaveLength(3)
  const current = screen.getByRole('button', { name: 'valuation.A 2026-02-09 Ready' })
  expect(current.textContent).toBe('')
  expect(screen.queryByLabelText('深度')).toBeNull()
  fireEvent.mouseEnter(current)
  const tip = await screen.findByRole('tooltip')
  for (const text of [
    '状态更新',
    '最早启动',
    '重试时间',
    '总执行次数',
    '4',
    'v1',
    '本版 2 次',
    '等待换版',
    '存在受限依赖',
  ])
    expect(tip.textContent).toContain(text)
  fireEvent.mouseLeave(current)
  expect(screen.queryByRole('tooltip')).toBeNull()
  expect(screen.queryByRole('button', { name: /候选依赖|派发证据/ })).toBeNull()
  expect(net.handle.mock.calls.some(([url]) => url.includes('evidence='))).toBe(false)
  const routes = document.querySelectorAll('.matrixCanvas path[data-direction=upstream]')
  expect(routes).toHaveLength(2)
  expect([...routes].filter((p) => p.hasAttribute('stroke-dasharray'))).toHaveLength(1)
  const input = screen.getByRole('button', { name: 'quotes 2026-02-06 Success' })
  fireEvent.mouseEnter(input)
  expect(document.querySelectorAll('.matrixCanvas path[data-muted=true]')).toHaveLength(1)
  fireEvent.mouseLeave(input)
  expect(document.querySelectorAll('.matrixCanvas path[data-muted=true]')).toHaveLength(0)
})
it('marks an input with protected dispatch history without claiming it was unused', async () => {
  openGrid()
  await click('依赖 Grid')
  await screen.findByText('无可见派发依据')
  const peer = await screen.findByRole('button', { name: 'other 2026-02-09 Success' })
  fireEvent.focus(peer)
  expect(screen.getByRole('tooltip').textContent).toContain('候选 · 派发依据受限')
  fireEvent.blur(peer)
  fireEvent.click(peer)
  await waitFor(() =>
    expect(document.querySelector('path[data-direction=downstream]')?.getAttribute('stroke-dasharray')).toBeTruthy(),
  )
  fireEvent.mouseEnter(screen.getByRole('button', { name: 'valuation.A 2026-02-09 Ready' }))
  expect(screen.getByRole('tooltip').textContent).toContain('候选 · 派发依据受限')
})
it('follows a Friday input from Monday details without carrying hidden group filters', async () => {
  const net = openGrid()
  await click('依赖 Grid')
  await screen.findByText(/部分结果/)
  change('显示任务组', 'prices.A')
  await waitFor(() => expect(location.hash).toContain('family=prices.A'))
  await click('valuation.A 2026-02-09 Ready')
  await click('查看实例详情')
  await screen.findByText('首次放行证据')
  net.data['instances/detail'] = { ...taskRow, key: fridayKey, group: 'quotes' }
  await click(/quotes · 2026-02-06 · 要求/)
  await waitFor(() =>
    expect(document.querySelector('.matrixCell[aria-pressed=true]')?.getAttribute('aria-label')).toBe(
      'quotes 2026-02-06 Success',
    ),
  )
  await click('任务组 Grid')
  await screen.findByText('任务组 Grid · quotes')
  const price = await screen.findByRole('button', { name: 'quotes 2026-02-06 Success' })
  expect(price.hasAttribute('disabled')).toBe(false)
})
it('shows only observed days in the group grid and pins the historical command', async () => {
  const net = openGrid()
  const definition = {
    template: 'prices',
    group: 'prices.A',
    version: 'v1',
    parameters: { book: 'equity' },
    argv: ['close.exe', 'HK'],
    task_id: 'close',
    not_before: logTime,
  }
  net.data.executions = { ...observed, items: [{ ...initialRun, definition, restricted: true }] }
  await screen.findByText(/任务定义与参数/)
  expect(screen.getByText(/close.exe/)).toBeTruthy()
  await click(/#1 · v0/)
  await click('任务组 Grid')
  await screen.findByText(/任务组 Grid · prices.A/)
  await click(/valuation.A 2026-02-09 Ready/)
  await click('查看实例详情')
  await screen.findByText(/任务定义与参数/)
  await click('收起详情')
  net.data.grid = { ...observed, items: [] }
  await click('刷新视图')
  await screen.findByText('该范围内没有可见实例')
})
it('keeps a forecast separate from the registered successor when refreshed', async () => {
  const net = openGrid()
  net.data.executions = {
    ...observed,
    items: [{ ...initialRun, definition: { task_id: 'seeder', parameters: {}, submission: 'desk.abc' } }],
  }
  const plan = {
    ...observed,
    day: '2026-02-10',
    kind: 'forecast',
    status: 'planned',
    origin: 1,
    official: 2,
    items: [
      {
        key: fridayKey,
        status: 'Paused',
        depends: { rule: 'ALL' },
        restricted: true,
        change: 'added',
        not_before: logTime,
      },
    ],
  }
  net.data['seeders/preview'] = plan
  await click('预览 Seed 目标与任务')
  await screen.findByText(/按当前激活版本估算/)
  expect(screen.getByText(/新增/)).toBeTruthy()
  net.data['seeders/preview'] = {
    ...plan,
    kind: 'actual',
    status: 'registered',
    items: [{ key: fridayKey, status: 'accepted', version: 0 }],
  }
  await click('重新查询')
  await screen.findByText(/实际登记/)
  await click('quotes')
  expect(location.hash).toContain('id=quotes')
  expect(net.handle.mock.calls.some(([path, opts]) => path.includes('seeders') && opts.method === 'POST')).toBe(false)
})

it('distinguishes a missing parent from a protected dependency and from a disconnected runtime', async () => {
  const net = openGrid()
  net.data.grid = {
    ...observed,
    items: [
      {
        key: taskKey,
        state: 'Paused',
        parents: [fridayKey],
        candidate_parents: [fridayKey],
        evidence_parents: [],
        inputs: [],
        group: 'prices.A',
        not_before: null,
      },
    ],
  }
  await click('依赖 Grid')
  fireEvent.mouseEnter(await screen.findByRole('button', { name: 'valuation.A 2026-02-09 Paused' }))
  expect(screen.getByRole('tooltip').textContent).toContain('未登记或范围外')
  net.data.grid = Response.json({ code: 'runtime_changed' }, { status: 409 })
  await click('刷新视图')
  await screen.findByText(/运行库已更换/)
})
it('draws the outgoing recorded connection even without visible execution numbers', async () => {
  const net = openGrid()
  const key = { task_instance_id: 'submit', as_of_date: taskKey.as_of_date }
  const base = { group: 'prices.A', state: 'Success', inputs: [], version: 0, not_before: null }
  net.data.grid = {
    ...observed,
    items: [
      { ...base, key: taskKey, parents: [], candidate_parents: [], evidence_parents: [] },
      { ...base, key, parents: [taskKey], candidate_parents: [], evidence_parents: [taskKey] },
    ],
  }
  await click('任务组 Grid')
  await screen.findByRole('button', { name: 'submit 2026-02-09 Success' })
  const line = document.querySelector('path[data-direction=downstream]')!
  expect(line.hasAttribute('stroke-dasharray')).toBe(false)
  expect(screen.queryByText(/本版共/)).toBeNull()
  const peer = screen.getByRole('button', { name: 'submit 2026-02-09 Success' })
  fireEvent.focus(peer)
  fireEvent.blur(peer)
  await click('submit 2026-02-09 Success')
  await waitFor(() => expect(document.querySelector('path[data-direction=upstream]')).toBeTruthy())
})

it('reports an unavailable successor instead of presenting an old result', async () => {
  const net = openGrid()
  net.data.executions = {
    ...observed,
    items: [{ ...initialRun, definition: { task_id: 'seeder', parameters: {}, submission: 'desk.xyz' } }],
  }
  net.data['seeders/preview'] = {
    ...observed,
    day: '2026-02-09',
    kind: 'forecast',
    status: 'inactive_group',
    origin: 1,
    items: [],
  }
  await click('预览 Seed 目标与任务')
  await screen.findByText('模板未激活或已禁用')
  net.data['seeders/preview'] = Response.json({ code: 'unknown_execution' }, { status: 404 })
  await click('重新查询')
  await screen.findByRole('alert')
  expect(screen.queryByText('模板未激活或已禁用')).toBeNull()
})

it('follows the active or previous execution without changing the historical definition', async () => {
  const net = openGrid()
  const definition = { task_id: 'seeder', expected_exit_codes: [0], parameters: {}, depends: null }
  net.data.executions = {
    ...observed,
    items: [
      {
        ...initialRun,
        inputs: [],
        manual_action: 'force_rerun',
        definition,
      },
      { ...initialRun, definition, execution_id: 2, execution_number: 2, inputs: [], dispatched_at: logTime },
    ],
  }
  await click(/活动执行/)
  await screen.findByText('无依赖')
  await click(/#1 · v0/)
  await screen.findByText('人工绕过依赖')
  await screen.findByText(/离线导入/)
  expect(location.hash).toContain('run=1')
})
