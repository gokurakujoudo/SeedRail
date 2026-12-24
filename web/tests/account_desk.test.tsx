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
  await waitFor(() => expect(sent()[4].action).toBe('password'))
  await waitFor(() => expect((screen.getByLabelText('初始密码') as HTMLInputElement).value).toBe(''))
  change('账号', 'bob')
  change('初始密码', 'another long password')
  net.data.accounts = Response.json({ code: 'protected_account' }, { status: 403 })
  await click('重置密码')
  await screen.findByText('protected_account')
})
it('restricts auditors to grant inspection', async () => {
  startDesk(false)
  await screen.findByText('bob')
  change('账号', 'bob')
  expect((screen.getByLabelText('Task Group Root 查看任务') as HTMLInputElement).disabled).toBe(true)
  expect(screen.queryByText('保存授权')).toBeNull()
})
