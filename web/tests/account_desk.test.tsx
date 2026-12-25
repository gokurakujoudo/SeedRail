import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { it, expect, vi, afterEach } from 'vitest'
import { SessionGate } from '../src/session_gate'
import { makeNetwork, profile } from './monitor_fixture'
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
function startDesk(admin = true) {
  const net = makeNetwork()
  net.data.session = admin ? { ...profile, principal: 'admin', rights: [] } : { ...profile, rights: ['audit'] }
  net.data.accounts = {
    accounts: [
      { principal: 'bob', folders: { lon: ['task_execute'] }, rights: ['task_view'], enabled: true },
      { principal: 'alice', folders: {}, rights: [], enabled: false },
      { principal: 'Ann', folders: { retired: ['one_off_task_execute'] }, rights: [], enabled: true },
    ],
    folders: [{ folder_id: 'lon', parent_id: '', name: '伦敦' }],
  }
  history.replaceState({}, '', '/#page=accounts')
  render(<SessionGate />)
  return net
}
const click = async (name: string) => fireEvent.click(await screen.findByRole('button', { name }))
const change = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
it('enables only administration and edits scoped grants for other accounts', async () => {
  const net = startDesk()
  await screen.findByText('bob')
  await click(/admin/)
  expect(screen.queryByText('修改密码')).toBeNull()
  expect(screen.queryByText('任务')).toBeNull()
  change('账号', 'bob')
  const toggle = (name: string) => fireEvent.click(screen.getByLabelText(name))
  toggle('Task Group Root / 伦敦 执行任务')
  toggle('Task Group Root / 伦敦 查看配置')
  toggle('Task Group Root 全局审计')
  toggle('Task Group Root 查看任务')
  await click('保存授权')
  await screen.findByText('账号已更新')
  const sent = () =>
    net.handle.mock.calls
      .filter(([path, o]) => path === '/v1/accounts' && o.method === 'POST')
      .map(([, o]) => JSON.parse(String(o.body)))
  expect(sent()[0].user).toEqual({ principal: 'bob', rights: ['audit'], folders: { lon: ['task_group_config_view'] } })
  await click('撤销 API 令牌')
  await waitFor(() => expect(sent()[1].action).toBe('revoke'))
  await waitFor(() => expect((screen.getByText('停用账号') as HTMLButtonElement).disabled).toBe(false))
  await click('停用账号')
  await waitFor(() => expect(sent()[2].action).toBe('disable'))
  await waitFor(() => expect((screen.getByText('停用账号') as HTMLButtonElement).disabled).toBe(false))
  change('账号', 'alice')
  await click('启用账号')
  await waitFor(() => expect(sent()[3].action).toBe('enable'))
  change('账号', '')
  change('用户名', 'pricing')
  change('初始密码', 'longer new password')
  await click('开通账号')
  await waitFor(() => expect(sent()[4].action).toBe('create'))
  await waitFor(() => expect((screen.getByLabelText('初始密码') as HTMLInputElement).value).toBe(''))
  change('账号', 'bob')
  change('初始密码', 'another long password')
  net.data.accounts = Response.json({ code: 'protected_account' }, { status: 403 })
  await click('重置密码')
  await screen.findByText('protected_account')
  expect(sent()[5].action).toBe('password')
})
it('keeps a new username separate from existing accounts with the same prefix', async () => {
  const net = startDesk()
  await screen.findByText('Ann')
  change('用户名', 'Ann')
  change('初始密码', 'new operator password')
  expect(screen.queryByRole('button', { name: '重置密码' })).toBeNull()
  expect((screen.getByText('开通账号') as HTMLButtonElement).disabled).toBe(true)
  change('用户名', 'Anna')
  expect((screen.getByLabelText('初始密码') as HTMLInputElement).value).toBe('')
  change('初始密码', 'new operator password')
  await click('开通账号')
  await screen.findByText('账号已更新')
  const call = net.handle.mock.calls.find(([path, o]) => path === '/v1/accounts' && o.method === 'POST')!
  expect(JSON.parse(String(call[1].body))).toEqual({
    action: 'create',
    user: { principal: 'Anna', folders: {}, rights: [] },
    password: 'new operator password',
  })
})
it('offers revocation but no additional access to a retired trading desk', async () => {
  const net = startDesk()
  await screen.findByText('Ann')
  change('账号', 'Ann')
  const checkbox = (name: string) => screen.getByLabelText('已移除 · retired ' + name) as HTMLInputElement
  expect(checkbox('查看任务').disabled).toBe(true)
  expect(checkbox('临时任务').disabled).toBe(false)
  fireEvent.click(checkbox('临时任务'))
  fireEvent.click(screen.getByLabelText('Task Group Root / 伦敦 查看任务'))
  await click('保存授权')
  await screen.findByText('账号已更新')
  const call = net.handle.mock.calls.find(([path, o]) => path === '/v1/accounts' && o.method === 'POST')!
  expect(JSON.parse(String(call[1].body)).user.folders).toEqual({ lon: ['task_view'] })
})
it('keeps the creation form open if another administrator registered the name first', async () => {
  const net = startDesk()
  await screen.findByText('Ann')
  change('用户名', 'Anna')
  change('初始密码', 'new operator password')
  net.data.accounts = Response.json({ code: 'account_exists' }, { status: 409 })
  await click('开通账号')
  await screen.findByText('该账号已存在，请选择其他用户名')
  expect((screen.getByLabelText('用户名') as HTMLInputElement).value).toBe('Anna')
  expect(screen.queryByText('重置密码')).toBeNull()
})
it('restricts auditors to grant inspection', async () => {
  startDesk(false)
  await screen.findByText('bob')
  change('账号', 'bob')
  expect((screen.getByLabelText('Task Group Root 查看任务') as HTMLInputElement).disabled).toBe(true)
  expect(screen.queryByText('保存授权')).toBeNull()
})
