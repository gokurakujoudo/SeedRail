import React from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { render, fireEvent, screen, cleanup, waitFor } from '@testing-library/react'
import { SessionGate } from '../src/session_gate'
import { makeNetwork, profile } from './monitor_fixture'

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
const status = {
  capabilities: { '': ['task_group_config_edit'] },
  templates: ['pricing', 'nav'],
  folders: [],
  files,
  versions: [main, row, other],
}
const click = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }))
const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
it('switches historical publication with the observed head and sequence', async () => {
  const net = makeNetwork()
  history.replaceState({}, '', '/#page=config')
  const versions = [main, { ...main, version: 'v2', official: 2 }]
  const file = { ...files[0], head: 'v2', published: 'v2', sequence: 4 }
  net.data.session = profile
  const catalog = { ...status, capabilities: { '': ['task_group_config_approval'] }, files: [file], versions }
  net.data['config/status'] = catalog
  net.data['config/read'] = versions[1]
  net.data['config/publish'] = {}
  render(<SessionGate />)
  await click('打开 pricing.lclcfg')
  await screen.findByLabelText('生效主线')

  change('生效主线', 'v1')
  await click('取消')
  expect(net.handle.mock.calls.filter(([p]) => p.endsWith('publish'))).toHaveLength(0)
  net.data['config/status'] = { ...catalog, files: [{ ...file, published: 'v1', sequence: 5 }] }
  change('生效主线', 'v1')
  await click('确认切换')
  await waitFor(() => expect((screen.getByLabelText('生效主线') as HTMLSelectElement).value).toBe('v1'))
  change('生效主线', '')
  await click('确认切换')
  await waitFor(() => expect(net.handle.mock.calls.filter(([p]) => p.endsWith('publish'))).toHaveLength(2))
  const published = net.handle.mock.calls
    .filter(([p]) => p.endsWith('publish'))
    .map(([, o]) => JSON.parse(String(o.body)))
  expect(published[0]).toMatchObject({ version: 'v1', head: 'v2', sequence: 4 })
  expect(published[1]).toMatchObject({ version: '', active: false, sequence: 5 })
})
import { PreviewPanel } from '../src/config/preview_panel'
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

it('previews a disabled first publication and lets the approver back out with Escape', async () => {
  const net = makeNetwork()
  history.replaceState({}, '', '/#page=config')
  net.data['config/status'] = { ...status, capabilities: { '': ['task_group_config_approval'] } }
  net.data['config/read'] = { ...main, source: 'enabled: False' }
  render(<SessionGate />)
  await click('打开 pricing.lclcfg')
  await screen.findByLabelText('生效主线')
  change('生效主线', 'v1')
  const dialog = await screen.findByRole('dialog', { name: '确认主线版本' })
  expect(dialog.textContent).toContain('目标模板已禁用')
  fireEvent.keyDown(dialog, { key: 'Enter' })
  fireEvent.keyDown(dialog, { key: 'Escape' })
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(net.handle.mock.calls.some(([path]) => path.endsWith('publish'))).toBe(false)
})
it('shows an active disabled template to readers without letting them switch', async () => {
  const net = makeNetwork()
  history.replaceState({}, '', '/#page=config')
  net.data['config/status'] = {
    ...status,
    capabilities: { '': ['task_group_config_view'] },
    files: [{ ...files[0], published: 'v1', disabled: true }],
  }
  net.data['config/read'] = main
  render(<SessionGate />)
  await screen.findByText(/生效 v1 · 已禁用/)
  await click('打开 pricing.lclcfg')
  await screen.findByText(/模板已禁用/)
  expect(screen.queryByLabelText('生效主线')).toBeNull()
})
