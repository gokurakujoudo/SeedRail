import React from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { render, fireEvent, screen, cleanup, waitFor } from '@testing-library/react'
import { SessionGate } from '../src/session_gate'
import { makeNetwork, profile } from './monitor_fixture'
import { PreviewPanel } from '../src/config/preview_panel'
import { SourceEditor } from '../src/config/source_editor'

const main = 'a'.repeat(40),
  branch = 'b'.repeat(40),
  key = 'e'.repeat(32)
const file = 'groups/market.lclcfg',
  files = { [file]: 'enabled: True' }
const status = { repo: 'market', base: main, branches: { main }, drafts: [{ id: key, base: main, revision: 0 }] }
const view = { base: main, files, original: files, parent: main, revision: 0 }
const group = { path: file, enabled: true, parameters: { fund: { display_title: '基金', type: 'str', default: null } } }
const report = { groups: { market: group }, missing: ['market'], affected: ['market'], proof: 'scope', evidence: {} }
const click = async (name: string) => fireEvent.click(await screen.findByRole('button', { name }))
const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
let net: ReturnType<typeof makeNetwork>
let updateCode: () => void
let text = 'enabled: False'
const openView = async () => {
  render(<SessionGate />)
  await screen.findByRole('button', { name: file })
}
beforeEach(() => {
  history.replaceState({}, '', '/#page=config')
  net = makeNetwork()
  Object.assign(net.data, {
    session: { ...profile, rights: ['config_edit'] },
    'config/status': status,
    'config/browse': { files },
    'config/create': { draft: key },
    'config/open': view,
    'config/check': report,
    'config/save': { revision: 1 },
    'config/discard': { revision: 0 },
    'config/history': { history: [main + '\tAlice\tMonday'], blame: ['Alice'], commits: [main] },
    'config/preview': {
      ...report,
      missing: [],
      evidence: { [file]: { day: '2026-02-09', parameters: { fund: 'A' } } },
      preview: { group: 'market.A', date: '2026-02-09', tasks: [{ expected_exit_codes: null }] },
    },
    'config/commit': { status: 'committed', target: branch, draft: key },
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

it('edits the local branch, verifies the actual portfolio and records its unpublished commit', async () => {
  await openView()
  await click('逐行追溯')
  await screen.findByText(/Alice.*Monday/)
  fireEvent.click(screen.getByText(/Alice.*Monday/))
  await click('从此提交另开支线')
  await screen.findByText('保存草稿')
  await click('停用组')
  await screen.findByText(/有未保存修改/)
  const leave = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(leave)
  expect(leave.defaultPrevented).toBe(true)
  vi.mocked(confirm).mockReturnValue(false)
  fireEvent.click(screen.getByText('我的请求'))
  await click('重新打开')
  expect(location.hash).toContain('config')
  vi.mocked(confirm).mockReturnValue(true)
  await click('编辑')
  text = 'enabled: True\nsource: "backup"'
  updateCode()
  await click('保存草稿')
  net.data['config/status'] = { ...status, drafts: [{ id: key, revision: 1 }] }
  await screen.findByText(/草稿已保存/)
  await click('刷新视图')
  await waitFor(() => expect(screen.getByText('检查并预览').hasAttribute('disabled')).toBe(false))
  await click('检查并预览')
  await screen.findByText(/market · 待验证/)
  change('模拟业务日', '2026-02-09')
  change('基金 · str', 'A')
  await click('运行模拟')
  await screen.findByText(/market.A.*模拟任务/)
  change('提交说明', 'Use backup market')
  await click('提交到临时支线')
  await screen.findByText(/已提交，未发布/)
  expect(net.handle.mock.calls.every(([url]) => !url.includes('instances'))).toBe(true)
})
it('handles stale drafts, name conflicts, discard and an unresolved receipt', async () => {
  await openView()
  change('选择版本', key)
  await screen.findByText('保存草稿')
  await click('新增')
  await screen.findByRole('alert')
  change('相对路径', 'groups/close.lclcfg')
  await click('新增')
  await click('停用组')
  change('相对路径', 'groups/nav.lclcfg')
  await click('重命名')
  await click('并排')
  await click('放弃修改')
  await screen.findByText('已放弃修改')
  change('对比基线', main)
  await click('统一')
  change('对比基线', '')
  await click('重新打开')
  await click('groups/market.lclcfg')
  net.data['config/status'] = { ...status, drafts: [{ id: key, revision: 9, pending: 'lost' }] }
  net.data['config/receipt'] = { status: 'pending' }
  await click('刷新视图')
  await click('对比最新草稿')
  await screen.findByText('最新草稿')
  await click('核对回执')
  await screen.findByText(/支线状态不明/)
  net.data['config/receipt'] = { status: 'not_committed' }
  await click('核对回执')
  await screen.findByText(/确认未提交/)
  change('选择版本', main)
  await screen.findByText(/只读/)
})
it('renders shared and disabled groups and sends typed inputs', async () => {
  const simulateGroup = vi.fn()
  const params = {
    quantity: { display_title: '手数', type: 'int', default: 2 },
    report: { display_title: '报告', type: 'bool', default: true },
    mode: { display_title: '模式', type: 'str', default: 'A' },
  }
  const groups = { market: { ...group, enabled: false }, nav: { ...group, parameters: params } }
  render(<PreviewPanel busy={false} report={{ ...report, groups, missing: [] }} simulateGroup={simulateGroup} />)
  await click('nav · 未变更')
  change('模拟业务日', '2026-02-09')
  change('报告 · bool', 'false')
  await click('运行模拟')
  expect(simulateGroup).toHaveBeenCalledWith(file, '2026-02-09', { quantity: 2, report: false, mode: 'A' })
})
it('reports an unavailable repository without falling back to monitoring', async () => {
  net.data['config/status'] = Response.json({ code: 'config_not_configured' }, { status: 503 })
  render(<SessionGate />)
  await screen.findByText(/尚未配置本机 Git/)
})
