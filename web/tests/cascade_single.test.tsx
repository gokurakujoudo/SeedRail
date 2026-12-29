import { act, cleanup, fireEvent, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { observed } from './monitor_fixture'
import {
  openRecovery,
  day,
  key,
  detail,
  root,
  successor,
  plan,
  single,
  waiting,
  keep,
  commit,
  review,
  click,
  check,
  fill,
} from './cascade_fixture'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
it('locks one Friday execution and shows Monday in a read-only graph without extending the deadline', async () => {
  const net = openRecovery()
  await click(single)
  expect(await screen.findByText(/本轮最多自动重试 2 次/)).toBeTruthy()
  expect(net.previews()).toEqual([{ key, start: day, end: day }])
  expect(screen.queryByLabelText('追踪截止日')).toBeNull()
  expect(screen.getByText(/v3 #3 · ID 43/)).toBeTruthy()
  expect(check().checked).toBe(false)
  fireEvent.click(screen.getByText(/查看影响图/))
  expect(screen.getByText('Restricted successor')).toBeTruthy()
  const next = screen.getByLabelText('publish · 2026-12-14') as HTMLButtonElement
  expect(next.disabled).toBe(true)
  fireEvent.keyDown(next, { key: 'Enter' })
  fireEvent.click(next)
  expect(screen.queryByLabelText(/^初态 publish/)).toBeNull()
  fill('统一优先级', '9000')
  await click(review)
  expect(screen.getByText(/优先级 9000/)).toBeTruthy()
  expect(net.runs()).toEqual([])
  const submit = screen.getByRole('button', { name: commit })
  fireEvent.click(submit)
  fireEvent.click(submit)
  await screen.findByText(/已生效，请查看/)
  expect(net.runs()).toEqual([
    {
      key,
      start: day,
      end: day,
      token: plan.token,
      priority: 9000,
      request_id: expect.any(String),
      items: [{ id: 43, paused: false, extend: false }],
    },
  ])
})

it('keeps an unchanged retry out of the manual intervention history and restores keyboard focus', async () => {
  const net = openRecovery('WaitTime')
  const start = screen.getByRole('button', { name: waiting })
  start.focus()
  fireEvent.click(start)
  await screen.findByText(/之后最多再自动重试 1 次/)
  expect(screen.getByText(/v3 #2 · ID 42/)).toBeTruthy()
  expect(screen.queryByText(review)).toBeNull()
  fill('统一优先级', '3000')
  fireEvent.click(check())
  fill('延期方式', 'target')
  fill('目标时刻', '2026-12-09 07:00:00')
  expect(screen.queryByText(review)).toBeNull()
  fill('目标时刻', '2026-12-15 07:00:00')
  await click(review)
  expect(screen.getByText(/记录为人工干预/)).toBeTruthy()
  await click('返回调整')
  fireEvent.click(check())
  await click(keep)
  expect(document.activeElement).toBe(start)
  expect(net.runs()).toEqual([])
})

it('keeps an existing pause, makes extension explicit and distinguishes missing quota from zero', async () => {
  const net = openRecovery('Paused', { remaining_retries: undefined })
  await click(waiting)
  await screen.findByText(/额度未提供/)
  expect((screen.getByLabelText(/^初态 valuation/) as HTMLSelectElement).value).toBe('paused')
  expect(check().checked).toBe(false)
  fireEvent.click(check())
  await click(review)
  await click(commit)
  await screen.findByText(/已生效/)
  expect(net.runs()[0]).toMatchObject({ minutes: 30, items: [{ id: 42, paused: true, extend: true }] })
})

it('distinguishes keeping a manual release from rechecking the window on resume', async () => {
  const net = openRecovery('Ready', { remaining_retries: 0 })
  net.data['cascades/preview'] = { ...net.preview, items: [{ ...net.item, bypassed: true }] }
  await click(waiting)
  await screen.findByText(/仍跳过时间和依赖检查/)
  expect(screen.getByText(/原截止.*本次跳过，不适用延期/)).toBeTruthy()
  expect(screen.queryByText(/延期只影响这次执行/)).toBeNull()
  expect(check().disabled).toBe(true)
  expect(screen.queryByText(review)).toBeNull()
  fill(/^初态 valuation/, 'paused')
  expect(screen.getByText(/恢复后重新检查原时间和依赖/)).toBeTruthy()
  expect(check().disabled).toBe(false)
  await click(review)
  await click(commit)
  await screen.findByText(/已生效/)
  expect(net.runs()[0].items).toEqual([{ id: 42, paused: true, extend: false }])
})

it('drops all edits and requires a separate preview before a cascade may select other dates', async () => {
  const net = openRecovery()
  await click(single)
  await screen.findByText(review)
  fill('统一优先级', '0')
  fireEvent.click(check())
  fill('延长分钟', '90')
  await click('转到级联重跑')
  expect(screen.queryByText(review)).toBeNull()
  expect(net.previews()).toHaveLength(1)
  expect((screen.getByLabelText('起点开始日') as HTMLInputElement).value).toBe(day)
  await click('预览影响')
  await screen.findByText(review)
  expect(check().checked).toBe(true)
  expect((screen.getByLabelText('统一优先级') as HTMLInputElement).value).toBe('')
  await click(/^publish ·/)
  await click('核对 2 项')
  await click(commit)
  await screen.findByText(/已生效/)
  expect(net.previews()).toHaveLength(2)
  expect(net.runs()[0].priority).toBeUndefined()
  expect(net.runs()[0].minutes).toBe(30)
})

it.each([
  { roots: [43, 71] },
  { roots: [44] },
  { items: [{ ...root, key: successor.key }] },
  { items: [{ ...root, version: 4 }] },
  { items: [{ ...root, state: 'Success' }] },
  { items: [{ ...root, id: 44 }] },
  { items: [root, root] },
  { token: '' },
])('rejects a stale or ambiguous preview before showing any selection (%#)', async (change) => {
  const net = openRecovery()
  net.data['cascades/preview'] = { ...plan, ...change }
  await click(single)
  await screen.findByText(/起点与当前执行不符/)
  expect(screen.queryByText(review)).toBeNull()
  expect(net.runs()).toEqual([])
})

it.each(['blocked', 'context'])('does not infer reuse for an unavailable root (%s)', async (action) => {
  const net = openRecovery('Ready')
  net.data['cascades/preview'] = {
    ...net.preview,
    items: [{ ...net.item, action, dispatch_seq: 3, reason: 'Reconcile or cancel the existing dispatch first.' }],
  }
  await click(waiting)
  await screen.findByText(/请先核对或取消原派发/)
  expect(screen.queryByText(review)).toBeNull()
  expect(screen.queryByText(keep)).toBeNull()
  expect(net.runs()).toEqual([])
})

it('removes stale confirmations and never revives a late preview after navigating away', async () => {
  const net = openRecovery()
  await click(single)
  await click(review)
  net.update({ detail: { ...detail, priority: 9000 } })
  expect(screen.queryByText(commit)).toBeNull()
  expect(screen.queryByRole('dialog')).toBeNull()
  let resolve!: (reply: Response) => void
  net.handle.mockImplementationOnce(
    () =>
      new Promise((done) => {
        resolve = done
      }),
  )
  await click(single)
  const signal = net.handle.mock.calls.at(-1)![1].signal!
  net.update({ hidden: true })
  expect(signal.aborted).toBe(true)
  await act(async () => resolve(Response.json(plan)))
  expect(screen.queryByText(single)).toBeNull()
  expect(screen.queryByText('级联重跑')).toBeNull()
  expect(net.runs()).toEqual([])
})

it('retains the original receipt when a stop starts before the acknowledgement arrives', async () => {
  const net = openRecovery('Running')
  await click(single)
  await click(review)
  expect(screen.getByText(/确认中断前仍占用/)).toBeTruthy()
  let resolve!: (reply: Response) => void
  net.handle.mockImplementationOnce(
    () =>
      new Promise((done) => {
        resolve = done
      }),
  )
  await click(commit)
  net.update({ disabled: true, hidden: true })
  await act(async () =>
    resolve(Response.json({ status: 'waiting', source: observed.source, request_id: net.runs()[0].request_id })),
  )
  expect(screen.getByText(/等待原执行停止/)).toBeTruthy()
  await click('查看请求')
  expect(new URLSearchParams(location.hash.slice(1)).get('request')).toBe(net.runs()[0].request_id)
  expect(net.runs()).toHaveLength(1)
})
it('keeps an unknown receipt separate when the server reports a different run or request', async () => {
  const net = openRecovery()
  net.data['cascades/run'] = { status: 'applied', source: 'other', request_id: 'same-number', recovery: 'other-batch' }
  await click(single)
  await click(review)
  await click(commit)
  await screen.findByText(/未取得确认/)
  expect(screen.queryByText('总览查看批次')).toBeNull()
  expect(screen.queryByText(commit)).toBeNull()
  await click('查看请求')
  const route = new URLSearchParams(location.hash.slice(1))
  expect(route.get('kind')).toBe('cascade')
  expect(route.get('request')).toBe(net.runs()[0].request_id)
})

it('does not treat a withdrawn dispatch as an ordinary wait, even if the Worker was cleared', async () => {
  const net = openRecovery('Ready')
  net.data['cascades/preview'] = { ...net.preview, items: [{ ...net.item, dispatch_seq: 1 }] }
  await click(waiting)
  await screen.findByText(/起点与当前执行不符/)
  expect(screen.queryByText(review)).toBeNull()
  net.data['cascades/preview'] = { ...net.preview, items: [{ ...net.item, deadline: null }] }
  await click('重新预览本项')
  await screen.findByText('无限期')
  expect(check().disabled).toBe(true)
  await click(keep)
  expect(net.runs()).toEqual([])
})

it.each([{ dispatch_seq: 1 }, { assignments: [{ worker: 'market', dispatch_seq: 1 }] }])(
  'rejects a claimed wait if the execution still has a dispatch record (%#)',
  async (patch) => {
    const net = openRecovery('Ready')
    net.update({ run: { ...net.selected, ...patch } })
    await click(waiting)
    await screen.findByText(/起点与当前执行不符/)
    expect(net.runs()).toEqual([])
  },
)

it('requires the effective priority and dispatch sequence before retaining a wait', async () => {
  const net = openRecovery('WaitTime')
  for (const patch of [{ priority: undefined }, { dispatch_seq: undefined }]) {
    net.data['cascades/preview'] = { ...net.preview, items: [{ ...net.item, ...patch }] }
    await click(waiting)
    await screen.findByText(/起点与当前执行不符/)
    await click('关闭核对本项等待')
  }
  expect(net.runs()).toEqual([])
})

it('prevents a stopped attempt or a revoked origin from opening a new preview', async () => {
  const net = openRecovery()
  net.update({ run: { stop_pending: true } })
  expect((screen.getByRole('button', { name: single }) as HTMLButtonElement).disabled).toBe(true)
  net.update({ detail: { ...detail, can_recover: false } })
  expect(screen.queryByText(single)).toBeNull()
  expect(screen.queryByText('级联重跑')).toBeNull()
  expect(net.previews()).toEqual([])
})

it('requires a new preview after a rejection even if only a downstream path changed', async () => {
  const net = openRecovery()
  net.data['cascades/run'] = Response.json({ code: 'stale_recovery' }, { status: 409 })
  await click(single)
  await click(review)
  await click(commit)
  await screen.findByText(/请重新预览/)
  expect(screen.queryByText(commit)).toBeNull()
  const first = net.runs()[0]
  net.data['cascades/preview'] = { ...plan, token: 'fresh' }
  net.data['cascades/run'] = { status: 'refresh' }
  await click('重新预览本项')
  await click(review)
  await click(commit)
  await screen.findByText(/请检查中断结果/)
  expect(net.runs()[1].request_id).not.toBe(first.request_id)
  expect(net.runs()[1].token).toBe('fresh')
})
