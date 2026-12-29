import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import {
  getButton,
  press,
  startReview,
  endReview,
  summary,
  active,
  primary,
  standby,
  first,
  group,
  match,
  cell,
} from './dispatch_fixture'
import { showTime, meanings } from '../../src/desk_client'
import { taskKey, observed } from '../monitor_fixture'

afterEach(endReview)
const getGraph = () => screen.findByRole('dialog', { name: '任务 DAG' })
const selectRun = () => press('复盘本次派发')
const getCamera = () => document.querySelector<HTMLElement>('.dagStage')!.style.transform
const getRows = () => screen.getByLabelText('依赖条件').textContent!

it('keeps observed inputs separate from subsequent corrections and returns to the exact historical run', async () => {
  const net = startReview()
  await selectRun()
  const graph = await getGraph()
  expect(graph.textContent).toContain('首次派发 ' + showTime(first.dispatched_at))
  expect(graph.textContent).toContain('帧 37')
  expect(getRows()).toContain('Success')
  expect(getRows()).toContain('后续修正 Abolished')
  expect(getRows()).toContain(showTime(primary.corrected_at))
  expect(getRows()).toContain('运行中')
  expect(getRows()).toContain('成功组')
  expect(getRows()).toContain('ANY')
  expect(getRows()).toContain('命中 1')
  expect(graph.querySelectorAll('path[stroke-dasharray]')).toHaveLength(1)
  expect(within(graph).queryByRole('button', { name: '取消执行' })).toBeNull()
  const route = location.hash
  await press('放大')
  const original = getCamera()
  await press(/^展开 quotes /)
  await screen.findByText('本次派发无依赖')
  expect((await getGraph()).textContent).toContain('首次派发 ' + showTime(primary.dispatched_at))
  await press('返回上一步')
  await screen.findByText(/后续修正 Abolished/)
  expect(getCamera()).toEqual(original)
  const handle = { opener: {}, location: { replace: vi.fn() } }
  vi.spyOn(window, 'open').mockReturnValue(handle as unknown as Window)
  await press(/^在新标签页打开任务详情 quotes /)
  expect(handle.location.replace.mock.calls[0][0]).toContain('run=44')
  expect(location.hash).toBe(route)
  await press('当前判定')
  await waitFor(() =>
    expect(
      net.handle.mock.calls.some(([url]) => url.includes('executions/2/dispatch?') && url.includes('mode=current')),
    ).toBe(true),
  )
  await screen.findByText('按当前定义和最新执行重新核对')
  await press('首次派发时')
  await screen.findByText('本次执行尚未派发')
  await press('关闭任务 DAG')
  expect(location.hash).toBe(route)
})

it('locates the first duplicate condition from a relation beyond page one and highlights it by position', async () => {
  const net = startReview()
  const parent = { ...summary.items[0].parents[0], offset: 50 }
  net.data['executions/1/dispatch'] = (url: URL) => ({
    ...summary,
    total: 52,
    items: [{ ...first, parents: [parent] }, primary],
    conditions: url.searchParams.get('offset') === '50' ? [match, { ...match, path: [1], used: false }] : [group],
  })
  await selectRun()
  const link = /^定位条件 quotes .* → valuation.A /
  const edge = await getButton(link)
  fireEvent.keyDown(edge, { key: 'Tab' })
  fireEvent.keyDown(edge, { key: 'Enter' })
  await screen.findByText('51–52 / 52')
  expect(getRows()).toContain('已命中，未采用')
  expect((await getButton(link)).getAttribute('aria-pressed')).toBe('true')
  const rows = within(screen.getByLabelText('依赖条件')).getAllByRole('button')
  expect(rows[0].getAttribute('aria-pressed')).toBe('true')
  fireEvent.click(rows[1])
  expect(rows[0].getAttribute('aria-pressed')).toBe('false')
  expect(rows[1].getAttribute('aria-pressed')).toBe('true')
  fireEvent.click(await getButton(link))
  expect(rows[0].getAttribute('aria-pressed')).toBe('true')
  await press('上一页条件')
  await press('下一页条件')
  expect(await screen.findByText('51–52 / 52')).toBeTruthy()
})

