import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { expect, it } from 'vitest'
import { change, click, editUK, field, listing, london, openDesk, post, review, root, toggle } from './account_fixture'

const inspect = () => click('核对变更')
const send = () => click('保存授权')
const summary = () => screen.findByRole('region', { name: '核对范围' })
const fund = root + ' / 基金'
const execute = fund + ' 执行任务'

it('checks every path once and preserves both inherited and implied rights after removing a redundant grant', async () => {
  const net = await editUK()
  await click(/admin/)
  expect(screen.queryByText('修改密码')).toBeNull()
  expect(screen.queryByText('任务')).toBeNull()
  expect(net.previews).toEqual([])
  expect(screen.getByText('直接变更 1 项')).toBeTruthy()
  await inspect()
  const scope = await summary()
  expect(scope.textContent).toContain('核对 4 个现存目录，0 个目录的实际权限改变')
  expect(scope.textContent).toContain('历史任务按登记时的目录重新核权')
  const detail = screen.getByRole('region', { name: '有效权限' })
  expect(detail.textContent).toContain('查看任务可用可用')
  expect(detail.textContent).toContain('正式命令和日志可读可读')
  expect(detail.textContent).toContain('继承 · ' + fund + ' · 执行任务隐含')
  expect(detail.textContent).toContain('直接 · ' + london + ' · 查看任务')
  expect(net.writes).toEqual([])
  const user = {
    principal: 'Lin',
    rights: [],
    folders: { funds: ['task_execute'], lon: ['task_group_config_approval'], retired: ['one_off_task_execute'] },
  }
  const request = { user, folder_id: 'lon', revision: 'a' }
  expect(net.previews).toEqual([request])
  await send()
  expect(screen.getByRole('dialog', { name: '保存授权 · Lin' }).textContent).toContain('替换全部目录的直接授权')
  await click('取消')
  expect(net.writes).toEqual([])
  expect(field(london + ' 查看任务').checked).toBe(false)
  await inspect()
  await send()
  const latest = listing()
  Object.assign(latest.accounts[0], user, { revision: 'b' })
  net.data.accounts = latest
  await click('确认保存授权')
  await screen.findByText('账号已更新')
  expect(net.writes).toEqual([{ ...request, action: 'grant', confirmation: 'reviewed' }])
  expect(screen.queryByRole('region', { name: '核对范围' })).toBeNull()
  expect(screen.getByText('直接变更 0 项')).toBeTruthy()
  expect(field(london + ' 查看任务').checked).toBe(false)
})

it('keeps the whole impact visible when UK loses logs and US loses both viewing and execution', async () => {
  const net = await editUK()
  toggle(london + ' 查看任务')
  toggle(execute)
  const sample = review()
  sample.after = { ...sample.after, task_view: [sample.before.task_view[0]], read_formal: [], task_execute: [] }
  sample.changes = ['funds', 'lon', 'us'].map((folder_id) => ({
    folder_id,
    gained: [],
    lost: ['task_execute', 'read_formal', ...(folder_id === 'lon' ? [] : ['task_view'])],
  }))
  net.data['accounts/preview'] = sample
  await inspect()
  const scope = await summary()
  expect(scope.textContent).toContain('3 个目录的实际权限改变')
  expect(scope.textContent).toContain(fund + ' / US')
  expect(scope.textContent).toContain('失去')
  expect(screen.getByRole('region', { name: '有效权限' }).textContent).toContain('正式命令和日志可读不可读')
  toggle(london + ' 查看任务')
  expect(screen.queryByText('保存授权')).toBeNull()
  sample.after.task_view = []
  sample.changes[1].lost.push('task_view')
  await inspect()
  await summary()
  const detail = screen.getByRole('region', { name: '有效权限' })
  expect(detail.textContent).toContain('查看任务可用不可用')
  expect(detail.textContent).toContain('审批与激活可用可用')
  expect(detail.textContent).toContain('审批与激活隐含')
  await click('取消核对')
  expect(screen.queryByText('保存授权')).toBeNull()
  expect(net.writes).toEqual([])
})

