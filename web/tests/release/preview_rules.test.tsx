import React from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { PreviewPanel } from '../../src/config/preview_panel'
import { SessionContext } from '../../src/desk_client'
import { TemporaryDesk } from '../../src/temporary_desk'
import { ReleaseTable } from '../../src/release/release_table'
import { HistoryComparison, type HistoryPlan } from '../../src/seeders/history_comparison'
import { makeNetwork, profile, receipt } from '../monitor_fixture'
import { changed, check, friday, group, leaf, localKey, outer, publish, raw, report, side } from './rule_fixture'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))

it('shows the preview policy and marks its results stale on either date or parameter edits', () => {
  const simulateGroup = vi.fn()
  const item = {
    ...raw.before,
    parameters: { portfolio: { type: 'str', display_title: '组合', default: 'UK' } },
    rule_effects: report.before,
  }
  const draw = () => <PreviewPanel report={item} busy={false} simulateGroup={simulateGroup} />
  render(draw())
  expect(screen.getAllByText('仅 0')).toHaveLength(2)
  expect(screen.queryByText('试算这条依赖')).toBeNull()
  const input = screen.getByLabelText('模拟业务日')
  fireEvent.change(input, { target: { value: '2026-12-21' } })
  expect(screen.getByText(/输入已更改/)).toBeTruthy()
  expect(screen.queryByText('放行条件')).toBeNull()
  fireEvent.change(screen.getByLabelText('组合 · str'), { target: { value: 'US' } })
  click('运行模拟')
  expect(simulateGroup).toHaveBeenCalledWith('2026-12-21', { portfolio: 'US' })
})

it('keeps unsupported and skipped evidence distinct from an execution outcome', () => {
  const unavailable = { ...side(), available: false, reason: 'skipped' }
  const { rerender } = render(<ReleaseTable before={side(check)} after={unavailable} />)
  expect(screen.getByText(/情景获准跳过/)).toBeTruthy()
  expect(screen.queryByText(/变化 0 项/)).toBeNull()
  expect(screen.getByText('仅 0')).toBeTruthy()
  rerender(
    <ReleaseTable
      before={{ ...unavailable, reason: 'disabled' }}
      after={{ ...unavailable, reason: 'preview_timeout' }}
    />,
  )
  expect(screen.getByText(/模拟超时/)).toBeTruthy()
  expect(screen.getByText(/组已禁用/)).toBeTruthy()
  rerender(
    <ReleaseTable
      after={side({
        ...check,
        seeder: true,
        skip_when: true,
        initial_state: 'Paused',
        examples: { ...check.examples, '3': 'Skipped' },
      })}
    />,
  )
  expect(screen.getByText(/接续任务/)).toBeTruthy()
  expect(screen.getByText(/先跳过/)).toBeTruthy()
  expect(screen.getByText(/返回 3/)).toBeTruthy()
})

it('summarizes allowed values outside the examples and keeps changed paths separate', () => {
  const large = '9007199254740993'
  const prior = { ...publish, allowed: ['0', '5'], conditions: [group, leaf, outer] }
  const next = {
    ...publish,
    initial_state: 'Paused',
    allowed: ['0', large],
    conditions: [
      { ...group, rule: 'AT_LEAST_N' as const, n: 1 },
      { ...leaf, required: 'Success', accepts: ['Success'] },
      { ...outer, target: { ...outer.target, as_of_date: '2026-12-21' } },
    ],
  }
  const { rerender } = render(<ReleaseTable before={side(prior)} after={side(next)} />)
  expect(screen.getByText('新增接受 ' + large)).toBeTruthy()
  expect(screen.getByText('不再接受 5')).toBeTruthy()
  expect(screen.getByText('不再接受人工成功')).toBeTruthy()
  expect(screen.getByText(/至少 1 项/)).toBeTruthy()
  expect(screen.getByText(/初始暂停/)).toBeTruthy()
  expect(screen.getByText(/目标已更换/)).toBeTruthy()
  rerender(<ReleaseTable before={side(changed, prior)} after={side({ ...check, allowed: ['2'] })} />)
  expect(screen.getByText('改为仅接受 2')).toBeTruthy()
  expect(screen.getByText('仅 main')).toBeTruthy()
})

it('never counts hidden dependencies or derives a result from a missing definition', () => {
  const hidden = { ...publish, restricted: true, conditions: [] }
  render(<ReleaseTable before={side(hidden)} after={side(publish)} />)
  expect(screen.getByText(/依赖受限/)).toBeTruthy()
  expect(screen.queryByText(/依赖要求变化|validate_prices|无依赖要求/)).toBeNull()
})

it('keeps history choices independent of additions, old keys and version comparisons', () => {
  const definition = { task_id: 'check_limits', initial_state: 'Paused', skip_when: false }
  const row = {
    day: friday,
    task: localKey.task_instance_id,
    key: 'now',
    version: 1,
    execution: null,
    decision: 'choose',
    before: definition,
    after: { ...definition, expected_exit_codes: ['0'] },
    downstream: [],
    state: 'Paused',
    rule_effects: { before: side(check), after: side(changed) },
  }
  const plan = {
    confirmation: 'ticket',
    items: [
      row,
      { ...row, key: 'new', version: null, decision: 'add', before: null },
      { ...row, key: 'old', decision: 'keep', after: null },
      { ...row, key: 'hidden', decision: 'keep', before: { ...definition, restricted: true } },
    ],
  } as unknown as HistoryPlan
  const submit = vi.fn()
  render(<HistoryComparison plan={plan} busy={false} back={vi.fn()} submit={submit} />)
  expect(screen.getByRole('button', { name: '比较可见项' })).toBeTruthy()
  click('全选')
  click('比较版本')
  expect(screen.getByText(/退出码策略变化 1 项/)).toBeTruthy()
  click('查看拟登记')
  expect(screen.queryByText('仅 0')).toBeNull()
  click('查看原登记')
  expect(screen.queryByText('未限制')).toBeNull()
  click('关闭比较')
  expect(document.activeElement?.textContent).toContain('查看原登记')
  click('核对影响 · 2 项')
  click('确认整批登记')
  expect(submit).toHaveBeenCalledWith(['now'])
  expect(plan.confirmation).toBe('ticket')
})

it('never restores a submitted command, even if the response still carries a policy', async () => {
  const net = makeNetwork()
  const path = 'temporary-tasks/previews/tmp77'
  net.data[path] = { status: 'preview', definition: { argv: ['visible.exe'] }, rule_effects: side(check) }
  const client = new QueryClient()
  render(
    <QueryClientProvider client={client}>
      <SessionContext.Provider value={profile}>
        <TemporaryDesk route={{ preview: 'tmp77' }} />
      </SessionContext.Provider>
    </QueryClientProvider>,
  )
  expect(await screen.findByText('放行条件')).toBeTruthy()
  expect(screen.getByText(/visible.exe/)).toBeTruthy()
  net.data[path] = {
    ...receipt,
    status: 'submitted',
    rule_effects: side(check),
    definition: { argv: ['must-not-appear.exe'] },
  }
  click('确认提交')
  await screen.findByRole('heading', { name: '提交记录' })
  expect(screen.queryByText('放行条件')).toBeNull()
  expect(screen.queryByText(/must-not-appear/)).toBeNull()
  expect(net.handle.mock.calls.find(([path]) => path.endsWith('/confirm'))![1].body).toEqual('{}')
})
