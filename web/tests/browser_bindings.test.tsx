import React from 'react'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { makeNetwork, profile } from './monitor_fixture'
import { SessionGate } from '../src/session_gate'
import { sendRequest } from '../src/desk_client'

let net: ReturnType<typeof makeNetwork>
const bob = { ...profile, principal: 'Bob', tab: 'b', channel: 'b-team', csrf: 'b-write' }
const roster = { accounts: ['Alice', 'Bob'] }
const click = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }))
const input = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
function openPage(hash = '') {
  history.replaceState({}, '', '/#' + hash)
  render(<SessionGate />)
}
beforeEach(() => {
  net = makeNetwork()
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  net.data['session/accounts'] = roster
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('offers only existing accounts, requires a password and permits adding an unrelated trader', async () => {
  net.data['session/bind'] = roster
  openPage()
  await screen.findByText('选择账号并验证密码')
  await click('Bob')
  expect((screen.getByLabelText('用户名') as HTMLInputElement).readOnly).toBe(true)
  await click('取消')
  await click('添加账号')
  input('用户名', 'Alice')
  input('密码', 'reconcile')
  await click('登录')
  await screen.findByText('任务监控')
  await click(/Alice/)
  await click('添加账号')
  input('用户名', 'Alice')
  input('密码', 'invalid')
  await click('登录并切换')
  await screen.findByText('当前标签已使用该账号')
  await click('取消')
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('keeps the selected account fixed until the password check finishes', async () => {
  net.data['session/bind'] = roster
  openPage()
  await click('Bob')
  input('密码', 'reconcile')
  let respond!: (response: Response) => void
  net.handle.mockImplementationOnce(() => new Promise<Response>((resolve) => (respond = resolve)))
  await click('登录')
  expect((screen.getByRole('button', { name: '取消' }) as HTMLButtonElement).disabled).toBe(true)
  await act(async () => respond(Response.json({ code: 'invalid_login' }, { status: 401 })))
  await click('取消')
  await click('Alice')
  expect((screen.getByLabelText('密码') as HTMLInputElement).value).toBe('')
})

it('preserves the pricing draft on bad switch credentials and drops it on success', async () => {
  openPage('page=new')
  await screen.findByText('运行命令')
  input('可执行文件', 'only-alice')
  await click(/Alice/)
  await click('切换到 Bob')
  input('密码', 'wrong')
  net.data['session/login'] = Response.json({ code: 'invalid_login' }, { status: 401 })
  await click('确认切换')
  await screen.findByText('用户名或密码不正确')
  expect((screen.getByLabelText('可执行文件') as HTMLInputElement).value).toBe('only-alice')
  await click('取消')
  await click(/Alice/)
  await click('切换到 Bob')
  net.data['session/login'] = net.data.session = bob
  input('密码', 'new-password')
  await click('确认切换')
  await screen.findByText('Bob')
  expect(location.hash).toBe('')
  await click('新建临时任务')
  expect(((await screen.findByLabelText('可执行文件')) as HTMLInputElement).value).toBe('')
  const calls = net.handle.mock.calls.filter(([p]) => p === '/v1/session/login')
  expect(calls[1][1].headers).toMatchObject({ 'X-SeedRail-Tab': profile.tab, 'X-SeedRail-CSRF': profile.csrf })
  expect(sessionStorage.getItem('seedrail.document')).toBe(bob.tab)
})

it('restores a copied reference only when its own cookie is still available', async () => {
  sessionStorage.setItem('seedrail.document', 'deleted-alice')
  net.data['session/bind'] = Response.json({ code: 'login_required' }, { status: 401 })
  net.data.session = bob
  openPage('page=new&preview=tmp77')
  await screen.findByText('登录 SeedRail')
  expect(net.handle.mock.calls[0][1].headers).toMatchObject({ 'X-SeedRail-Tab': 'deleted-alice' })
  expect(sessionStorage.getItem('seedrail.document')).toBe('locked')
  cleanup()
  net.data['session/accounts'] = { accounts: ['Bob'] }
  net.handle.mockClear()
  openPage()
  await screen.findByText('选择账号并验证密码')
  expect(net.handle.mock.calls.map(([path]) => path)).toEqual(['/v1/session/accounts'])
})

it('hides cached views until grants are rechecked and rejects a prior profile history entry', async () => {
  openPage('page=workers')
  await screen.findByText('满载')
  history.replaceState({ scope: 'unrelated' }, '', '/#page=new&preview=tmp77')
  fireEvent(window, new HashChangeEvent('hashchange'))
  expect(location.hash).toBe('')
  net.data.session = { ...profile, rights: [], folders: {} }
  fireEvent(window, new PageTransitionEvent('pagehide', { persisted: true }))
  expect(document.documentElement.hasAttribute('data-checking-session')).toBe(true)
  fireEvent(window, new PageTransitionEvent('pageshow', { persisted: true }))
  await screen.findByText('最近提交与待处理请求')
  expect(document.documentElement.hasAttribute('data-checking-session')).toBe(false)
  sessionStorage.setItem('seedrail.document', 'stale')
  fireEvent(document, new Event('visibilitychange'))
  await screen.findByText('登录 SeedRail')
})

it('locks the desk and warns about other tabs if a logout cannot reach Management', async () => {
  net.data['session/logout'] = Error('offline')
  openPage('page=new')
  await screen.findByText('运行命令')
  await click(/Alice/)
  await click('退出登录')
  await screen.findByText(/尚未确认退出/)
  expect(screen.queryByLabelText('可执行文件')).toBeNull()
  expect(sessionStorage.getItem('seedrail.document')).toBe('locked')
})

it('closes a delayed preview and ignores old successful or denied replies across a round trip', async () => {
  openPage('page=new')
  await screen.findByRole('option', { name: 'Task Group Root' })
  let accept!: (r: Response) => void
  const delayed = new Promise<Response>((r) => {
    accept = r
  })
  const original = net.handle.getMockImplementation()!
  const preview = '/v1/temporary-tasks/preview'
  net.handle.mockImplementation((path, init) => (path === preview ? delayed : original(path, init)))
  input('可执行文件', 'alice-only.exe')
  fireEvent.submit(screen.getByText('运行命令').closest('form')!)
  expect(net.handle).toHaveBeenCalledWith(preview, expect.objectContaining({ method: 'POST' }))
  net.handle.mockImplementation(original)
  for (const [viewer, next] of [
    [profile, bob],
    [bob, profile],
  ]) {
    await click(new RegExp(viewer.principal))
    await click('切换到 ' + next.principal)
    net.data['session/login'] = net.data.session = next
    input('密码', 'valid')
    await click('确认切换')
    await screen.findByText(next.principal)
  }
  await act(async () => accept(Response.json({ preview_id: 'tmp77' })))
  expect(location.hash).toBe('')
  let verify = 0
  const listener = () => verify++
  window.addEventListener('verify-session', listener)
  for (const status of [200, 401, 403]) {
    const owner = new AbortController()
    net.handle.mockImplementationOnce(async () => {
      owner.abort()
      return Response.json({ code: 'invalid_csrf' }, { status })
    })
    await expect(sendRequest('execution', { ...profile, lifetime: owner.signal })).rejects.toThrow()
  }
  window.removeEventListener('verify-session', listener)
  expect(verify).toBe(0)
  expect(screen.queryByText(/check.exe/)).toBeNull()
}, 12000)
