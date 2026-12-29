import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { SessionContext } from '../../src/desk_client'
import { TaskGrid } from '../../src/grid/task_grid'
import { fridayKey, observed, profile, taskKey } from '../monitor_fixture'

const quote = {
  key: fridayKey,
  group: 'prices.A',
  version: 0,
  state: 'Success',
  parents: [],
  candidate_parents: [],
  evidence_parents: [],
  inputs: [],
}
const valuation = {
  ...quote,
  key: taskKey,
  state: 'Running',
  parents: [fridayKey],
  candidate_parents: [fridayKey],
  evidence_parents: [fridayKey],
}
const forecast = {
  key: { ...taskKey, as_of_date: '2026-02-10' },
  group: 'prices.A',
  seeder: taskKey,
  expected_at: null,
}
const currentLabel = 'valuation.A 2026-02-09 Running'
const previousLabel = 'quotes 2026-02-06 Success'
const planLabel = 'valuation.A 2026-02-10 待 Seed'

function loadGrid(grid = 'group') {
  const pending: { part: string; signal: AbortSignal; send: (response: Response) => void }[] = []
  vi.stubGlobal('fetch', (path: string, options: RequestInit) => {
    const part = new URL(path, 'http://desk').searchParams.get('part')!
    return new Promise<Response>((send) => pending.push({ part, signal: options.signal!, send }))
  })
  const route = {
    grid,
    source: observed.source,
    target: grid === 'group' ? quote.group : taskKey.task_instance_id,
    focus: taskKey.task_instance_id,
    dayKey: taskKey.as_of_date,
    center: taskKey.as_of_date,
    centerId: taskKey.task_instance_id,
  }
  const client = new QueryClient()
  const view = (props = {}, session = profile) => (
    <QueryClientProvider client={client}>
      <SessionContext.Provider value={session}>
        <TaskGrid route={{ ...route, ...props }} />
      </SessionContext.Provider>
    </QueryClientProvider>
  )
  const page = render(view())
  expect(pending.map((req) => req.part)).toEqual(['current', 'history', 'plan'])
  function send(index: number, body: object, status = 200) {
    pending[index].send(Response.json({ ...observed, items: [], ...body }, { status }))
  }
  return { pending, send, change: (props: object, session = profile) => page.rerender(view(props, session)) }
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it.each(['group', 'anchor'])('lets a user inspect a %s instance while history and plans load', async (grid) => {
  const { send } = loadGrid(grid)
  send(0, { items: [valuation], registered_total: 2 })
  const selected = await screen.findByRole('button', { name: currentLabel })
  expect(selected.getAttribute('aria-pressed')).toBe('true')
  expect(screen.getByRole('button', { name: '查看实例详情' })).toBeTruthy()
  expect(screen.getByText(/1\/2 实例/)).toBeTruthy()
  expect(screen.getByRole('status').textContent).toContain('历史、计划')
  send(1, { items: [quote] })
  await screen.findByRole('button', { name: previousLabel })
  expect(document.querySelector('[data-direction="upstream"]')).toBeTruthy()
  expect(screen.getByRole('status').textContent).toContain('计划')
  send(2, { forecasts: [forecast] })
  await screen.findByRole('button', { name: planLabel })
  expect(selected.getAttribute('aria-pressed')).toBe('true')
  expect(screen.queryByRole('status')).toBeNull()
  expect(screen.getByText(/2\/2 实例/)).toBeTruthy()
})

it('accepts plans first and preserves visible history when the current query fails', async () => {
  const { send } = loadGrid('anchor')
  send(2, { forecasts: [forecast] })
  await screen.findByRole('button', { name: planLabel })
  send(1, { items: [quote] })
  await screen.findByRole('button', { name: previousLabel })
  send(0, { code: 'scheduler_unreachable' }, 503)
  expect((await screen.findByRole('alert')).textContent).toContain('当前实例')
  expect(screen.getByRole('button', { name: previousLabel })).toBeTruthy()
  expect(screen.getByRole('button', { name: planLabel })).toBeTruthy()
})

it('keeps an authorized running valuation when the history store is temporarily unavailable', async () => {
  const { send } = loadGrid()
  send(0, { items: [valuation] })
  send(1, { code: 'unavailable' }, 503)
  send(2, { forecasts: [forecast] })
  expect((await screen.findByRole('alert')).textContent).toContain('历史')
  expect(screen.getByRole('button', { name: currentLabel })).toBeTruthy()
  expect(screen.getByRole('button', { name: planLabel })).toBeTruthy()
})

it('never mixes successful responses across a grant change without a Scheduler revision', async () => {
  const { send, pending } = loadGrid()
  send(0, { access_stamp: 'all', items: [valuation] })
  send(1, { access_stamp: 'all', items: [quote] })
  send(2, { access_stamp: 'all', forecasts: [forecast] })
  await screen.findByRole('button', { name: planLabel })
  fireEvent.click(screen.getByRole('button', { name: '刷新视图' }))
  await waitFor(() => expect(pending).toHaveLength(6))
  send(3, { access_stamp: 'nav', items: [valuation] })
  await waitFor(() => expect(screen.queryByRole('button', { name: previousLabel })).toBeNull())
  expect(screen.queryByRole('button', { name: planLabel })).toBeNull()
  expect(screen.getByRole('alert').textContent).toContain('权限')
  send(4, { access_stamp: 'nav' })
  send(5, { access_stamp: 'nav' })
  await screen.findByRole('button', { name: currentLabel })
  expect(screen.queryByRole('button', { name: previousLabel })).toBeNull()
  expect(screen.queryByRole('alert')).toBeNull()
})

it('keeps a slow forecast in progress across a periodic renewal of the same session', async () => {
  const { send, pending, change } = loadGrid()
  send(0, { items: [valuation] })
  send(1, { items: [quote] })
  await screen.findByRole('button', { name: currentLabel })
  change({}, { ...profile, rights: [...profile.rights], expires_at: profile.expires_at + 10 })
  expect(pending).toHaveLength(3)
  expect(pending[2].signal.aborted).toBe(false)
  send(2, { forecasts: [forecast] })
  await screen.findByRole('button', { name: planLabel })
})

it('does not combine revisions or leave a failed forecast in a refreshed view', async () => {
  const { send, pending } = loadGrid()
  send(0, { items: [valuation] })
  send(1, { items: [quote], revision: 22 })
  send(2, { forecasts: [forecast] })
  await screen.findByRole('button', { name: planLabel })
  expect((await screen.findByRole('alert')).textContent).toContain('历史')
  expect(screen.queryByRole('button', { name: previousLabel })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '刷新视图' }))
  await waitFor(() => expect(pending).toHaveLength(6))
  send(3, { items: [valuation] })
  send(4, { items: [quote] })
  send(5, { code: 'scheduler_unreachable' }, 503)
  await screen.findByRole('button', { name: previousLabel })
  await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('计划'))
  expect(screen.queryByRole('button', { name: planLabel })).toBeNull()
  expect(screen.getByRole('button', { name: currentLabel })).toBeTruthy()
})

