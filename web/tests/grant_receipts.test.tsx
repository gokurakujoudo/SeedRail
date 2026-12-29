import React from 'react'
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { AccessNotice } from '../src/access_notice'
import { sendRequest } from '../src/desk_client'
import { useSessionBinding } from '../src/session_binding'
import { click, commit, openRecovery, review, single } from './cascade_fixture'
import { makeNetwork, observed, profile, taskKey } from './monitor_fixture'

const control = { request_id: 'private-123', key: taskKey, action: 'cancel', expected_source: observed.source }
const warning = /权限变化前有请求可能已受理/
const denied = () => Response.json({ code: 'grants_changed' }, { status: 403 })

afterEach(() => {
  cleanup()
  sessionStorage.clear()
  history.replaceState(null, '', '/')
  vi.unstubAllGlobals()
})

async function prepare() {
  vi.stubGlobal('BroadcastChannel', undefined)
  const net = makeNetwork()
  const { result } = renderHook(useSessionBinding)
  await waitFor(() => expect(result.current.session?.principal).toBe(profile.principal))
  const owner = result.current.session!
  owner.access!.page = 'tasks'
  owner.access!.observe('instances', undefined, observed)
  net.data.control = denied()
  const submit = () =>
    act(async () => {
      await expect(sendRequest('operations', owner, control)).rejects.toMatchObject({ code: 'grants_changed' })
    })
  return { ...net, result, owner, submit }
}

it('keeps the original request pending when a late grant denial is followed by the same grants', async () => {
  const { owner, submit, result, handle } = await prepare()
  await submit()
  await waitFor(() => expect(result.current.session).not.toBe(owner))
  const access = result.current.session!.access!
  expect(access).toBe(owner.access)
  expect(access.snapshot().offline).toBeUndefined()
  expect(access.snapshot().refused).toEqual({})
  expect(access.awaiting(taskKey)).toBe(control.request_id)
  expect(access.snapshot().uncertain).toEqual([{ id: control.request_id, kind: 'operation', source: observed.source }])
  await expect(sendRequest('operations', result.current.session!, { ...control, request_id: 'new' })).rejects.toThrow(
    /待核实/,
  )
  expect(handle.mock.calls.filter(([path]) => path === '/v1/operations')).toHaveLength(1)
})

it('still clears a request refused before acceptance', async () => {
  const { owner, result, data } = await prepare()
  data.control = Response.json({ code: 'permission_denied' }, { status: 403 })
  await act(async () => {
    await expect(sendRequest('operations', owner, control)).rejects.toMatchObject({ code: 'permission_denied' })
  })
  await waitFor(() => expect(result.current.session).not.toBe(owner))
  expect(owner.access!.awaiting(taskKey)).toBeUndefined()
  expect(owner.access!.snapshot().uncertain).toEqual([])
})

it('preserves only the warning if verification overtakes an outstanding submission', async () => {
  const { owner, result, handle, data } = await prepare()
  let resolve!: (value: Response) => void
  const reply = new Promise<Response>((done) => {
    resolve = done
  })
  handle.mockImplementationOnce(() => reply)
  const submission = sendRequest('operations', owner, control)
  data.session = { ...profile, rights: ['task_view'] }
  fireEvent(window, new Event('verify-session'))
  await waitFor(() => expect(owner.lifetime?.aborted).toBe(true))
  resolve(denied())
  await expect(submission).rejects.toMatchObject({ name: 'AbortError' })
  const access = result.current.session!.access!
  render(<AccessNotice access={access} page="requests" />)
  expect(screen.getByText(warning)).toBeTruthy()
  expect(access.snapshot().uncertain).toEqual([])
})

it.each([{ rights: [] }, { folders: { restricted: ['view'] } }])(
  'carries only a generic check notice across a verified permission change %j',
  async (change) => {
    const { owner, submit, result, data, handle } = await prepare()
    data.session = { ...profile, ...change }
    history.replaceState(null, '', '#page=tasks&request=private-123')
    await submit()
    await waitFor(() => expect(owner.lifetime?.aborted).toBe(true))
    const session = result.current.session!
    const access = session.access!
    expect(access).not.toBe(owner.access)
    expect(access.awaiting(taskKey)).toBeUndefined()
    expect(access.snapshot().uncertain).toEqual([])
    expect(location.hash).toBe('')
    const view = render(<AccessNotice access={access} page="tasks" />)
    expect(screen.getByText(warning)).toBeTruthy()
    expect(document.body.textContent).not.toMatch(/private-123|valuation\.A|run-a/)
    expect(JSON.stringify(sessionStorage)).not.toMatch(/private-123|valuation\.A|run-a/)
    await expect(sendRequest('operations', session, { ...control, request_id: 'new' })).rejects.toThrow(/核对/)
    expect(handle.mock.calls.filter(([path]) => path === '/v1/operations')).toHaveLength(1)
    view.rerender(<AccessNotice access={access} page="requests" />)
    fireEvent.click(screen.getByRole('button', { name: '我已核对' }))
    view.rerender(<AccessNotice access={access} page="tasks" />)
    expect(screen.queryByText(warning)).toBeNull()
  },
)

it('waits through an offline check before deciding whether a pending number is still visible', async () => {
  const { owner, submit, result, data } = await prepare()
  data.session = new Error('offline')
  await submit()
  await waitFor(() => expect(owner.access!.snapshot().offline).toBeDefined())
  const view = render(<AccessNotice access={owner.access} page="requests" />)
  expect(document.body.textContent).not.toContain(control.request_id)
  data.session = { ...profile, rights: [] }
  fireEvent(window, new Event('online'))
  await waitFor(() => expect(owner.lifetime?.aborted).toBe(true))
  view.rerender(<AccessNotice access={result.current.session!.access} page="requests" />)
  expect(screen.getByText(warning)).toBeTruthy()
  expect(document.body.textContent).not.toContain(control.request_id)
})

it.each(['principal', 'channel', 'tab', 'csrf'])('clears all pending data after a different %s', async (field) => {
  const { result, submit, data } = await prepare()
  data.session = { ...profile, [field]: 'other', rights: [] }
  await submit()
  await waitFor(() => expect(result.current.session).toBeNull())
  data['session/login'] = { ...profile, principal: 'Bob', tab: 'other' }
  await act(async () => {
    await result.current.authenticateAccount({})
  })
  expect(result.current.session!.principal).toBe('Bob')
  const access = result.current.session!.access!
  render(<AccessNotice access={access} page="requests" />)
  expect(screen.queryByText(warning)).toBeNull()
  expect(access.snapshot().uncertain).toEqual([])
})

it('does not offer to preview again after a possibly committed recovery', async () => {
  const net = openRecovery()
  net.data['cascades/run'] = denied()
  await click(single)
  await click(review)
  await click(commit)
  expect(await screen.findByText(/未取得确认，请先核对原请求/)).toBeTruthy()
  expect(screen.queryByText('重新预览本项')).toBeNull()
  expect(screen.queryByText(commit)).toBeNull()
  expect(net.runs()).toHaveLength(1)
})