it('uses stable IDs for retired paths, separates direct changes from actual gains, and pages only the view', async () => {
  const net = await editUK()
  expect(field('已移除 · retired 查看任务').disabled).toBe(true)
  toggle('已移除 · retired 临时任务')
  toggle(root + ' 全局审计')
  const data = listing()
  const folders = Array.from({ length: 11 }, (_, i) => ({ folder_id: 'p' + i, parent_id: '', name: '分组' + i }))
  data.folders.push(...folders)
  net.data.accounts = data
  await click('刷新视图')
  await screen.findByLabelText(root + ' / 分组10 查看任务')
  const sample = review()
  sample.total = 15
  sample.changes = folders.map(({ folder_id }) => ({ folder_id, gained: ['read_formal'], lost: [] }))
  Object.assign(sample.after, { audit: [{ folder_id: '', right: 'audit' }] })
  net.data['accounts/preview'] = sample
  await inspect()
  const scope = await summary()
  expect(scope.textContent).toContain('11 个目录的实际权限改变')
  expect(scope.textContent).toContain('获得')
  expect(scope.textContent).not.toContain('分组10')
  await click('下一页')
  expect(scope.textContent).toContain('分组10')
  await click('上一页')
  expect(scope.textContent).toContain('分组0')
  expect(net.previews).toHaveLength(1)
  expect(net.previews[0].user.folders.retired).toBeUndefined()
  expect(net.previews[0].user.rights).toEqual(['audit'])
  expect(screen.getByRole('region', { name: '有效权限' }).textContent).toContain('全局审计')
  await click('查看有效权限 · ' + root)
  expect(screen.queryByText('保存授权')).toBeNull()
})

it('does not transfer a draft to another account and allows the operator to stay', async () => {
  const net = await editUK()
  change('账号', 'bob')
  await click('留在此处')
  expect(field('账号').value).toBe('Lin')
  change('账号', 'bob')
  await click('放弃草稿')
  expect(field('账号').value).toBe('bob')
  expect(field(root + ' 查看任务').checked).toBe(true)
  expect(field(execute).checked).toBe(false)
  expect(screen.getByText(/目前不可使用/)).toBeTruthy()
  expect(net.writes).toEqual([])
})

it('rejects incomplete, stale or unavailable previews, preserving the unsaved selection', async () => {
  const net = await editUK()
  for (const patch of [{ complete: false }, { total: 3 }, { principal: 'bob' }, { after: {} }]) {
    net.data['accounts/preview'] = { ...review(), ...patch }
    await inspect()
    await screen.findByText(/未能核对全部目录/)
    expect(screen.queryByText('保存授权')).toBeNull()
  }
  net.data['accounts/preview'] = post('incomplete_scope', 409)
  await inspect()
  await screen.findByText(/目录结构不完整/)
  expect(net.writes).toEqual([])
  expect(field(london + ' 查看任务').checked).toBe(false)
})

it('refetches on an explicit conflict without applying or silently rebasing the old draft', async () => {
  const net = await editUK()
  await inspect()
  await send()
  const next = listing()
  Object.assign(next.accounts[0], { revision: 'b', rights: ['audit'] })
  net.data.accounts = next
  net.data['account-write'] = post('account_changed', 409)
  await click('确认保存授权')
  await screen.findByText(/草稿依据已变化/)
  expect(screen.queryByText('保存授权')).toBeNull()
  expect(screen.getByRole('alert').textContent).toContain('全局审计')
  expect(net.writes).toHaveLength(1)
  await click('放弃草稿，载入最新授权')
  expect(field(root + ' 全局审计').checked).toBe(true)
  expect(field(london + ' 查看任务').checked).toBe(true)
})

it('invalidates an open confirmation on a later poll without waiting for a POST', async () => {
  const net = await editUK()
  await inspect()
  await send()
  const next = listing()
  next.accounts[0].revision = 'b'
  net.data.accounts = next
  fireEvent.click(screen.getByLabelText('刷新视图'))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(net.writes).toEqual([])
})

it('keeps auditors read-only and distinguishes missing credential fields from false', async () => {
  const net = await openDesk(false)
  const latest = listing()
  Object.assign(latest.accounts[0], { has_token: undefined, has_password: undefined, revision: undefined })
  net.data.accounts = latest
  await click('刷新视图')
  change('账号', 'Lin')
  await screen.findByText('个人令牌 · 未提供')
  expect(screen.getByText('网页密码 · 未提供')).toBeTruthy()
  expect(field(root + ' 查看任务').disabled).toBe(true)
  expect(screen.queryByText('核对变更')).toBeNull()
  expect(screen.queryByText('保存授权')).toBeNull()
  expect(within(screen.getByRole('table')).queryByRole('button')).toBeNull()
  expect(net.previews).toEqual([])
})

it('lets an operator review current rights without a change and remove a root grant without losing a folder', async () => {
  const net = await editUK()
  toggle(london + ' 查看任务')
  const sample = review()
  net.data['accounts/preview'] = { ...sample, after: sample.before }
  await inspect()
  await summary()
  expect(screen.queryByText('保存授权')).toBeNull()
  toggle(root + ' 查看任务')
  toggle(root + ' 执行任务')
  toggle(root + ' 查看任务')
  toggle(root + ' / 基金 / US 查看任务')
  await inspect()
  await summary()
  expect(net.previews[1].user.rights).toEqual(['task_execute'])
  expect(net.previews[1].user.folders.us).toEqual(['task_view'])
  await click('撤销编辑')
  expect(field(root + ' 执行任务').checked).toBe(false)
  expect(net.writes).toEqual([])
})
