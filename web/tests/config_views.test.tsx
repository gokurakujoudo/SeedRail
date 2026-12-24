import React from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { render, fireEvent, screen, cleanup, waitFor } from '@testing-library/react'
import { SessionGate } from '../src/session_gate'
import { makeNetwork, profile } from './monitor_fixture'
import { PreviewPanel } from '../src/config/preview_panel'
import { SourceEditor } from '../src/config/source_editor'
import type * as Monaco from 'monaco-editor'

vi.mock('../src/config/lcl_language', () => ({
  createLclModel: (m: typeof Monaco, value: string) => m.editor.createModel(value, 'lcl'),
}))

const row = {
  template: 'pricing',
  version: 'a',
  stamp: 'first',
  owner: 'Alice',
  branch: '香港',
  official: null,
  note: '日间',
  source: 'enabled: True',
  updated: '2026-02-06T07:00:00Z',
}
const other = { ...row, branch: '伦敦', version: 'b', owner: 'supervisor' }
const main = { ...other, version: 'v1', branch: null, official: 1 }
const files = ['pricing', 'nav'].map((template) => ({
  template,
  folder_id: '',
  stamp: 'file-' + template,
  head: 'v1',
  active: false,
}))
const status = { templates: ['pricing', 'nav'], folders: [], files, versions: [main, row, other] }
const group = { enabled: true, parameters: { fund: { display_title: '基金', type: 'str', default: null } } }
const click = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }))
const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
let net: ReturnType<typeof makeNetwork>
let updateCode: () => void
let text = 'enabled: False'
const openView = async () => {
  net.data['config/read'] = main
  render(<SessionGate />)
  await click('打开 pricing.lclcfg')
  await screen.findByText('只读模式')
  net.data['config/read'] = row
  change('当前版本', 'a')
  await screen.findByRole('button', { name: '覆盖保存' })
}
beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  history.replaceState({}, '', '/#page=config')
  net = makeNetwork()
  Object.assign(net.data, {
    session: { ...profile, rights: ['config_edit'] },
    'config/status': status,
    'config/read': row,
    'config/check': group,
    'config/save': row,
    'config/save_as': row,
    'config/import': other,
    'config/delete': { deleted: 'a' },
    'config/preview': {
      ...group,
      preview: { group: 'market.A', date: '2026-02-09', tasks: [{ expected_exit_codes: null }] },
    },
  })
  vi.stubGlobal(
    'confirm',
    vi.fn(() => true),
  )
  vi.stubGlobal('monaco', {
    editor: {
      createModel: () => ({ getValue: () => text, dispose: vi.fn() }),
      create: () => ({
        onDidChangeModelContent: (fn: () => void) => {
          updateCode = fn
        },
        dispose: vi.fn(),
      }),
      createDiffEditor: () => ({ setModel: vi.fn(), dispose: vi.fn() }),
    },
  })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('reports a missing offline loader and retries loading Monaco on remount', async () => {
  const mockEditor = window.monaco
  vi.stubGlobal('monaco', undefined)
  const props = { value: '', original: '', editable: false, update: vi.fn(), mode: '编辑' as const }
  render(<SourceEditor {...props} />)
  const scripts = () => document.querySelectorAll('script[src*="loader.js"]')
  fireEvent.error(scripts()[0])
  await screen.findByRole('alert')
  cleanup()
  const loader = Object.assign(
    vi.fn((_, yes, no) => no()),
    { config: vi.fn() },
  )
  vi.stubGlobal('require', loader)
  render(<SourceEditor {...props} />)
  fireEvent.load(scripts()[1])
  await screen.findByRole('alert')
  cleanup()
  loader.mockImplementation((_, yes) => yes())
  render(<SourceEditor {...props} />)
  vi.stubGlobal('monaco', mockEditor)
  fireEvent.load(scripts()[2])
  cleanup()
})

