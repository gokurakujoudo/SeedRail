import React from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { ReviewDetailPanel } from '../../src/config/review_detail'
import { ReviewWorkspace } from '../../src/config/review_workspace'
import type { ReviewDetail } from '../../src/config/review_models'
import type { ConfigDesk } from '../../src/config/use_config_desk'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

const policy = { minimum: 2, blocking: true, minimum_from: 'NAV', blocking_from: 'Root' }
const approved = { sample: {}, before: { enabled: true }, after: { enabled: false } }
const round = {
  revision: 1,
  official: 3,
  source: 'enabled: False',
  before: 'enabled: True',
  cause: 'open',
  samples: [],
  checks: [
    { attempt: 1, checker: '0.0.13', results: [approved] },
    { attempt: 2, checker: '0.0.13', results: [approved] },
  ],
  events: [{ id: 11, action: 'approve', actor: 'Zoe', data: { trial: 'formal:1:0', message: '已确认收市', policy } }],
}
const review = {
  pr: 92,
  template: 'pricing',
  title: '停用伦敦交易日接续',
  revision: 1,
  checks: 'passed',
  state: 'open',
  blockers: [],
  approvals: ['Zoe', 'Mai'],
  requests: ['Lee'],
  owner: 'Tim',
  official: 3,
  policy,
  rounds: [round],
}
function buildDesk(values: Record<string, unknown>) {
  return {
    session: { principal: 'Mai' },
    catalog: { files: [{ template: 'pricing', folder_id: 'nav' }] },
    permits: () => true,
    openReview: vi.fn(),
    runAction: (execute: () => Promise<void>) => execute(),
    ...values,
  } as unknown as ConfigDesk
}

it.each([true, false])('reopens the exact historical check from a merged vote with activation %s', (activate) => {
  const data = { official: 4, activate, approvals: review.approvals }
  const event = { id: 12, actor: 'Tim', action: 'merge_review', data }
  const history = { ...review, state: 'merged', rounds: [{ ...round, events: [...round.events, event] }] }
  render(<ReviewDetailPanel desk={buildDesk({})} review={history as unknown as ReviewDetail} save={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: '讨论' }))
  expect(screen.getByText(/合并时批准人/).textContent).toContain('Zoe、Mai')
  expect(screen.getByText(/→ main v4/).textContent).toContain(activate ? '已激活' : '未激活')
  expect(screen.queryByRole('button', { name: '批准' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: /情景 1 · 已禁用/ }))
  expect(screen.getByText(/检查 #1 · Seeder/)).toBeTruthy()
  expect(screen.getByText('运行日期 —')).toBeTruthy()
})

it('associates a disabled-group check and keeps the merge pending if confirmation is declined', () => {
  const save = vi.fn().mockResolvedValue(undefined)
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  render(<ReviewDetailPanel desk={buildDesk({})} review={review as unknown as ReviewDetail} save={save} />)
  fireEvent.click(screen.getByRole('button', { name: '正式检查' }))
  fireEvent.click(screen.getByRole('button', { name: '关联评审' }))
  const select = screen.getByLabelText('关联情景') as HTMLSelectElement
  expect(select.value).toBe('formal:2:0')
  expect(select.selectedOptions[0].text).toContain('停用检查')
  expect(screen.getByText('合并后保持原激活状态')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '合并 PR' }))
  expect(confirm).toHaveBeenCalledOnce()
  expect(save).not.toHaveBeenCalled()
})

it('keeps an unresolved policy change read-only until the original receipt is recovered', async () => {
  const settings = {
    ...policy,
    folder_id: 'nav',
    stamp: 's1',
    path: '估值',
    impact: [{ template: 'prices', reviews: [] }],
  }
  const calls = vi
    .fn()
    .mockResolvedValueOnce(settings)
    .mockRejectedValueOnce(new Error('连接中断，请核对请求记录'))
    .mockRejectedValueOnce(new Error('回执暂不可用'))
    .mockResolvedValueOnce({})
  const refreshList = vi.fn()
  const failure = vi.fn()
  const desk = buildDesk({
    reviewPage: 'policy',
    folder: { folder_id: 'nav' },
    policy: true,
    refreshList,
    callConfig: calls,
    runAction: (execute: () => Promise<void>) => execute().catch(failure),
  })
  render(<ReviewWorkspace desk={desk} />)
  fireEvent.click(await screen.findByRole('button', { name: '保存审批策略' }))
  await waitFor(() => expect(failure).toHaveBeenCalledOnce())
  const key = calls.mock.calls[1][1].request_id
  expect(screen.getByText(/结果待核对/).textContent).toContain(key)
  expect(screen.getByText('保存审批策略').closest('fieldset')?.disabled).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: '查询回执' }))
  await waitFor(() => expect(refreshList).toHaveBeenCalledOnce())
  expect(calls.mock.calls.slice(2)).toEqual([
    ['receipt', { request_id: key }],
    ['receipt', { request_id: key }],
  ])
  expect(screen.queryByText(/结果待核对/)).toBeNull()
})

it('lists inactive reviews separately from drafts awaiting resubmission', () => {
  const reviews = [
    { ...review, pending_update: true },
    { ...review, pr: 93, state: 'closed' },
    { ...review, pr: 94, checks: 'partial' },
  ]
  const desk = buildDesk({ reviewPage: 'list', catalog: { reviews } })
  const page = render(<ReviewWorkspace desk={desk} />)
  expect(screen.getByText('待作者更新')).toBeTruthy()
  expect(screen.getByText('已关闭')).toBeTruthy()
  fireEvent.click(screen.getByText(/部分失败/))
  expect(desk.openReview).toHaveBeenCalledWith(94)
  page.rerender(<ReviewWorkspace desk={buildDesk({ reviewPage: 'list', busy: true, catalog: {} })} />)
  expect(screen.getByText('全部评审 · 0')).toBeTruthy()
  expect(screen.getByRole('status').textContent).toContain('正在核对')
})