it('opens the latest execution from a group grid while preserving its selection and camera', async () => {
  const net = startReview(true)
  await press('DAG')
  await press('缩小')
  const original = getCamera()
  await press('首次派发时')
  await screen.findByText('本次执行尚未派发')
  await press('返回上一步')
  await getGraph()
  expect(getCamera()).toEqual(original)
  await press('当前判定')
  await screen.findByText('按当前定义和最新执行重新核对')
  await press('关闭任务 DAG')
  expect(screen.queryByRole('dialog')).toBeNull()
  net.data.grid = { ...observed, access_stamp: 'scope', items: [{ ...cell, limited: true }] }
  await press('刷新视图')
  await press('DAG')
  await getGraph()
  expect(screen.queryByRole('button', { name: '首次派发时' })).toBeNull()
})

it('removes an open graph when the grid refreshes under different grants', async () => {
  const net = startReview(true)
  await press('DAG')
  await press('首次派发时')
  await screen.findByText('本次执行尚未派发')
  net.data.grid = { ...observed, access_stamp: 'reduced', items: [{ ...cell, latest_id: null, limited: true }] }
  await press('刷新视图')
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(document.querySelector('.dagNode')).toBeNull()
})

it.each([
  [{ frame: 24 }, '查询期间数据已变更'],
  [{ revision: 24, frame: 24 }, '查询期间数据已变更'],
  [{ access_stamp: null }, meanings.grants_changed],
  [{ access_stamp: 'new' }, meanings.grants_changed],
  [{ source: 'run-b' }, meanings.runtime_changed],
  [{ execution_id: 17 }, '查询期间数据已变更'],
])('discards a mismatched page instead of leaving another execution visible %j', async (change, error) => {
  const net = startReview()
  net.data['executions/1/dispatch'] = { ...summary, total: 51 }
  await selectRun()
  await getGraph()
  net.data['executions/1/dispatch'] = { ...summary, ...change }
  await press('下一页条件')
  await screen.findByText(error)
  expect(screen.queryByLabelText('依赖条件')).toBeNull()
  expect(document.querySelector('.dagNode')).toBeNull()
  if (error === meanings.runtime_changed) {
    expect(screen.queryByText('关闭')).toBeNull()
    expect(screen.getByRole('button', { name: '重新读取列表' })).toBeTruthy()
  } else await press('关闭')
})

it('hides restricted evidence and links to masked attempts', async () => {
  const net = startReview()
  net.data['executions/1/dispatch'] = {
    ...summary,
    latest_id: null,
    restricted: true,
    items: [
      { ...first, parents: [{ key: primary.key, execution_id: null, offset: null, used: false }] },
      { ...primary, masked: true, execution_id: null },
    ],
    conditions: [],
    total: 0,
  }
  await selectRun()
  const graph = await getGraph()
  expect(graph.textContent).toContain('依据受限')
  expect(graph.textContent).not.toMatch(/命中|未采用|Abolished|market/)
  expect(graph.querySelector('.dagOpen')).toBeNull()
  expect(graph.querySelector('.dagNode:disabled')).toBeTruthy()
})

it('labels bypass, missing records, pending changes and count-only evidence without recomputing conditions', async () => {
  const net = startReview()
  net.data['executions/1/dispatch'] = {
    ...summary,
    truncated: true,
    bypassed: true,
    conditions: [
      { ...group, rule: 'EXACTLY_N', waiting: 0, settled: true, verdict: 'IMPOSSIBLE' },
      { ...match, reason: 'unmatched', state: 'Failure', matched: false },
      { path: [1], key: taskKey, reason: 'missing' },
      { path: [2], key: standby.key, reason: 'switching', state: 'Ready' },
    ],
  }
  await selectRun()
  const graph = await getGraph()
  expect(graph.textContent).toContain('人工绕过，未采用依赖')
  expect(getRows()).toContain('后续修正 Abolished')
  expect(getRows()).not.toContain('计数依据')
  expect(graph.querySelectorAll('path[stroke-dasharray]')).toHaveLength(2)
  expect(getRows()).toContain('换版中')
  expect(getRows()).toContain('未登记')
  expect(graph.textContent).toContain('部分展示')
  await press('关闭任务 DAG')
  net.data['executions/1/dispatch'] = {
    ...summary,
    conditions: [{ ...match, matched: false, reason: 'unmatched', state: 'Failure' }],
  }
  await selectRun()
  await getGraph()
  expect(getRows()).toContain('计数依据，未命中')
  await press('关闭任务 DAG')
  net.data['executions/1/dispatch'] = {
    ...active,
    execution_id: 1,
    dispatched: true,
    items: [first],
    conditions: [],
    total: 0,
  }
  await selectRun()
  await screen.findByText('当时未记录')
})
