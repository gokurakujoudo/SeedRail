import React from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { render, fireEvent, screen, cleanup } from '@testing-library/react'
import { SessionGate } from '../../src/session_gate'
import { makeNetwork, profile } from '../monitor_fixture'

const files = ['pricing', 'nav'].map((template) => ({
  template,
  folder_id: '',
  stamp: 'file-' + template,
  head: null,
  active: false,
}))
const status = {
  capabilities: Object.fromEntries(
    ['', 'lon', 'uk', 'asia'].map((key) => [key, ['task_group_config_edit', 'task_group_config_approval']]),
  ),
  templates: ['pricing', 'nav'],
  folders: [],
  files,
  versions: [],
}
const click = async (name: string | RegExp) =>
  fireEvent.click(await screen.findByRole('button', { name }, { timeout: 3000 }))
const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
let net: ReturnType<typeof makeNetwork>
beforeEach(() => {
  history.replaceState({}, '', '/#page=config')
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  net = makeNetwork()
  net.data.session = { ...profile, rights: ['task_group_config_edit', 'task_group_config_approval'] }
  vi.stubGlobal(
    'confirm',
    vi.fn(() => true),
  )
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('organizes market folders and excludes descendants when moving', async () => {
  const london = { folder_id: 'lon', name: '伦敦', parent_id: '', stamp: 'l' }
  const uk = { folder_id: 'uk', name: '英国', parent_id: '', stamp: 'e' }
  const listing = { ...status, folders: [uk] }
  Object.assign(net.data, {
    'config/status': listing,
    'config/create_folder': { folder_id: 'lon' },
    'config/update_folder': { folder_id: 'lon' },
    'config/delete_folder': { deleted: 'lon' },
  })
  render(<SessionGate />)
  await click('收起 英国')
  await click('展开 英国')
  await click('打开文件夹 英国')
  await click('新建文件夹')
  await click('取消')
  await click('新建文件夹')
  change('文件夹名称', '伦敦')
  const nested = { ...london, parent_id: 'uk' }
  net.data['config/status'] = { ...listing, folders: [uk, nested] }
  await click('确认新建文件夹')
  await screen.findByText('已新建文件夹 · 伦敦')
  await screen.findByRole('heading', { name: '英国 / 伦敦' })
  await click('移动文件夹')
  expect(screen.queryByRole('option', { name: '英国 / 伦敦' })).toBeNull()
  change('目标文件夹', '')
  net.data['config/status'] = { ...listing, folders: [uk, london] }
  await click('确认移动文件夹')
  await screen.findByText('已移动文件夹 · 伦敦')
  await click('重命名文件夹')
  change('文件夹名称', '交易所')
  net.data['config/status'] = { ...listing, folders: [uk, { ...london, name: '交易所', stamp: 'l2' }] }
  await click('确认重命名文件夹')
  await screen.findByText('文件夹已更名为 交易所')
  net.data['config/status'] = listing
  await click('删除文件夹')
  await screen.findByText('已删除文件夹 · 交易所')
  const removed = net.handle.mock.calls.find(([path]) => path.endsWith('/delete_folder'))!
  expect(JSON.parse(String(removed[1].body))).toMatchObject({ folder_id: 'lon', stamp: 'l2' })
}, 15000)

it('moves a quote template without modifying or reading its source', async () => {
  const uk = { folder_id: 'uk', name: '英国', parent_id: '', stamp: 'e' }
  const listing = { ...status, folders: [uk] }
  net.data['config/status'] = listing
  net.data['config/move_file'] = { template: 'pricing' }
  render(<SessionGate />)
  await click('移动 pricing.lclcfg')
  change('目标文件夹', 'uk')
  net.data['config/status'] = {
    ...listing,
    folders: [uk],
    files: [{ ...files[0], folder_id: 'uk' }, files[1]],
  }
  await click('确认移动文件')
  await screen.findByText('已移动 pricing.lclcfg')
  const move = net.handle.mock.calls.find(([path]) => path.endsWith('/move_file'))!
  expect(JSON.parse(String(move[1].body))).toMatchObject({
    folder_id: 'uk',
    template: 'pricing',
    stamp: 'file-pricing',
  })
  expect(screen.queryByRole('button', { name: '查看 pricing.lclcfg' })).toBeNull()
  await click('英国')
  expect(screen.getByRole<HTMLButtonElement>('button', { name: '删除文件夹' }).disabled).toBe(true)
  await click(/全部模板/)
  expect(net.handle.mock.calls.every(([path]) => !path.endsWith('/read') && !path.includes('/save'))).toBe(true)
})

it('rejects a stale edit and leaves the tree intact when another editor moves the folder', async () => {
  const east = { folder_id: 'asia', parent_id: '', name: '亚洲', stamp: 'old' }
  net.data['config/status'] = { ...status, folders: [east] }
  net.data['config/update_folder'] = Response.json({ code: 'folder_changed' }, { status: 409 })
  render(<SessionGate />)
  await click('打开文件夹 亚洲')
  await click('重命名文件夹')
  change('文件夹名称', '东亚')
  await click('确认重命名文件夹')
  await screen.findByText(/文件夹已变更/)
  fireEvent(screen.getByRole('dialog'), new Event('cancel'))
  await click('收起 亚洲')
  await screen.findByRole('heading', { name: '根目录' })
  expect(screen.queryByText('东亚')).toBeNull()
})
