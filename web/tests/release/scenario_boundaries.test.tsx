import React, { useState } from 'react'
import { afterEach, it, expect, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { SessionContext } from '../../src/desk_client'
import { listScenarios, type ReviewDetail, type ReviewRound } from '../../src/config/review_models'
import { ScenarioDesk } from '../../src/config/scenario_desk'
import type { ConfigDesk } from '../../src/config/use_config_desk'
import { ReleaseTable } from '../../src/release/release_table'
import { collectTargets, exitChanges, explainReason, pairTasks, stateName } from '../../src/release/rule_model'
import { profile } from '../monitor_fixture'
import {
  check,
  changed,
  group,
  leaf,
  locator,
  marketKey,
  outer,
  publish,
  raw,
  report,
  serveRules,
  side,
} from './rule_fixture'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const select = (name: RegExp, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
const round = {
  revision: 3,
  samples: [raw.sample],
  checks: [1, 2].map((attempt) => ({ attempt, checker: '0.0.14', results: [raw] })),
  events: [{ id: 7, actor: 'Bob', data: { trial: 'shared', result: raw } }],
} as unknown as ReviewRound
const review = { pr: 18, template: 'fund_nav' } as ReviewDetail
const trial = { results: [{ ...raw, trial: 'mine' }] }
const scenarios = listScenarios(round)

function Desk({ active, desk }: { active: boolean; desk: ConfigDesk }) {
  const [selected, change] = useState(scenarios[0].id)
  return (
    <SessionContext.Provider value={profile}>
      <ScenarioDesk
        open
        participant
        active={active}
        desk={desk}
        round={round}
        review={review}
        scenarios={scenarios}
        act={vi.fn()}
        selected={selected}
        select={change}
      />
    </SessionContext.Provider>
  )
}

it('reads the chosen historical, shared or private snapshot only while the checks tab is visible', async () => {
  const fetch = serveRules()
  const callConfig = vi.fn().mockResolvedValue(trial)
  const desk = { callConfig, runAction: (fn: () => unknown) => fn() } as unknown as ConfigDesk
  const { rerender } = render(<Desk desk={desk} active={false} />)
  expect(fetch).not.toHaveBeenCalled()
  const last = () => JSON.parse(String(fetch.mock.calls.at(-1)![1].body))
  rerender(<Desk desk={desk} active />)
  await screen.findByText('试算这条依赖')
  expect(last()).toEqual(locator)
  click('试算这条依赖')
  select(/^假设 · fund_nav/, 'exit')
  click(/历史检查 #1/)
  await screen.findByText('试算这条依赖')
  expect(last()).toEqual({ ...locator, scenario_id: 'formal:1:0' })
  expect(screen.queryByLabelText(/^假设/)).toBeNull()
  click(/共享情景 #7/)
  await screen.findByText('试算这条依赖')
  expect(last()).toEqual({ ...locator, scenario_id: 'shared' })
  click('个人试跑')
  expect(screen.queryByText('放行条件')).toBeNull()
  let release!: (result: typeof trial) => void
  callConfig.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        release = resolve
      }),
  )
  click('运行试跑')
  select(/^情景标题/, '例外日')
  await act(async () => release(trial))
  expect(screen.queryByText('保存为共享情景')).toBeNull()
  callConfig.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        release = resolve
      }),
  )
  click('运行试跑')
  rerender(<Desk desk={desk} active={false} />)
  await act(async () => release(trial))
  rerender(<Desk desk={desk} active />)
  expect(screen.queryByText('保存为共享情景')).toBeNull()
  click('运行试跑')
  await screen.findByText('试算这条依赖')
  expect(last()).toEqual({ ...locator, scenario_id: 'mine' })
  expect(callConfig.mock.calls.at(-1)![1].samples).toEqual([{ day: raw.sample.day, title: '例外日', parameters: {} }])
  select(/^情景标题/, '下一次')
  expect(screen.queryByText('放行条件')).toBeNull()
  expect(screen.queryByText('保存为共享情景')).toBeNull()
})

