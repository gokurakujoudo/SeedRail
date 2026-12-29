import { afterEach, expect, it, vi } from 'vitest'
import { sendRequest } from '../src/desk_client'
import { DeskAccess } from '../src/desk_access'
import { makeNetwork, observed, taskKey, fridayKey, profile } from './monitor_fixture'
import { currentAttempt } from '../src/execution_target'
import type { TaskRecord, ExecutionFact } from '../src/task_records'

afterEach(() => vi.unstubAllGlobals())

it('does not use a permitted old attempt as evidence for a newly hidden instance', () => {
  const run = {
    execution_id: 41,
    state: 'Failure',
    version: 3,
    instance_state: null,
    finished_at: observed.observed_at,
  } as ExecutionFact
  const task = { latest_id: 41, state: 'Failure', version: 3, active_id: null } as TaskRecord
  expect(currentAttempt(task, [run])).toBeUndefined()
  expect(currentAttempt(task, [{ ...run, instance_state: 'Failure' }])?.execution_id).toBe(41)
  expect(currentAttempt(task, [{ ...run, instance_state: 'Ready' }])).toBeUndefined()
})

it.each([{ request_id: 'other' }, { source: 'alt' }, { key: fridayKey }])(
  'retains the original target on mismatched acknowledgement %j',
  async (reply) => {
    const net = makeNetwork()
    const access = new DeskAccess(7)
    const user = { ...profile, access }
    access.observe('instances', undefined, observed)
    net.data.control = {
      ...observed,
      request_id: 'attempt',
      key: taskKey,
      action: 'cancel',
      execution_id: 42,
      status: 'accepted',
      ...reply,
    }
    const body = { request_id: 'attempt', key: taskKey, action: 'cancel' }
    await expect(sendRequest('operations', user, body)).rejects.toThrow('回执与原请求不符')
    expect(access.snapshot().uncertain).toEqual([{ kind: 'operation', id: 'attempt', source: observed.source }])
    expect(access.awaiting(taskKey)).toBe('attempt')
    await expect(sendRequest('operations', user, { ...body, request_id: 'next' })).rejects.toThrow('同一实例')
    expect(net.handle).toHaveBeenCalledTimes(1)
    const row = { ...body, source: observed.source, kind: 'operation', execution_id: 42 }
    access.finish('attempt', { ...row, status: 'pending_lookup' })
    expect(access.awaiting(taskKey)).toBe('attempt')
    access.finish('attempt', { ...row, status: 'accepted' })
    expect(access.awaiting(taskKey)).toBeUndefined()
    expect(access.snapshot().uncertain).toHaveLength(0)
  },
)

it('locks the selected day only for a single matching root', () => {
  const access = new DeskAccess(8)
  access.observe('instances', undefined, observed)
  const day = taskKey.as_of_date
  const request = { key: taskKey, start: day, end: day, items: [{ id: 42 }] }
  for (const other of [{ end: '2026-02-10' }, { start: '2026-02-06' }, { items: [{}, {}] }]) {
    access.track('cascades/run', { ...request, ...other, request_id: 'batch' })
    expect(access.awaiting(taskKey)).toBeUndefined()
    access.finish('batch')
  }
  access.track('cascades/run', { ...request, request_id: 'one' })
  expect(access.awaiting(taskKey)).toBe('one')
  expect(access.awaiting({ ...taskKey, as_of_date: '2026-02-10' })).toBeUndefined()
  expect(access.awaiting(fridayKey)).toBeUndefined()
  expect(() => access.track('operations', { key: taskKey, request_id: 'other' })).toThrow('同一实例')
  access.received('one', {
    source: observed.source,
    status: 'waiting',
    request_id: 'one',
    items: [{ id: 42, key: taskKey }],
  })
  expect(access.awaiting(taskKey)).toBeUndefined()
})
