import React from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { render, fireEvent, screen, cleanup, waitFor } from '@testing-library/react'
import { SessionGate } from '../../src/session_gate'
import { makeNetwork, profile } from '../monitor_fixture'
import { parseSamples, copySample } from '../../src/config/review_models'
import { SampleResult } from '../../src/config/review_samples'

vi.mock('../../src/config/source_editor', () => ({
  SourceEditor: ({ value, original }: { value: string; original: string }) => <pre>{original + ' → ' + value}</pre>,
}))
const main = {
  note: '',
  template: 'pricing',
  version: 'main1',
  branch: null,
  official: 1,
  owner: 'Bob',
  stamp: 'stamp',
  source: '09:00',
}
const draft = { ...main, version: 'draft', official: null, branch: 'London', owner: 'Alice', source: '09:30' }
const status = {
  capabilities: { '': ['task_group_config_edit', 'task_group_config_approval'] },
  templates: ['pricing'],
  folders: [],
  files: [{ template: 'pricing', folder_id: '', head: 'main1' }],
  versions: [main, draft],
}
const policy = {
  folder_id: '',
  stamp: 'root',
  minimum: 1,
  blocking: true,
  local_minimum: 1,
  local_blocking: true,
  path: 'Task Group Root',
  minimum_from: 'Task Group Root',
  blocking_from: 'Task Group Root',
  impact: [
    { template: 'pricing', reviews: [8] },
    { template: 'nav', reviews: [] },
  ],
}
const sample = { day: '2026-02-06', parameters: { portfolio: 'L' } }
const prices = {
  group: 'London',
  date: sample.day,
  parameters: { source: 'exchange' },
  tasks: [
    { task_id: 'close', key: 'morning', argv: ['exchange'] },
    { task_id: 'fx', key: 'euro' },
  ],
}
const paired = {
  sample,
  before: { enabled: true, preview: prices },
  after: {
    enabled: true,
    warnings: [{ task: 'close', target: 'fx', day: sample.day }],
    parameters: { source: 'backup' },
    preview: {
      ...prices,
      parameters: { source: 'backup' },
      tasks: [
        { task_id: 'close', key: 'closing', argv: ['backup'] },
        { task_id: 'verify', key: 'check' },
      ],
    },
  },
}
const trial = { sample, before: { enabled: false }, after: { error: 'invalid_group_preview' }, trial: 'trial08' }
const round = {
  revision: 1,
  official: 1,
  cause: 'open',
  before: '09:00',
  source: '09:30',
  samples: [sample],
  checks: [{ attempt: 1, checker: '0.0.12', status: 'partial', results: [paired] }],
  events: [
    {
      id: 1,
      actor: 'Bob',
      action: 'comment',
      data: { message: 'London close', side: 'after', line: 1, context: '09:30' },
    },
    { id: 2, actor: 'Bob', action: 'share_trial', data: { trial: 'trial08', result: trial } },
    { id: 3, actor: 'Tim', action: 'merge_review', data: { policy, approvals: ['Lisa'], official: 2 } },
  ],
}
const review = {
  template: 'pricing',
  pr: 8,
  title: '调整报价',
  reason: '更换数据源',
  owner: 'Bob',
  branch: 'London',
  version: 'draft',
  head: 'main1',
  draft_stamp: 'stamp',
  revision: 1,
  state: 'open',
  checks: 'partial',
  official: 1,
  policy,
  approvals: ['Lisa'],
  requests: [],
  blockers: [],
  rounds: [round],
}
async function click(name: string | RegExp) {
  const button = await screen.findByRole('button', { name })
  await waitFor(() => expect(button.matches(':disabled')).toBe(false))
  fireEvent.click(button)
  await waitFor(() => expect(screen.queryByText('正在核对评审…')).toBeNull())
}
const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
let net: ReturnType<typeof makeNetwork>
const sent = (name: string) =>
  net.handle.mock.calls.filter(([path]) => path.endsWith('/' + name)).map(([, opts]) => JSON.parse(String(opts.body)))