it('overwrites one draft and simulates an explicit business day', async () => {
  await openView()
  await screen.findByText('编辑模式')
  await click('停用组')
  await screen.findByText(/有未保存修改/)
  const leave = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(leave)
  expect(leave.defaultPrevented).toBe(true)
  vi.mocked(confirm).mockReturnValue(false)
  fireEvent.click(screen.getByText('我的请求'))
  await click('放弃修改')
  expect(location.hash).toContain('config')
  vi.mocked(confirm).mockReturnValue(true)
  await click('放弃修改')
  await waitFor(() => expect(screen.getByText(/已保存$/)).toBeDefined())
  text = 'enabled: True'
  updateCode()
  change('支线说明', '行情')
  await click('覆盖保存')
  await screen.findByText(/已保存支线 · 香港/)
  await click('检查并预览')
  await screen.findByLabelText('模拟业务日')
  change('模拟业务日', '2026-02-09')
  change('基金 · str', 'A')
  await click('运行模拟')
  await screen.findByText(/market.A.*模拟任务/)
  expect(net.handle.mock.calls.every(([url]) => !url.includes('instances'))).toBe(true)
})
it('saves another branch and creates inactive main before asking for a branch', async () => {
  await openView()
  await click('另存为新支线')
  change('新支线名', '跨市场')
  await click('确认另存为新支线')
  await screen.findByText(/已保存支线 · 香港/)
  await click('模板文件')
  await click('新建模板')
  change('模板 ID', 'pricing')
  await screen.findByText(/模板已存在/)
  await click('取消')
  await click('新建模板')
  change('模板 ID', 'bonds')
  expect(screen.queryByLabelText('新支线名')).toBeNull()
  net.data['config/create_template'] = main
  net.data['config/read'] = main
  await click('确认新建模板')
  await screen.findByText(/已新建模板 · main · v1 未激活/)
})
it('compares arbitrary records, loads into a branch and discards it', async () => {
  await openView()
  change('载入版本', 'b')
  await click('载入编辑区')
  await screen.findByText(/已载入 香港/)
  await click('版本与比较')
  change('左侧版本', 'b')
  change('右侧版本', 'a')
  await click('交换比较方向')
  await click('比较版本')
  await click('统一')
  await click('并排')
  await click('退出比较')
  expect(screen.queryByRole('button', { name: '统一' })).toBeNull()
  await click('返回源码')
  await click('版本与比较')
  net.data['config/read'] = other
  await click(/伦敦.*supervisor/)
  await screen.findByText('只读模式')
  expect(screen.queryByRole('button', { name: '覆盖保存' })).toBeNull()
  net.data['config/read'] = row
  await click('版本与比较')
  await click(/香港.*Alice/)
  net.data['config/status'] = { ...status, versions: [{ ...row, stamp: 'second' }] }
  await click('刷新视图')
  await click('对比最新草稿')
  await click('返回源码')
  expect(screen.getByRole<HTMLButtonElement>('button', { name: '删除支线' }).disabled).toBe(true)
  net.data['config/read'] = { ...row, stamp: 'second' }
  await click('重新载入')
  await waitFor(() => expect(screen.queryByRole('button', { name: '重新载入' })).toBeNull())
  await click('删除支线')
  await screen.findByText(/已删除支线/)
})
it('imports a file without a version picker and keeps main read only', async () => {
  net.data.session = profile
  net.data['config/read'] = main
  net.data['config/import'] = main
  net.data['config/status'] = { ...status, versions: [main], files: [{ ...files[0], head: 'v1' }] }
  render(<SessionGate />)
  await click('导入模板')
  expect(screen.queryByLabelText('正式版本号')).toBeNull()
  fireEvent.change(screen.getByLabelText('任务组模板文件'), {
    target: { files: [{ arrayBuffer: async () => new TextEncoder().encode('sample').buffer }] },
  })
  fireEvent.submit(screen.getByLabelText('任务组模板文件').closest('form')!)
  await screen.findByText(/已导入模板/)
  await screen.findByText('只读模式')
  const request = net.handle.mock.calls.find(([path]) => path.endsWith('/import'))!
  expect(JSON.parse(String(request[1].body))).not.toHaveProperty('official')
  await click('另存为新支线')
  change('新支线名', '复制')
  net.data['config/save_as'] = Response.json({ code: 'branch_exists' }, { status: 409 })
  await click('确认另存为新支线')
  await screen.findByText(/已有同名支线/)
})

