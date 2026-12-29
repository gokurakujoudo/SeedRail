import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { DeskAccess } from '../src/desk_access'
import { sendRequest, SessionContext } from '../src/desk_client'
import { RequestList } from '../src/request_table'
import { fridayKey, makeNetwork, observed, profile, taskKey, taskRow, initialRun } from './monitor_fixture'
import { ControlPanel } from '../src/execution_panel'
import type { TaskRecord, ExecutionFact } from '../src/task_records'

const source = observed.source
const key = taskKey
const request_id = 'restore-42'
const day = key.as_of_date
const selected = { request_id, key, start: day, end: day, items: [{ id: 42 }] }
const decision = { request_id, source, status: 'applied', items: [{ id: 42, key, execution_id: 63 }] }
const control = { request_id, key, action: 'cancel', expected_source: source }
const stopped = { request_id, key, source, action: 'cancel', status: 'stopping', execution_id: 42 }

function scenario() {
  const { handle } = makeNetwork()
  const access = new DeskAccess(7)
  access.observe('instances', undefined, observed)
  return { handle, access, user: { ...profile, access } }
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it.each([
  { status: 'applied' },
  { ...decision, status: 'accepted' },
  { ...decision, request_id: 'other' },
  { ...decision, source: undefined },
  { ...decision, source: 'another' },
  { ...decision, request_id: undefined },
  { ...decision, items: undefined },
  { ...decision, items: [null] },
  { ...decision, items: [] },
  { ...decision, items: [{ id: 42 }] },
  { ...decision, items: [{ id: 43, key }] },
  { ...decision, items: [{ id: 42, key: fridayKey }] },
  { ...decision, items: [...decision.items, ...decision.items] },
])('keeps the original single recovery pending after a malformed reply %j', async (input) => {
  const { handle, user, access } = scenario()
  handle.mockResolvedValueOnce(Response.json(input))
  await expect(sendRequest('cascades/run', user, selected)).rejects.toThrow('回执与原请求不符')
  expect(access.snapshot().uncertain).toEqual([{ kind: 'cascade', source, id: request_id }])
  expect(access.awaiting(key)).toBe(request_id)
  await expect(sendRequest('operations', user, { ...control, request_id: 'next' })).rejects.toThrow('同一实例')
  expect(handle).toHaveBeenCalledTimes(1)
})

it.each(['waiting', 'applied', 'refresh'])(
  'accepts %s for the original selection even with a new execution ID',
  (status) => {
    const { access } = scenario()
    access.track('cascades/run', selected)
    access.received(request_id, { ...decision, status })
    expect(access.awaiting(key)).toBeUndefined()
  },
)

it('requires the original execution set for a batch, including other business days', () => {
  const { access } = scenario()
  access.track('cascades/run', { ...selected, start: fridayKey.as_of_date, items: [{ id: 41 }, { id: 42 }] })
  expect(() => access.received(request_id, { ...decision, items: [...decision.items, ...decision.items] })).toThrow()
  expect(access.snapshot().uncertain).toHaveLength(1)
  access.finish(request_id, { ...decision, kind: 'cascade' })
  expect(access.snapshot().uncertain).toHaveLength(1)
  access.finish(request_id, { ...decision, kind: 'cascade', items: [...decision.items, { id: 41, key: fridayKey }] })
  expect(access.snapshot().uncertain).toHaveLength(0)
})

it.each([
  null,
  { status: 'accepted' },
  { ...stopped, status: 'applied' },
  { ...stopped, status: 'stop_resolved' },
  { ...stopped, request_id: undefined },
  { ...stopped, source: undefined },
  { ...stopped, action: 'pause' },
  { ...stopped, key: undefined },
  { ...stopped, execution_id: 43 },
  { ...stopped, execution_id: null },
  { status: 'pending_lookup', request_id: 'different' },
  { status: 'confirmation_required', request_id, source: 'different' },
  { status: 'rejected', request_id },
])('prevents a second stop after an unrelated operation receipt %j', async (input) => {
  const { handle, user, access } = scenario()
  handle.mockResolvedValueOnce(Response.json(input))
  await expect(sendRequest('operations', user, { ...control, guarded_binding: { execution_id: 42 } })).rejects.toThrow(
    '回执与原请求不符',
  )
  expect(access.awaiting(key)).toBe(request_id)
  expect(access.snapshot().uncertain).toHaveLength(1)
  for (const patch of [
    { kind: 'cascade' },
    { status: 'unknown' },
    { key: fridayKey },
    { request_id: 'other' },
    { execution_id: 41 },
    { action: 'skip' },
  ]) {
    access.finish(request_id, { ...stopped, kind: 'operation', ...patch })
    expect(access.awaiting(key)).toBe(request_id)
  }
  access.finish(request_id, { ...stopped, status: 'stop_resolved', kind: 'operation' })
  expect(access.awaiting(key)).toBeUndefined()
})

it.each([
  { request_id, status: 'pending_lookup' },
  { request_id, status: 'confirmation_required' },
  { request_id, status: 'rejected', reason: 'operation_conflict' },
  { ...stopped, status: 'rejected', reason: 'already ended', execution_id: null },
  { ...stopped, status: 'accepted', execution_id: 43 },
])('honors Management decisions and concurrent retry cancellation %j', async (result) => {
  const { handle, user, access } = scenario()
  handle.mockResolvedValueOnce(Response.json(result))
  await expect(sendRequest('operations', user, control)).resolves.toEqual(result)
  expect(access.awaiting(key)).toBe(result.status === 'pending_lookup' ? request_id : undefined)
})

it.each([41, 42])('checks the selected original execution in a lost receipt lookup, got %d', async (id) => {
  const { handle, user, access } = scenario()
  access.track('cascades/run', selected)
  access.suspend()
  access.verified(false)
  const row = {
    ...decision,
    kind: 'cascade',
    action: 'cascade',
    key,
    at: observed.observed_at,
    items: [{ id, key, execution_id: 63 }],
  }
  handle.mockResolvedValueOnce(Response.json({ items: [row], total: 1 }))
  render(
    <SessionContext.Provider value={user}>
      <QueryClientProvider client={new QueryClient()}>
        <RequestList route={{ request: request_id, kind: 'cascade' }} />
      </QueryClientProvider>
    </SessionContext.Provider>,
  )
  if (id === 41) {
    await screen.findByText(/尚未核实原运行库的回执/)
    expect(screen.queryByRole('button', { name: key.task_instance_id + ' · ' + request_id })).toBeNull()
    expect(access.awaiting(key)).toBe(request_id)
  } else {
    await waitFor(() => expect(access.awaiting(key)).toBeUndefined())
    expect(screen.getByRole('button', { name: key.task_instance_id + ' · ' + request_id })).toBeTruthy()
    expect(screen.getByText('原执行 ID 42 · 生效执行 ID 63')).toBeTruthy()
  }
  expect(handle).toHaveBeenCalledTimes(1)
})

it('shows the version and state returned for a rejected request without inventing an execution', async () => {
  const { data } = makeNetwork()
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  data.control = {
    status: 'rejected',
    execution_id: null,
    version: 4,
    state: 'Failure',
    reason: 'Refresh the instance.',
  }
  const task = { ...taskRow, actions: ['cancel'] } as unknown as TaskRecord
  render(
    <SessionContext.Provider value={profile}>
      <QueryClientProvider client={new QueryClient()}>
        <ControlPanel
          task={task}
          target={initialRun as unknown as ExecutionFact}
          hidden={false}
          disabled={false}
          stopping={false}
          select={vi.fn()}
        />
      </QueryClientProvider>
    </SessionContext.Provider>,
  )
  fireEvent.click(screen.getByRole('button', { name: '取消执行' }))
  fireEvent.click(screen.getByRole('button', { name: '确认取消执行' }))
  await screen.findByText('未执行，服务核对时为 v4 · Failure')
  expect(screen.getByText('Refresh the instance.')).toBeTruthy()
  expect(screen.queryByText('查看本次执行')).toBeNull()
})
