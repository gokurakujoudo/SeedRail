import React from 'react'
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { makeNetwork, profile } from './monitor_fixture'
import { useSessionBinding } from '../src/session_binding'
import { AccountSwitcher } from '../src/account_switcher'
import { SessionContext } from '../src/desk_client'

const bob = { ...profile, principal: 'Bob', tab: 'bob-tab', channel: 'bob-team', csrf: 'bob-write' }
let network: ReturnType<typeof makeNetwork>
const currentTab = () => sessionStorage.getItem('seedrail.document')
const verify = () => fireEvent(window, new Event('verify-session'))

function holdReply() {
  let deliver!: (response: Response) => void
  const pending = new Promise<Response>((resolve) => {
    deliver = resolve
  })
  network.handle.mockImplementationOnce(() => pending)
  return async (reply: Response) => {
    await act(async () => {
      deliver(reply)
      await pending
    })
  }
}

async function restoreDesk() {
  const hook = renderHook(useSessionBinding)
  await waitFor(() => expect(hook.result.current.session?.tab).toBe(profile.tab))
  return hook
}

beforeEach(() => {
  network = makeNetwork()
  history.replaceState({}, '', '/#page=workers')
  vi.stubGlobal('BroadcastChannel', undefined)
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it.each([{ csrf: 'expired' }, { tab: 'next-document' }, { channel: 'other' }, { principal: 'Bob' }, { expires_at: 0 }])(
  'locks an active desk when a session proof changes: %j',
  async (changes) => {
    const { result } = await restoreDesk()
    const original = result.current.session!.lifetime
    network.data.session = { ...profile, ...changes }
    verify()
    await waitFor(() => expect(result.current.session).toBeNull())
    expect(currentTab()).toBe('locked')
    expect(original!.aborted).toBe(true)
    expect(location.hash).toBe('')
  },
)

it('drops an unrelated restored route and checks grants only after the document becomes visible', async () => {
  history.replaceState({ scope: bob.channel }, '', '/#page=new&preview=bob-only')
  const { result } = await restoreDesk()
  expect(location.hash).toBe('')
  network.handle.mockClear()
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
  fireEvent(document, new Event('visibilitychange'))
  fireEvent(window, new PageTransitionEvent('pageshow', { persisted: false }))
  fireEvent.keyDown(window, { key: 'Enter' })
  verify()
  expect(network.handle).not.toHaveBeenCalled()
  hidden.mockReturnValue(false)
  network.data.session = { ...profile, folders: { london: ['task_view'] }, rights: [] }
  fireEvent(document, new Event('visibilitychange'))
  await waitFor(() => expect(result.current.session?.folders?.london).toEqual(['task_view']))
  expect(document.documentElement.hasAttribute('data-checking-session')).toBe(false)
  expect(result.current.session!.rights).toEqual([])
})

it('covers a history traversal until a logout is checked without cross-tab notifications', async () => {
  const { result } = await restoreDesk()
  const complete = holdReply()
  fireEvent(window, new PopStateEvent('popstate', { state: history.state }))
  expect(document.documentElement.hasAttribute('data-checking-session')).toBe(true)
  await complete(Response.json({ code: 'login_required' }, { status: 401 }))
  await waitFor(() => expect(result.current.session).toBeNull())
  expect(location.hash).toBe('')
  expect(document.documentElement.hasAttribute('data-checking-session')).toBe(false)
})

it('discards an earlier grant refresh and an earlier rejected refresh after a new verification', async () => {
  const { result } = await restoreDesk()
  for (const delayed of [Response.json(bob), Response.json({}, { status: 403 })]) {
    const complete = holdReply()
    verify()
    const previous = result.current.session
    verify()
    await waitFor(() => expect(result.current.session).not.toBe(previous))
    await complete(delayed)
    expect(result.current.session?.principal).toBe('Alice')
    expect(currentTab()).toBe(profile.tab)
  }
})

it('ignores a restoration from a tab that was closed before Management replied', async () => {
  for (const response of [Response.json(profile), Response.json({}, { status: 401 })]) {
    const complete = holdReply()
    const { unmount } = renderHook(useSessionBinding)
    unmount()
    await complete(response)
    expect(currentTab()).toBeNull()
  }
})

it('never lets a switch response outlive the source tab', async () => {
  network.data['session/bind'] = { accounts: ['Alice', 'Bob'] }
  for (const status of [200, 401]) {
    sessionStorage.clear()
    const { result, unmount } = renderHook(useSessionBinding)
    await waitFor(() => expect(result.current.accounts).toEqual(['Alice', 'Bob']))
    const complete = holdReply()
    const login = result.current.authenticateAccount({ principal: 'Bob', password: 'correct' }).catch(() => 'denied')
    unmount()
    await complete(Response.json(bob, { status }))
    await login
    expect(currentTab()).toBe('locked')
  }
})

it('does not put an old logout failure on the next operator’s desk', async () => {
  const { result } = await restoreDesk()
  const complete = holdReply()
  act(() => result.current.leaveDesk())
  network.data['session/login'] = bob
  await act(() => result.current.authenticateAccount({ principal: 'Bob', password: 'correct' }))
  await complete(Response.json({}, { status: 503 }))
  expect(result.current.logoutWarning).toBe(false)
  expect(result.current.session?.principal).toBe('Bob')
})

it('keeps the current desk while an account switch is being verified', async () => {
  const { result } = await restoreDesk()
  const complete = holdReply()
  network.handle.mockClear()
  const login = result.current.authenticateAccount({ principal: 'Bob', password: 'correct' })
  verify()
  expect(network.handle.mock.calls.map(([path]) => path)).toEqual(['/v1/session/login'])
  expect(result.current.session?.principal).toBe('Alice')
  await complete(Response.json(bob))
  await login
  await waitFor(() => expect(result.current.session?.principal).toBe('Bob'))
})

it.each([true, false])('rechecks a delayed duplicate whose shared idle timer was extended: %s', async (extended) => {
  sessionStorage.setItem('seedrail.document', profile.tab)
  network.data['session/bind'] = { ...profile, expires_at: Date.now() / 1000 - 1 }
  network.data.session = extended ? profile : Response.json({ code: 'session_expired' }, { status: 401 })
  const { result } = renderHook(useSessionBinding)
  await waitFor(() => expect(result.current.session).not.toBeUndefined())
  expect(result.current.session?.expires_at).toBe(extended ? profile.expires_at : undefined)
  expect(currentTab()).toBe(extended ? profile.tab : 'locked')
  expect(location.hash).toBe(extended ? '#page=workers' : '')
})

function watchNotifications() {
  let broadcast!: (event: string) => void
  vi.stubGlobal(
    'BroadcastChannel',
    class {
      onmessage?: (e: { data: string }) => void
      constructor() {
        broadcast = (data) => this.onmessage?.({ data })
      }
      close() {}
    },
  )
  return (name: string) => broadcast(name)
}

it('checks a restored copy again after a password change in its original tab', async () => {
  const broadcast = watchNotifications()
  sessionStorage.setItem('seedrail.document', profile.tab)
  const complete = holdReply()
  const { result } = renderHook(useSessionBinding)
  network.data.session = Response.json({ code: 'login_required' }, { status: 401 })
  broadcast('session')
  await complete(Response.json({ ...profile, tab: 'copy' }))
  await waitFor(() => expect(result.current.session).toBeNull())
  expect(currentTab()).toBe('locked')
  expect(location.hash).toBe('')
})

it.each(['session', 'accounts'])('rechecks a pending switch when another tab announces %s', async (event) => {
  const broadcast = watchNotifications()
  const { result } = await restoreDesk()
  const complete = holdReply()
  const login = result.current.authenticateAccount({ principal: 'Bob', password: 'correct' })
  const revoked = event === 'session'
  network.data.session = revoked ? Response.json({ code: 'login_required' }, { status: 401 }) : { ...bob, rights: [] }
  broadcast(event)
  await complete(Response.json(bob))
  await login
  expect(result.current.session?.rights).toEqual(revoked ? undefined : [])
  expect(currentTab()).toBe(revoked ? 'locked' : bob.tab)
  const proof = network.handle.mock.calls.find(([path]) => path === '/v1/session')
  expect(proof?.[1].headers).toMatchObject({ 'X-SeedRail-Tab': bob.tab, 'X-SeedRail-CSRF': bob.csrf })
})

it('allows cancelling a switch only outside the password verification request', async () => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  const dismiss = vi.fn()
  let done!: () => void
  const authenticating = new Promise<void>((resolve) => {
    done = resolve
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  network.data['session/accounts'] = Response.json({ code: 'service_down' }, { status: 503 })
  render(
    <QueryClientProvider client={client}>
      <SessionContext.Provider value={profile}>
        <AccountSwitcher authenticateAccount={() => authenticating} dismissMenu={dismiss} />
      </SessionContext.Provider>
    </QueryClientProvider>,
  )
  await screen.findByRole('alert')
  fireEvent.click(screen.getByRole('button', { name: '添加账号' }))
  const dialog = screen.getByRole('dialog')
  const cancel = () => fireEvent(dialog, new Event('cancel', { cancelable: true }))
  cancel()
  expect(dismiss).toHaveBeenCalledTimes(1)
  fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'Bob' } })
  fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'correct' } })
  fireEvent.click(screen.getByRole('button', { name: '登录并切换' }))
  expect(cancel()).toBe(false)
  expect(dismiss).toHaveBeenCalledTimes(1)
  await act(async () => {
    done()
    await authenticating
  })
  cancel()
  expect(dismiss).toHaveBeenCalledTimes(2)
})