it('cancels all three requests when the range changes and ignores late replies', async () => {
  const { send, pending, change } = loadGrid()
  change({ start: '2026-02-06', end: '2026-02-09' })
  await waitFor(() => expect(pending).toHaveLength(6))
  expect(pending.slice(0, 3).every((req) => req.signal.aborted)).toBe(true)
  send(3, { items: [valuation] })
  send(4, { items: [quote] })
  send(5, {})
  await screen.findByRole('button', { name: currentLabel })
  await act(async () => {
    send(0, {})
    send(1, {})
    send(2, { forecasts: [forecast] })
  })
  expect(screen.getByRole('button', { name: previousLabel })).toBeTruthy()
  expect(screen.queryByRole('button', { name: planLabel })).toBeNull()
})

it('lets a slow forecast finish before starting the next poll and swaps the whole grid together', async () => {
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
  const intervals = vi.spyOn(window, 'setInterval')
  const { pending, send } = loadGrid()
  send(0, { items: [valuation] })
  send(1, { items: [quote] })
  await screen.findByRole('button', { name: previousLabel })
  const tick = intervals.mock.calls.find(([, delay]) => delay === 4000)![0] as () => void
  act(() => tick())
  expect(pending).toHaveLength(3)
  expect(pending[2].signal.aborted).toBe(false)
  send(2, { forecasts: [forecast] })
  await screen.findByRole('button', { name: planLabel })
  act(() => tick())
  await waitFor(() => expect(pending).toHaveLength(6))
  send(3, { revision: 24, items: [{ ...valuation, state: 'Success' }] })
  send(4, { revision: 24, items: [quote] })
  expect((await screen.findByRole('status')).textContent).toContain('上次完整结果')
  expect(screen.getByRole('button', { name: currentLabel })).toBeTruthy()
  expect(screen.getByRole('button', { name: planLabel })).toBeTruthy()
  act(() => tick())
  expect(pending).toHaveLength(6)
  send(5, { revision: 24 })
  await screen.findByRole('button', { name: 'valuation.A 2026-02-09 Success' })
  expect(screen.queryByRole('button', { name: planLabel })).toBeNull()
})

it.each(['grants_changed', 'runtime_changed', 'new_source', 'range', 'denied'])(
  'holds the last complete view on transport failure but clears it on %s',
  async (reason) => {
    const { pending, send, change } = loadGrid()
    send(0, { items: [valuation] })
    send(1, { items: [quote] })
    send(2, { forecasts: [forecast] })
    await screen.findByRole('button', { name: planLabel })
    fireEvent.click(screen.getByRole('button', { name: '刷新视图' }))
    await waitFor(() => expect(pending).toHaveLength(6))
    send(3, { revision: 24 })
    send(4, { revision: 24 })
    send(5, { code: 'scheduler_unreachable' }, 503)
    expect((await screen.findByRole('alert')).textContent).toContain('上次完整结果')
    expect(screen.getByRole('button', { name: currentLabel })).toBeTruthy()
    expect(screen.getByRole('button', { name: previousLabel })).toBeTruthy()
    expect(screen.getByRole('button', { name: planLabel })).toBeTruthy()
    if (reason === 'range') change({ end: '2026-02-12' })
    else {
      fireEvent.click(screen.getByRole('button', { name: '刷新视图' }))
      await waitFor(() => expect(pending).toHaveLength(9))
      if (reason === 'new_source') send(6, { source: 'other' })
      else if (reason === 'denied') send(6, {}, 403)
      else send(6, { code: reason }, reason === 'grants_changed' ? 403 : 409)
    }
    await waitFor(() => expect(screen.queryByRole('button', { name: planLabel })).toBeNull())
    expect(screen.queryByRole('button', { name: currentLabel })).toBeNull()
    expect(screen.queryByRole('button', { name: previousLabel })).toBeNull()
  },
)
