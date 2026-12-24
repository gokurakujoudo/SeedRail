import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { it, expect, vi, afterEach } from 'vitest'
import { SessionGate } from '../../src/session_gate'
import { makeNetwork, observed, fridayKey, taskKey, initialRun, logTime } from '../monitor_fixture'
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
    inputs: [],
  }
  const second = { ...quote, key: { task_instance_id: 'other', as_of_date: taskKey.as_of_date }, group: 'prices.A' }
  const nav = {
    ...second,
    key: taskKey,
    parents: [fridayKey, second.key],
    restricted: true,
    state: 'Ready',
    attempts: 2,
    switching: true,
    inputs: [{ run: 2, input: initialRun.inputs[0] }],
    more: true,
  }
  net.data.grid = { ...observed, total: 3, truncated: true, items: [nav, second, quote] }
  history.replaceState({}, '', '/#page=tasks')
  render(<SessionGate />)
  return net
}
it('anchors Monday valuation, shows the Friday price once, and preserves filters on return', async () => {
  const net = openGrid()
  await click('依赖 Grid')
  await screen.findByText(/部分结果/)
  expect(document.querySelectorAll('.matrixCell')).toHaveLength(3)
  expect(screen.getByTitle('本版共 2 次执行')).toBeTruthy()
  expect(document.querySelectorAll('.matrixCanvas svg path[stroke]')).toHaveLength(2)
  await click('派发证据')
  await waitFor(() => expect(location.hash).toContain('mode=facts'))
  await click(/2026-02-06$/)
  change('显示状态', 'Success')
  await waitFor(() => expect(document.querySelectorAll('.matrixCell:disabled')).toHaveLength(1))
  change('显示任务组', 'quotes')
  await waitFor(() => expect(location.hash).toContain('family=quotes'))
  change('起始日', '2026-02-09')
  change('截至', '2026-02-10')
  change('深度', '3')
  change('上限', '20')
  await click('应用范围')
  await waitFor(() =>
    expect(net.handle.mock.calls.some(([url]) => url.includes('depth=3') && url.includes('end=2026-02-10'))).toBe(true),
  )
  await click(/quotes 2026-02-06 Success/)
  await click('收起详情')
  await screen.findByText('任务列表')
  await click('候选依赖')
  await click('任务列表')
  await screen.findByText('清空筛选')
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
  await click(/最近执行/)
  await click('任务组 Grid')
  await screen.findByText(/任务组 Grid · prices.A/)
  await click(/valuation.A 2026-02-09 Ready/)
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
    items: [{ key: taskKey, state: 'Paused', parents: [fridayKey], inputs: [], group: 'prices.A', not_before: null }],
  }
  await click('依赖 Grid')
  await screen.findByText(/未登记或范围外/)
  net.data.grid = Response.json({ code: 'runtime_changed' }, { status: 409 })
  await click('刷新视图')
  await screen.findByText(/运行库已更换/)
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

import { showEvidence } from '../../src/desk_client'
it('identifies matching inputs and counts a failed feed separately', () => {
  const missing = { key: fridayKey, state: null!, execution_id: 0 }
  const failed = { ...initialRun.inputs[0], state: 'Failure', task_instance_version: 0 }
  expect(showEvidence(missing)).toContain('未登记')
  expect(showEvidence(failed)).toBe('参与计数 Failure v0 #44')
  expect(showEvidence({ ...failed, required: 'Failure' })).toBe('命中 Failure v0 #44')
})
it('follows the active or best result without changing the historical definition', async () => {
  const net = openGrid()
  net.data.executions = {
    ...observed,
    items: [
      {
        ...initialRun,
        inputs: [],
        manual_action: 'force_rerun',
        definition: { task_id: 'seeder', expected_exit_codes: [0], parameters: {} },
      },
      { ...initialRun, execution_id: 2, inputs: [], dispatched_at: logTime },
    ],
  }
  await click(/活动执行/)
  await screen.findByText('无依赖')
  await click(/最佳结果/)
  await screen.findByText('人工绕过依赖')
  await screen.findByText(/离线导入/)
  expect(location.hash).toContain('run=1')
})
