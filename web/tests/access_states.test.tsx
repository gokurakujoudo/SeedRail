import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { DeskAccess } from '../src/desk_access'
import { SessionContext, sendRequest, useSnapshot } from '../src/desk_client'
import { ExecutionLog } from '../src/execution_log'
import { RequestList } from '../src/request_table'
import { makeNetwork, observed, profile, receipt } from './monitor_fixture'

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

function Watch() {
  const { data } = useSnapshot<{ source: string }>('workers', undefined, 50)
  return <small>{data?.source}</small>
}

it('stops the resource timer after a denial even without the signed workspace', async () => {
  vi.useFakeTimers()
  const net = makeNetwork()
  net.data.workers = Response.json({}, { status: 403 })
  const client = new QueryClient()
  render(
    <SessionContext.Provider value={profile}>
      <QueryClientProvider client={client}>
        <Watch />
      </QueryClientProvider>
    </SessionContext.Provider>,
  )
  await act(() => vi.advanceTimersByTimeAsync(600))
  expect(net.handle).toHaveBeenCalledTimes(1)
  expect(client.getQueryCache().getAll()[0].state.status).toBe('error')
})

it('verifies both cancellation signals after a late response body', async () => {
  const net = makeNetwork()
  const access = new DeskAccess(1)
  const user = { ...profile, lifetime: access.signal, access }
  const current = new AbortController()
  net.handle.mockImplementationOnce(async () => {
    current.abort()
    return Response.json({ code: 'grants_changed' }, { status: 403 })
  })
  await expect(sendRequest('workers', user, undefined, current.signal)).rejects.toMatchObject({ name: 'AbortError' })
  expect(access.signal.aborted).toBe(false)
  expect(access.snapshot().refused).toEqual({})
})

it('keeps only the original request number and its source through a lost backfill acknowledgement', async () => {
  const net = makeNetwork()
  const access = new DeskAccess(2)
  access.page = 'seeders'
  const user = { ...profile, lifetime: access.signal, access }
  net.data.seeders = observed
  await sendRequest('seeders', user)
  const path = 'seeders/history'
  net.data[path] = new Error('service unavailable')
  await expect(sendRequest(path, user, { request_id: 'preview' })).rejects.toThrow()
  expect(access.snapshot().offline).toBeUndefined()
  await expect(sendRequest(path, user, { request_id: 'confirm', confirmation: 'private' })).rejects.toThrow()
  expect(access.snapshot().offline).toBeDefined()
  await expect(sendRequest(path, user, { request_id: 'confirm', confirmation: 'private' })).rejects.toThrow(/重新核对/)
  await expect(sendRequest(path, user, { request_id: 'other', confirmation: 'private' })).rejects.toThrow(/重新核对/)
  expect(net.handle.mock.calls.filter(([url]) => url === '/v1/' + path)).toHaveLength(2)
  access.verified(false)
  access.page = 'requests'
  expect(user.lifetime.aborted).toBe(true)
  expect(access.snapshot().uncertain).toEqual([{ id: 'confirm', kind: 'seed', source: observed.source }])
  access.finish('confirm', { kind: 'seed', source: 'another-runtime' })
  access.finish('confirm', { kind: 'operation', source: observed.source })
  expect(access.snapshot().uncertain).toHaveLength(1)
  access.finish('confirm', { kind: 'seed', source: observed.source })
  expect(access.snapshot().uncertain).toEqual([])
})

it('does not let a late read refusal block another active page or an unrelated credential action', async () => {
  const net = makeNetwork()
  const access = new DeskAccess(3)
  access.page = 'config'
  const user = { ...profile, lifetime: access.signal, access }
  net.handle.mockImplementationOnce(async () => {
    access.page = 'workers'
    return Response.json({ code: 'permission_denied' }, { status: 403 })
  })
  await expect(sendRequest('config/read', user, {})).rejects.toMatchObject({ status: 403 })
  expect(access.snapshot().refused.config).toBeTruthy()
  expect(access.snapshot().refused.workers).toBeUndefined()
  expect(user.lifetime.aborted).toBe(false)
  net.data.accounts = Response.json({ code: 'protected_account' }, { status: 403 })
  await expect(sendRequest('accounts', user, { action: 'reset' })).rejects.toMatchObject({ status: 403 })
  expect(Object.keys(access.snapshot().refused)).toEqual(['config'])
})

it.each([
  ['stream_unavailable', 404, 1],
  ['worker_record_missing', 404, 1],
  ['awaiting_worker_record', 409, 2],
  ['worker_offline', 503, 2],
] as const)('respects the log polling policy for %s', async (code, status, attempts) => {
  vi.useFakeTimers()
  const net = makeNetwork()
  net.data['executions/1/logs'] = Response.json({ code }, { status })
  render(
    <SessionContext.Provider value={profile}>
      <ExecutionLog id={1} source={observed.source} />
    </SessionContext.Provider>,
  )
  await act(() => vi.advanceTimersByTimeAsync(0))
  await act(() => vi.advanceTimersByTimeAsync(3100))
  expect(net.handle).toHaveBeenCalledTimes(attempts)
})

it.each(['missing', 'other', 'same', 'partial'])('checks the source of a lost acknowledgement (%s)', async (mode) => {
  const net = makeNetwork()
  const access = new DeskAccess(4)
  access.observe('seeders', undefined, observed)
  access.track('seeders/history', { request_id: 'retry', confirmation: 'held' })
  access.suspend()
  access.verified(false)
  const row = { ...receipt, at: observed.observed_at, kind: 'seed', source: mode === 'other' ? 'alt' : observed.source }
  const items = mode === 'missing' ? [] : [row]
  net.data.operations = { items, total: items.length, partial: mode === 'partial' }
  const client = new QueryClient()
  render(
    <SessionContext.Provider value={{ ...profile, access }}>
      <QueryClientProvider client={client}>
        <RequestList route={{ request: 'retry', kind: 'seed' }} />
      </QueryClientProvider>
    </SessionContext.Provider>,
  )
  if (mode === 'same') {
    const result = await screen.findByRole('button', { name: 'valuation.A · retry' })
    expect(result.getAttribute('aria-expanded')).toBe('true')
    expect(access.snapshot().uncertain).toEqual([])
  } else {
    await screen.findByText(/尚未核实原运行库的回执/)
    expect(screen.queryByText('尚未提交请求')).toBeNull()
    expect(screen.queryByRole('button', { name: 'valuation.A · retry' })).toBeNull()
    expect(access.snapshot().uncertain).toHaveLength(1)
  }
  expect(net.handle).toHaveBeenCalledTimes(1)
})

it('keeps the configuration draft mounted when only the catalog is unavailable', async () => {
  const access = new DeskAccess(5)
  const network = makeNetwork()
  const verify = vi.fn()
  window.addEventListener('verify-session', verify)
  const user = { ...profile, access, lifetime: access.signal }
  try {
    network.data['config/status'] = Response.json({}, { status: 503 })
    await expect(sendRequest('config/status', user, {})).rejects.toMatchObject({ status: 503 })
    expect(verify).not.toHaveBeenCalled()
    access.verified(false)
    expect(access.snapshot().offline).toBeDefined()
    expect(user.lifetime.aborted).toBe(false)
    access.verified(true)
    expect(user.lifetime.aborted).toBe(true)
  } finally {
    window.removeEventListener('verify-session', verify)
  }
})