it('displays the active main once and guards the unsaved editor on navigation', async () => {
  net.data['config/status'] = { ...status, files: [{ ...files[0], active: true, head: 'v1' }], versions: [main, row] }
  net.data['config/read'] = main
  render(<SessionGate />)
  await screen.findByText(/已激活/)
  await click('打开 pricing.lclcfg')
  await screen.findByText('只读模式')
  await click('版本与比较')
  expect(screen.getAllByRole('button', { name: 'main · v1' })).toHaveLength(1)
  await click('main · v1')
  net.data['config/read'] = row
  await click('从 main 新建支线')
  change('新支线名', '香港')
  await click('确认从 main 新建支线')
  await screen.findByText('编辑模式')
  const call = net.handle.mock.calls.find(([path]) => path.endsWith('/save_as'))!
  expect(JSON.parse(String(call[1].body))).toMatchObject({ version: 'v1', stamp: 'first', branch: '香港' })
  await click('停用组')
  vi.mocked(confirm).mockReturnValue(false)
  await click('模板文件')
  await screen.findByText(/未保存修改/)
  await click('版本与比较')
  const graph = screen.getByRole('region', { name: '版本历史图' })
  expect(graph.querySelectorAll('button')).toHaveLength(2)
  expect(graph.querySelector('.branchRow')?.textContent).toContain('未保存')
  await click(/香港.*未保存/)
  await screen.findByText(/未保存修改/)
})

it('connects two main points and a live branch with one activation badge', async () => {
  const latest = { ...main, version: 'v2', official: 2 }
  net.data['config/status'] = {
    ...status,
    files: [{ ...files[0], head: 'v2' }],
    versions: [latest, main, row],
    reviews: [
      { pr: 7, merged: 'v2', state: 'merged' },
      { pr: 8, version: 'a', state: 'open' },
    ],
  }
  net.data['config/read'] = latest
  render(<SessionGate />)
  await click('打开 pricing.lclcfg')
  await click('版本与比较')
  const graph = screen.getByRole('region', { name: '版本历史图' })
  expect([...graph.querySelectorAll('strong')].map((e) => e.textContent)).toEqual(['main · v1', 'main · v2', '香港'])
  expect(graph.querySelectorAll('.badge')).toHaveLength(1)
  expect(graph.children).toHaveLength(3)
  expect(screen.getByRole('button', { name: 'main · v2 · PR #7' }).parentElement).toBe(graph.children[1])
  expect(screen.getByRole('button', { name: '香港 · PR #8' }).parentElement).toBe(graph.children[2])
  expect(screen.getByLabelText<HTMLSelectElement>('左侧版本').value).toBe('v2')
  expect(screen.getByLabelText<HTMLSelectElement>('右侧版本').value).toBe('a')
  net.data['config/read'] = main
  await click('main · v1')
  await click('版本与比较')
  expect(screen.getByLabelText<HTMLSelectElement>('左侧版本').value).toBe('v1')
  expect(screen.getByLabelText<HTMLSelectElement>('右侧版本').value).toBe('v2')
})
it('renders disabled groups and sends typed inputs', async () => {
  const simulateGroup = vi.fn()
  const parameters = {
    quantity: { display_title: '手数', type: 'int', default: 2 },
    report: { display_title: '报告', type: 'bool', default: true },
    mode: { display_title: '模式', type: 'str', default: 'A' },
  }
  const panel = render(
    <PreviewPanel busy={false} report={{ enabled: true, parameters }} simulateGroup={simulateGroup} />,
  )
  change('模拟业务日', '2026-02-09')
  change('报告 · bool', 'false')
  await click('运行模拟')
  expect(simulateGroup).toHaveBeenCalledWith('2026-02-09', { report: false })
  panel.rerender(
    <PreviewPanel busy={false} report={{ enabled: false, parameters: {} }} simulateGroup={simulateGroup} />,
  )
  await screen.findByText(/已禁用，将跳过/)
})
