import { fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import {
  getButton,
  press,
  startReview,
  endReview,
  summary,
  active,
  standby,
  first,
  group,
  match,
} from './dispatch_fixture'
import { meanings } from '../../src/desk_client'

afterEach(endReview)

it('pins a consumer by execution id and locates the original input even when the same task was retried', async () => {
  const net = startReview()
  const next = { ...first, key: { ...first.key, task_instance_id: 'settle' }, execution_id: 12 }
  const original = { ...first, offset: null, used: true }
  const retried = { ...first, execution_id: 2, execution_number: 2 }
  net.data['executions/1/dispatch'] = {
    ...summary,
    items: [first, retried, { ...next, parents: [original, { ...retried, offset: null, used: true }] }],
  }
  net.data['executions/12/dispatch'] = (url: URL) => ({
    ...summary,
    ...next,
    total: 51,
    items: [first, { ...next, parents: [{ ...original, offset: 50 }] }],
    conditions:
      url.searchParams.get('offset') === '50'
        ? [{ ...match, ...first, corrected_at: null, path: [49], used: false, matched: false, reason: 'unmatched' }]
        : [group],
  })
  await press('复盘本次派发')
  const edge = await getButton(/^定位条件 valuation.A .*#1 .* → settle /)
  expect(document.querySelectorAll('.dagNode')).toHaveLength(3)
  fireEvent.keyDown(edge, { key: ' ' })
  await screen.findByText('51–51 / 51')
  expect(screen.getByLabelText('依赖条件').textContent).toContain('未命中')
  expect(document.querySelector('[aria-label="依赖条件"] [aria-pressed=true]')).toBeTruthy()
  await press('返回上一步')
  await getButton(/^定位条件 valuation.A .*#2 .* → settle /)
})

it('preserves a panned camera after returning to a selected relation', async () => {
  startReview()
  await press('复盘本次派发')
  await press(/^定位条件 quotes /)
  await press('放大')
  const readCamera = () => document.querySelector<HTMLElement>('.dagStage')!.style.transform
  const zoomed = readCamera()
  await press(/^quotes 2026-02-06 v0 #1 Success$/)
  await screen.findByText('本次派发无依赖')
  await press('返回上一步')
  await getButton(/^定位条件 quotes /)
  expect(readCamera()).toBe(zoomed)
})

it('separates live observations, current groups and absent candidates from past inputs', async () => {
  const net = startReview()
  const missing = { ...standby, state: null, execution_id: null, execution_number: null, version: null }
  net.data['executions/2/dispatch'] = {
    ...active,
    total: 3,
    items: [{ ...active.items[0], parents: [{ ...missing, offset: 2, used: false }] }, missing],
    conditions: [
      { ...group, verdict: 'WAITING', used: false },
      { ...match, state: 'Interrupted', reason: 'pending', matched: false },
      { ...missing, path: [1], reason: 'missing', correction_count: null },
    ],
  }
  await press('复盘本次派发')
  await press('当前判定')
  await screen.findByText('等待中')
  expect(screen.getByLabelText('依赖条件').textContent).toContain('等待结果')
  expect((await getButton(/^market.backup 2026-02-06 未登记/)).hasAttribute('disabled')).toBe(true)
  await press('关闭任务 DAG')
  net.data['executions/2/dispatch'] = { ...active, conditions: [], total: 0 }
  await press('复盘本次派发')
  await press('当前判定')
  await screen.findByText('当前无依赖')
})

it('loads the referenced execution when a restricted consumer cannot report its condition offset', async () => {
  const net = startReview()
  const consumer = {
    ...standby,
    execution_number: null,
    parents: [{ key: first.key, execution_id: 1, used: true, offset: null }],
  }
  net.data['executions/1/dispatch'] = { ...summary, items: [first, consumer] }
  net.data['executions/45/dispatch'] = {
    ...summary,
    ...consumer,
    items: [consumer, first],
    restricted: true,
    total: 0,
    conditions: [],
  }
  await press('复盘本次派发')
  await press(/^定位条件 valuation.A .* → market.backup /)
  await screen.findByText('依据受限，无法核实完整条件。')
  expect(screen.queryByRole('button', { name: /^定位条件 / })).toBeNull()
})

it('distinguishes a pending version with no attempt from a task that was never registered', async () => {
  const net = startReview()
  const switching = { ...standby, execution_id: null, state: null, version: 2, switching: true }
  net.data['executions/1/dispatch'] = {
    ...summary,
    items: [first, switching],
    conditions: [{ ...switching, reason: 'switching', path: [] }],
    total: 1,
  }
  await press('复盘本次派发')
  const card = await getButton(/^market.backup 2026-02-06 v2 换版中$/)
  expect(card.hasAttribute('disabled')).toBe(true)
  expect(document.querySelector('.dagOpen')).toBeNull()
  expect(screen.getByLabelText('依赖条件').textContent).not.toMatch(/未登记|#1/)
})

it('keeps current matches distinct from historical evidence and still reports a clipped correction', async () => {
  const net = startReview()
  net.data['executions/1/dispatch'] = {
    ...summary,
    truncated: true,
    items: [first],
    conditions: [match],
    total: 1,
  }
  net.data['executions/2/dispatch'] = {
    ...active,
    conditions: [match],
    total: 1,
  }
  await press('复盘本次派发')
  await screen.findByText(/后续修正 Abolished/)
  await press(/quotes.*追溯执行/)
  await screen.findByText('本次派发无依赖')
  expect(net.handle.mock.calls.some(([path]) => path.includes('executions/44/dispatch?'))).toBe(true)
  await press('返回上一步')
  await screen.findByText(/后续修正 Abolished/)
  await press('当前判定')
  await screen.findByText('已命中')
  expect(screen.queryByText(/后续修正 Abolished/)).toBeNull()
})

it('closes a pending request before its stale response can display a previous account’s data', async () => {
  const net = startReview()
  const pending = Promise.withResolvers<Response>()
  const call = net.handle.getMockImplementation()!
  net.handle.mockImplementation((path, opts) =>
    path.includes('executions/1/dispatch?') ? pending.promise : call(path, opts),
  )
  await press('复盘本次派发')
  await screen.findByText('正在读取判定条件…')
  await press('关闭')
  const request = net.handle.mock.calls.find(([path]) => path.includes('executions/1/dispatch?'))
  await waitFor(() => expect(request![1].signal!.aborted).toBe(true))
  pending.resolve(Response.json(summary))
  expect(screen.queryByLabelText('依赖条件')).toBeNull()
})

it('does not infer a successful release when a retried execution is unavailable', async () => {
  const net = startReview()
  net.data['executions/1/dispatch'] = {
    ...summary,
    conditions: [
      { ...group, used: false },
      { ...match, execution_number: null },
    ],
  }
  net.data['executions/44/dispatch'] = Response.json({ code: 'unknown_execution' }, { status: 404 })
  await press('复盘本次派发')
  await screen.findByText('已满足 · 未采用')
  await press(/^展开 quotes /)
  await screen.findByText(meanings.unknown_execution)
  expect(screen.queryByLabelText('依赖条件')).toBeNull()
})