it('distinguishes an unsettled assumption and a missing outcome, including a failed opposite side', async () => {
  const waiting = { ...outer, verdict: 'WAITING' as const, settled: false }
  const unavailable = { ...side(), available: false, reason: 'invalid_expression' }
  const visible = { ...publish, conditions: [waiting] }
  const fetch = serveRules()
  render(
    <SessionContext.Provider value={profile}>
      <ReleaseTable location={locator} before={side(visible)} after={unavailable} />
    </SessionContext.Provider>,
  )
  expect(screen.queryByText(/变化 0 项/)).toBeNull()
  click('试算这条依赖')
  const key = /^假设 · market_close/
  await screen.findAllByText('缺少输入，无法试算')
  fetch.mockResolvedValueOnce(
    Response.json({
      ...report,
      task_id: publish.task_id,
      downstream: publish.key,
      before: { ...side(visible), verdict: 'WAITING', settled: false },
      after: unavailable,
    }),
  )
  select(key, 'Unsettled')
  await screen.findByText('整体仍等待')
  expect(screen.getByText('原始结果 · 未假设 → 有效状态 · 尚未结算')).toBeTruthy()
  expect(screen.getByText('仍有未结算项')).toBeTruthy()
  expect(screen.getByText('表达式或返回类型错误')).toBeTruthy()
  fireEvent.keyDown(screen.getByLabelText(key), { key: 'Tab' })
  click(publish.task_id)
  expect(screen.queryByLabelText(key)).toBeNull()
  click(publish.task_id)
  expect(screen.getByText('试算这条依赖')).toBeTruthy()
})

it('keeps added and removed identities separate and gives mixed-scope inputs no process controls', async () => {
  const next = {
    ...publish,
    key: { ...publish.key, as_of_date: '2026-12-21' },
    conditions: [group, { ...leaf, local: false }, outer],
  }
  const long = { ...check, allowed: Array.from({ length: 30 }, (_, i) => String(i)) }
  const data = { ...report, before: side(check, publish), after: side(long, next) }
  const fetch = serveRules(data)
  const last = () => JSON.parse(String(fetch.mock.calls.at(-1)![1].body))
  render(
    <SessionContext.Provider value={profile}>
      <ReleaseTable before={data.before} after={data.after} location={locator} />
    </SessionContext.Provider>,
  )
  expect(screen.getByText('仅 支线')).toBeTruthy()
  expect(screen.getByText('仅 main')).toBeTruthy()
  expect(screen.getByText('查看全部允许码')).toBeTruthy()
  click('放行条件')
  click('仅单侧有定义 2 项')
  expect(document.activeElement?.textContent).toBe(publish.task_id)
  fireEvent.click(screen.getAllByText('试算这条依赖')[0])
  await screen.findAllByText('缺少输入，无法试算')
  const local = screen.getByLabelText(/^假设 · fund_nav/)
  expect(last().downstream).toEqual(publish.key)
  expect(within(local).getByText('按时正常退出')).toBeTruthy()
  select(/^假设 · fund_nav/, 'ManuallySucceeded')
  fireEvent.click(screen.getByText('试算这条依赖'))
  expect(last().downstream).toEqual(next.key)
  expect(within(screen.getByLabelText(/^假设 · fund_nav/)).queryByText('按时正常退出')).toBeNull()
  expect((screen.getByLabelText(/^假设 · fund_nav/) as HTMLSelectElement).value).toBe('')
  await screen.findAllByText('缺少输入，无法试算')
})

it('compares changed paths without assigning a new meaning to server outcomes', () => {
  const prior = { ...publish, conditions: [group, leaf] }
  const next = { ...publish, conditions: [group, outer] }
  const [entry] = pairTasks({ before: side(prior), after: side(next) })
  expect([...entry.changed]).toEqual([
    ['1', ['移除条件']],
    ['2', ['新增条件']],
  ])
  expect(collectTargets([next])).toEqual([{ target: marketKey, local: false }])
  expect(exitChanges(changed.allowed, null)).toEqual([])
  expect(exitChanges(['0', '2'], ['2', '0'])).toEqual([])
  expect(explainReason('too_large')).toContain('解释结果过大')
  expect(explainReason('unknown_version')).toContain('unknown_version')
  expect(explainReason(null)).toBe('缺少判定依据')
  expect(stateName('NewState')).toBe('NewState')
})
