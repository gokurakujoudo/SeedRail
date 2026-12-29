import { fireEvent, screen, waitFor } from '@testing-library/react'
import { expect, it } from 'vitest'
import { change, click, editUK, field, listing, london, openDesk, post, review, root } from './account_fixture'

const secret = 'initial password'
const reset = '更新后的临时密码只有管理员知晓'
const target = { principal: 'Lin', rights: [], folders: {} }
const dialog = (name: string) => screen.getByRole('dialog', { name })
const updated = () => screen.findByText('账号已更新')

it('never confuses a new operator with an existing prefix and grants nothing on creation', async () => {
  const net = await openDesk()
  change('用户名', 'Ann')
  change('初始密码', secret)
  expect(screen.queryByRole('button', { name: '重置密码' })).toBeNull()
  expect((screen.getByText('开通账号') as HTMLButtonElement).disabled).toBe(true)
  change('用户名', 'Anna')
  expect(field('初始密码').value).toBe('')
  change('初始密码', secret)
  await click('开通账号')
  expect(dialog('开通账号 · Anna').textContent).toContain('首次登录')
  expect(net.writes).toEqual([])
  const source = listing()
  source.accounts.push({ ...source.accounts[1], principal: 'Anna', enabled: true, rights: [] })
  net.data.accounts = source
  await click('确认开通账号')
  await updated()
  expect(field('账号').value).toBe('Anna')
  expect(screen.queryByLabelText('初始密码')).toBeNull()
  expect(net.writes).toEqual([
    {
      action: 'create',
      user: { principal: 'Anna', folders: {}, rights: [] },
      password: secret,
    },
  ])
})

it('keeps the new-account form open when another administrator gets there first', async () => {
  const net = await openDesk()
  change('用户名', 'Anna')
  change('初始密码', secret)
  net.data['account-write'] = post('account_exists', 409)
  await click('开通账号')
  await click('确认开通账号')
  await screen.findByText('该账号已存在，请选择其他用户名')
  expect(field('用户名').value).toBe('Anna')
  expect(field('初始密码').value).toBe('')
  expect(screen.queryByText('重置密码')).toBeNull()
})

it('keeps a pending grant out of password and token operations, even on cancellation', async () => {
  const net = await editUK()
  expect(screen.getByText('个人令牌 · 已配置')).toBeTruthy()
  await click('重置密码')
  const prompt = dialog('重置密码 · Lin')
  expect(prompt.textContent).toContain('所有网页会话失效')
  expect(prompt.textContent).toContain('保留个人令牌')
  change('初始密码', secret)
  await click('取消')
  expect(net.writes).toHaveLength(0)
  await click('重置密码')
  expect(field('初始密码').value).toBe('')
  change('初始密码', reset)
  expect(dialog('重置密码 · Lin').textContent).not.toContain(reset)
  await click('确认重置密码')
  await updated()
  expect(net.writes).toEqual([{ action: 'password', user: target, password: reset, revision: 'a' }])
  expect(field(london + ' 查看任务').checked).toBe(false)
  await click('撤销 API 令牌')
  const revoke = dialog('撤销 API 令牌 · Lin')
  expect(revoke.textContent).toContain('网页会话和直接授权不变')
  expect(revoke.textContent).toContain('替换整组授权')
  const next = listing()
  Object.assign(next.accounts[0], { has_token: false, revision: 'b' })
  net.data.accounts = next
  await click('确认撤销 API 令牌')
  await screen.findByText('个人令牌 · 未配置')
  expect(net.writes[1]).toEqual({ action: 'revoke', user: target, revision: 'a' })
  expect(field(london + ' 查看任务').checked).toBe(false)
  expect(field(london + ' 查看任务').disabled).toBe(false)
  expect(net.previews).toEqual([])
})