beforeEach(() => {
  history.replaceState({}, '', '/#page=config')
  net = makeNetwork()
  Object.assign(net.data, {
    session: profile,
    'config/status': { ...status, reviews: [review] },
    'config/review': review,
    'config/read': main,
    'config/folder_policy': policy,
    'config/simulate_review': { results: [{ ...paired, trial: 'trial09' }] },
  })
  const actions =
    'approve withdraw request_changes merge_review share_trial comment submit_review close_review set_policy retry_checks'
  for (const action of actions.split(' ')) net.data['config/' + action] = { pr: 8, revision: 1 }
  vi.stubGlobal(
    'confirm',
    vi.fn(() => true),
  )
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
async function openReview() {
  render(<SessionGate />)
  await click('配置 PR')
  await click(/调整报价/)
  await screen.findByLabelText('支线第 1 行添加评论')
}
it('links successful formal checks and opens shared evidence', async () => {
  await openReview()
  await screen.findByText('London close')
  await click('统一')
  await screen.findByText('09:00 → 09:30')
  await click('并排')
  await click('正式检查')
  await screen.findByText(/范围外依赖未验证/)
  await click('仅看差异')
  change('定位任务', 'verify')
  await click('关联评审')
  change('评审意见', '默认值错误')
  await click('要求修改')
  expect(sent('request_changes')[0]).toMatchObject({ trial: 'formal:1:0', message: '默认值错误' })
  await click(/共享情景 #2 · 无法求值/)
  await click(/情景 1.*正式检查/)
}, 15000)
it('keeps personal edits separate from the original formal submission', async () => {
  await openReview()
  await click('正式检查')
  await click('编辑情景')
  change('运行日期', '2026-02-27')
  change('情景标题', '伦敦月末')
  change('值 1', 'London')
  await click('添加参数')
  change('参数名 2', 'source')
  change('值 2', 'f"src-{as_of_date}"')
  await click('运行试跑')
  expect(sent('simulate_review')[0].samples).toEqual([
    {
      title: '伦敦月末',
      day: '2026-02-27',
      parameters: { portfolio: 'London' },
      expressions: { source: 'f"src-{as_of_date}"' },
    },
  ])
  await click('保存为共享情景')
  expect(sent('share_trial')[0].trial).toBe('trial09')
  expect(sent('submit_review')).toHaveLength(0)
  await click('个人试跑')
  expect(screen.getByLabelText('运行日期')).toBeTruthy()
}, 15000)
it('requires a partial-failure rationale and binds line comments and votes to the displayed round', async () => {
  await openReview()
  await click('main第 1 行添加评论')
  change('行评论', 'Check time')
  await click('发表评论')
  expect(sent('comment')[0]).toMatchObject({ side: 'before', line: 1, end_line: 1, revision: 1 })
  await click('讨论')
  expect(screen.queryByText('发表评论')).toBeNull()
  expect((screen.getByText('合并 PR') as HTMLButtonElement).disabled).toBe(true)
  change('关联情景', 'trial08')
  await click('要求修改')
  expect(sent('request_changes')[0].trial).toBe('trial08')
  await click('撤回决定')
  change('关联情景', 'formal:1:0')
  await click('批准')
  expect(sent('approve')[0].trial).toBe('formal:1:0')
  change('合并备注', '仅验收伦敦数据')
  net.data['config/merge_review'] = Error('lost')
  net.data['config/receipt'] = { pr: 8 }
  await click('合并 PR')
  await waitFor(() => expect(sent('receipt')[0].request_id).toBe(sent('merge_review')[0].request_id))
  expect(sent('merge_review')).toHaveLength(1)
  await click('刷新评审')
  await click('全部 PR')
  await click('返回模板')
}, 15000)
it('opens a saved branch and submits explicit inputs, leaving no implicit source override', async () => {
  net.data['config/status'] = status
  render(<SessionGate />)
  await click('打开 pricing.lclcfg')
  await screen.findByText('只读模式')
  net.data['config/read'] = draft
  change('当前版本', 'draft')
  await click('发起 PR')
  change('标题', '行情')
  change('变更原因', '测试默认值')
  change('运行日期', sample.day)
  await click('添加参数')
  change('参数名 1', 'portfolio')
  change('输入方式 1', '文本')
  change('值 1', 'L')
  await click('提交评审')
  await screen.findByText('London close')
  expect(sent('submit_review')[0]).toMatchObject({ samples: [sample], base: 'main1', stamp: 'stamp' })
})
it('reopens the frozen review from the graph and keeps the previous round read only', async () => {
  const pending = {
    ...review,
    pending_update: 1,
    owner: 'Alice',
    revision: 2,
    blockers: ['pending_update'],
    checks: 'failed',
    rounds: [round, { ...round, revision: 2 }],
    latest: { official: 2, source: '10:00' },
  }
  net.data['config/status'] = { ...status, reviews: [pending] }
  net.data['config/review'] = pending
  render(<SessionGate />)
  await click('打开 pricing.lclcfg')
  await click('版本与比较')
  await click('London · PR #8')
  await click('对比最新 main v2')
  expect(document.querySelector('.sourceLine code')?.textContent).toContain('10:00')
  await click('恢复原比较')
  change('评审轮次', '1')
  await screen.findByText(/旧轮次只读/)
  change('评审轮次', '2')
  await click('更新提交')
  await click(/加入正式检查/)
  fireEvent.click(screen.getAllByText('复制情景')[0])
  fireEvent.click(screen.getAllByText('移除')[2])
  await click('新增情景')
  fireEvent.click(screen.getAllByText('移除')[2])
  await click('提交评审')
  expect(sent('submit_review')[0].samples).toHaveLength(2)
  expect(sent('submit_review')[0]).toMatchObject({ pr: 8, revision: 2 })
  await click('关闭 PR')
  expect(sent('close_review')[0].pr).toBe(8)
}, 15000)
it('edits a root rule and clears both child overrides', async () => {
  render(<SessionGate />)
  await click('审批策略')
  await screen.findByText(/pricing.lclcfg · #8/)
  change('本级批准人数', '2')
  change('本级要求修改', 'false')
  await click('保存审批策略')
  expect(sent('set_policy')[0]).toMatchObject({ minimum: 2, blocking: false })
  net.data['config/folder_policy'] = { ...policy, folder_id: 'rates', local_minimum: null, local_blocking: null }
  await click('审批策略')
  await click('保存审批策略')
  expect(sent('set_policy')[1]).toMatchObject({ minimum: null, blocking: null })
})
it('allows a failed formal check to be retried and rejects malformed local inputs', async () => {
  net.data['config/review'] = { ...review, checks: 'failed', blockers: ['failed'] }
  await openReview()
  await click('重试检查')
  expect(sent('retry_checks')).toHaveLength(1)
  expect(() => parseSamples([copySample()])).toThrow()
  expect(() =>
    parseSamples([{ ...copySample(), day: sample.day, values: [{ key: 'n', mode: '数值或布尔', value: 'x' }] }]),
  ).toThrow()
  render(<SampleResult report={{ sample: {}, before: { enabled: false }, after: { enabled: false } }} />)
  expect(screen.getAllByText(/已禁用/)).toHaveLength(2)
})
