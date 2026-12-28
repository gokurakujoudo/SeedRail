import React, { useState } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { ProposalForm } from '../../src/config/proposal_form'
import { ReviewDecisions } from '../../src/config/review_decisions'
import { ScenarioDesk } from '../../src/config/scenario_desk'
import { listScenarios, type ReviewDetail, type ReviewRound } from '../../src/config/review_models'
import type { ConfigDesk } from '../../src/config/use_config_desk'

const exception = '净值组将于月末前首次激活，届时复核上一交易日。'
const approval = '已和估值岗核对，正式登记前先启用净值组。'
const sample = { day: '2026-12-14', title: '伦敦收盘', parameters: { portfolio: 'UK' }, skip_reason: exception }
const calendar = { group: 'market_close("UK")', version: 'publ4', official: 4 }
const latest = { enabled: true, calendar_sources: [calendar] }
const unavailable = [
  { template: 'fund_nav', task: 'carry_nav', reason: 'inactive' },
  { template: 'custody_report', task: 'verify_cash', reason: 'missing' },
  { template: 'index_feed', task: 'check_index', reason: 'disabled' },
] as const
const failed = { error: 'upstream_unavailable', unavailable: [...unavailable] }
const round: ReviewRound = {
  revision: 2,
  official: 3,
  before: 'tasks.prices.argv: ["market"]',
  source: 'tasks.prices.argv: ["backup"]',
  cause: 'resubmit',
  samples: [sample],
  events: [],
  checks: [
    {
      attempt: 2,
      status: 'skipped',
      checker: '0.0.13',
      finished: '2026-12-14T09:00:00Z',
      results: [
        { sample, before: latest, after: { ...failed, skipped: true } },
        { sample: { title: '香港收盘', day: sample.day }, before: latest, after: latest },
      ],
    },
  ],
}
const review = {
  template: 'pricing',
  pr: 28,
  checks: 'skipped',
  rounds: [round],
} as ReviewDetail
const scenarios = listScenarios(round)
const draft = { version: 'pricing.uk', stamp: 'proposal', branch: 'London' }
const file = { head: 'main3', template: review.template }
const desk = {
  template: file.template,
  catalog: { files: [file], versions: [draft] },
  file,
  opened: draft,
  runAction: (action: () => Promise<void>) => action(),
}
const button = (name: string) => screen.getByRole('button', { name })
const enter = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } })

afterEach(cleanup)

it('submits the author’s reason only with the affected London case', () => {
  const save = vi.fn().mockResolvedValue(undefined)
  render(<ProposalForm desk={desk as unknown as ConfigDesk} save={save} />)
  enter('标题', '接入伦敦净值日历')
  enter('变更原因', '将周一开市日对齐上游')
  enter('情景标题', sample.title)
  enter('运行日期', sample.day)
  enter(/跳过说明/, '  ' + exception + '  ')
  fireEvent.click(button('添加参数'))
  enter('参数名 1', 'portfolio')
  enter('输入方式 1', '文本')
  enter('值 1', 'UK')
  fireEvent.click(button('新增情景'))
  fireEvent.change(screen.getAllByLabelText('运行日期')[1], { target: { value: '2026-12-15' } })
  fireEvent.click(button('提交评审'))
  expect(save).toHaveBeenCalledWith(
    'submit_review',
    expect.objectContaining({ samples: [sample, { day: '2026-12-15', parameters: {} }] }),
  )
})

function TrialPanel({ callConfig }: { callConfig: ReturnType<typeof vi.fn> }) {
  const [selected, select] = useState(scenarios[0].id)
  return (
    <ScenarioDesk
      desk={{ ...desk, callConfig } as unknown as ConfigDesk}
      open
      participant
      act={vi.fn()}
      review={review}
      round={round}
      scenarios={scenarios}
      selected={selected}
      select={select}
    />
  )
}

it('shows skipped cases separately, with the author’s rationale and exact calendar references', () => {
  const { container } = render(<TrialPanel callConfig={vi.fn()} />)
  expect(screen.getByText(/本轮通过 1.*跳过 1/)).toBeTruthy()
  const text = container.querySelector('.scenarioBody')!.textContent!
  expect(text).toContain('已跳过')
  expect(text).toContain(exception)
  expect(text).toContain(calendar.group)
  expect(text).toContain('v4')
  for (const { template, task } of unavailable) {
    expect(text).toContain(template)
    expect(text).toContain(task)
  }
  expect(text).toContain('不存在')
  expect(text).toContain('未激活')
  expect(text).toMatch(/禁用|停用/)
})

it.each(['编辑情景', '个人试跑'])('does not carry the author’s exception into %s', async (mode) => {
  const callConfig = vi.fn().mockResolvedValue({
    results: [{ trial: 'fr', sample: { day: sample.day }, before: latest, after: failed }],
  })
  const { container } = render(<TrialPanel callConfig={callConfig} />)
  fireEvent.click(button(mode))
  enter('值 1', 'FR')
  fireEvent.click(button('运行试跑'))
  await screen.findByRole('button', { name: '保存为共享情景' })
  expect(callConfig).toHaveBeenCalledWith('simulate_review', {
    template: 'pricing',
    pr: 28,
    revision: 2,
    samples: [{ title: sample.title, day: sample.day, parameters: { portfolio: 'FR' } }],
  })
  const text = container.querySelector('.scenarioBody')!.textContent!
  expect(text).not.toContain(exception)
  expect(text).not.toContain('已跳过')
  expect(text).toContain('fund_nav')
})

it('requires an explicit approval note but permits withdrawing without endorsing a skipped case', () => {
  const act = vi.fn(async (_action: string, _data?: object, done?: () => void) => done?.())
  const setTrial = vi.fn()
  render(
    <ReviewDecisions
      review={review}
      round={round}
      voter
      merger={false}
      act={act}
      scenarios={scenarios}
      trial={scenarios[0].id}
      setTrial={setTrial}
      inspect={vi.fn()}
    />,
  )
  expect(screen.getByText(/1 项跳过/)).toBeTruthy()
  const approve = button('批准')
  expect(approve.matches(':disabled')).toBe(true)
  enter('评审意见', '   ')
  fireEvent.click(approve)
  expect(act).not.toHaveBeenCalled()
  enter('评审意见', approval)
  fireEvent.click(approve)
  expect(act.mock.calls[0].slice(0, 2)).toEqual(['approve', { message: approval, trial: 'formal:2:0' }])
  expect(setTrial).toHaveBeenCalledWith('')
  expect(approve.matches(':disabled')).toBe(true)
  fireEvent.click(button('撤回决定'))
  expect(act.mock.calls[1].slice(0, 2)).toEqual(['withdraw', { message: '', trial: '' }])
})