it('shows the persisted grants before reactivation and leaves disabled sessions and revoked tokens behind', async () => {
  const net = await openDesk()
  change('账号', 'Lin')
  await click('停用账号')
  expect(dialog('停用账号 · Lin').textContent).toContain('注销网页会话并撤销个人令牌')
  const next = listing()
  Object.assign(next.accounts[0], { enabled: false, has_token: false, revision: 'b' })
  net.data.accounts = next
  await click('确认停用账号')
  await updated()
  expect(net.writes).toEqual([{ action: 'disable', user: target, revision: 'a' }])
  expect((screen.getByText('撤销 API 令牌') as HTMLButtonElement).disabled).toBe(true)
  await click('查看有效权限 · ' + london)
  fireEvent.click(field(london + ' 查看任务'))
  const sample = review()
  net.data['accounts/preview'] = { ...sample, after: sample.before, enabled: false, revision: 'b' }
  await click('启用账号')
  const prompt = await screen.findByRole('dialog', { name: '启用账号 · Lin' })
  expect(prompt.textContent).toContain('不恢复旧会话和已撤销的令牌')
  expect(prompt.textContent).toContain('正式命令和日志')
  expect(net.previews[0].user.folders.lon).toContain('task_view')
  expect(net.writes).toHaveLength(1)
  net.data.accounts = listing()
  await click('确认启用账号')
  await waitFor(() => expect(net.writes[1]).toEqual({ action: 'enable', user: target, revision: 'b' }))
})

it('does not make a write when a partial directory response cannot verify reactivation', async () => {
  const net = await openDesk()
  change('账号', 'bob')
  net.data['accounts/preview'] = { ...review(), complete: false }
  await click('启用账号')
  await screen.findByText(/未能核对全部目录/)
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(net.writes).toHaveLength(0)
})

it('removes the password after a denial and never retries a disconnected operation', async () => {
  const net = await openDesk()
  change('账号', 'Lin')
  await click('重置密码')
  change('初始密码', secret)
  net.data['account-write'] = post('protected_account', 403)
  await click('确认重置密码')
  await screen.findByText('无法修改受保护的账号')
  expect(screen.queryByLabelText('初始密码')).toBeNull()
  const reads = () => net.handle.mock.calls.filter(([path, o]) => path === '/v1/accounts' && o.method === 'GET').length
  const previous = reads()
  net.data['account-write'] = Error('disconnected')
  await click('停用账号')
  await click('确认停用账号')
  await screen.findByText(/提交结果未知/)
  expect(net.writes).toHaveLength(2)
  expect(reads()).toBeGreaterThan(previous)
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('locks grants and reactivation on older account lists without trusting an enabled flag', async () => {
  const net = await openDesk()
  net.data.accounts = { accounts: [{ principal: 'Lin', enabled: true, rights: [], folders: {} }], folders: [] }
  await click('刷新视图')
  change('账号', 'Lin')
  await screen.findByText('网页密码 · 未提供')
  expect(field(root + ' 查看任务').disabled).toBe(true)
  expect(screen.getByText(/未提供授权版本/)).toBeTruthy()
  expect(net.previews).toHaveLength(0)
})

it('keeps grants blocked when the refresh after a credential operation reveals a concurrent change', async () => {
  const net = await editUK()
  await click('停用账号')
  const next = listing()
  Object.assign(next.accounts[0], { revision: 'b', rights: ['audit'], enabled: false })
  net.data.accounts = next
  await click('确认停用账号')
  await updated()
  expect(screen.getByRole('alert').textContent).toContain('全局审计')
  expect(field(london + ' 查看任务').disabled).toBe(true)
  expect(screen.queryByText('保存授权')).toBeNull()
})

it('does not keep grants on screen when the whole roster becomes forbidden', async () => {
  const net = await editUK()
  await click('核对变更')
  await screen.findByRole('region', { name: '核对范围' })
  net.data.accounts = post('permission_denied', 403)
  await click('刷新视图')
  await waitFor(() => expect(screen.queryByRole('table')).toBeNull())
  expect(screen.queryByText('Lin')).toBeNull()
  expect(screen.queryByRole('region', { name: '有效权限' })).toBeNull()
})
