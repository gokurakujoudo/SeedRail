import React from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { SessionContext } from '../../src/desk_client'
import { SampleResult } from '../../src/config/review_samples'
import { profile } from '../monitor_fixture'
import {
  check,
  group,
  leaf,
  localKey,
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

function sample(location = locator, user = profile) {
  return (
    <SessionContext.Provider value={user}>
      <SampleResult report={raw} location={location} />
    </SessionContext.Provider>
  )
}
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const choose = (name: RegExp, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
const code = /^退出码 · fund_nav/
const local = /^假设 · fund_nav/
const market = /^假设 · market_close/

it('keeps the current assumptions across a routine identity refresh', async () => {
  const fetch = serveRules()
  const { rerender } = render(sample())
  fireEvent.click(await screen.findByText('试算这条依赖'))
  await screen.findAllByText('缺少输入，无法试算')
  choose(market, 'Success')
  await screen.findAllByText('缺少输入，无法试算')
  const calls = fetch.mock.calls.length
  rerender(sample(locator, { ...profile, expires_at: profile.expires_at + 60, rights: [...profile.rights] }))
  expect(fetch).toHaveBeenCalledTimes(calls)
  expect((screen.getByLabelText(market) as HTMLSelectElement).value).toBe('Success')
})

it('compares rule changes separately and follows a reference back to its evaluated definition', async () => {
  const fetch = serveRules()
  render(sample())
  expect(await screen.findByText(/退出码策略变化 1 项/)).toBeTruthy()
  expect(screen.getByText(/依赖要求变化 1 项/)).toBeTruthy()
  expect(JSON.parse(String(fetch.mock.calls[0][1].body))).toEqual(locator)
  expect(screen.getByText('未限制')).toBeTruthy()
  expect(screen.getByText('新增接受跳过')).toBeTruthy()
  expect(screen.queryByText('新增接受人工成功')).toBeNull()
  expect(screen.getByText('默认接受跳过')).toBeTruthy()
  expect(screen.getByText('下游定义未改')).toBeTruthy()
  click('依赖要求变化 1 项')
  expect(document.activeElement?.textContent).toContain(publish.task_id)
  click('退出码策略变化 1 项')
  expect(document.activeElement?.textContent).toContain(check.task_id)
  click('查看定义 · check_limits')
  expect((screen.getByLabelText('定位任务') as HTMLSelectElement).value).toBe(check.task_id)
  click('返回放行条件')
  expect(document.activeElement?.textContent).toContain('查看定义')
  click('被 publish_nav 引用')
  expect(document.activeElement?.textContent).toContain(publish.task_id)
  click('查看定义 · publish_nav')
  expect(screen.getByText('一致')).toBeTruthy()
})

it('posts only explicit assumptions and uses server outcomes even when the declaration is unchanged', async () => {
  const fetch = serveRules()
  const last = () => JSON.parse(String(fetch.mock.calls.at(-1)![1].body))
  render(sample())
  fireEvent.click(await screen.findByText('试算这条依赖'))
  await screen.findAllByText('缺少输入，无法试算')
  expect(last()).toEqual({ ...locator, task_id: 'publish_nav', downstream: publish.key, inputs: [] })
  expect(within(screen.getByLabelText(market)).queryByText('按时正常退出')).toBeNull()
  choose(local, 'exit')
  choose(code, '-')
  expect(screen.getByText(/请输入十进制整数/)).toBeTruthy()
  choose(code, '2')
  expect(last().inputs).toEqual([{ ...localKey, exit_code: '2' }])
  choose(market, 'Success')
  expect(last().inputs).toEqual([
    { ...localKey, exit_code: '2' },
    { ...marketKey, state: 'Success' },
  ])
  await screen.findByText('整体不满足')
  expect(screen.getByText('整体满足')).toBeTruthy()
  expect(screen.getByText('原始结果 · 失败 → 有效状态 · 失败')).toBeTruthy()
  choose(code, '9007199254740993')
  expect(last().inputs[0].exit_code).toBe('9007199254740993')
  choose(local, 'timeout')
  expect(last().inputs[0]).toEqual({ ...localKey, exception: 'timeout' })
  choose(local, 'Skipped')
  expect(screen.queryByLabelText(code)).toBeNull()
  expect(last().inputs[0]).toEqual({ ...localKey, state: 'Skipped' })
  choose(local, 'ManuallySucceeded')
  choose(market, 'Unsettled')
  expect(last().inputs).toEqual([
    { ...localKey, state: 'ManuallySucceeded' },
    { ...marketKey, state: 'Unsettled' },
  ])
  choose(market, '')
  expect(last().inputs.length).toBe(1)
  click('恢复示例')
  expect(last().inputs).toEqual([])
  click('收起试算')
  expect(document.activeElement?.textContent).toContain('试算这条依赖')
  expect(screen.queryByLabelText(local)).toBeNull()
})

it('retains each occurrence in the tree but sends a repeated key only once', async () => {
  const tree = [
    { ...group, rule: 'EXACTLY_N' as const, n: 1 },
    { ...group, path: [0], rule: 'ANY' as const },
    { ...leaf, path: [0, 0] },
    { ...leaf, path: [0, 1] },
    { ...outer, path: [1] },
  ]
  const repeated = { ...publish, conditions: tree }
  const fetch = serveRules({ ...report, before: side(check, repeated), after: side(check, repeated) })
  render(sample())
  fireEvent.click(await screen.findByText('放行条件'))
  expect(screen.getAllByText(/恰好 1 项/).length).toBeGreaterThan(0)
  click('试算这条依赖')
  expect(screen.getAllByLabelText(local)).toHaveLength(1)
  choose(local, 'Success')
  const args = JSON.parse(String(fetch.mock.calls.at(-1)![1].body))
  expect(args.inputs).toEqual([{ ...localKey, state: 'Success' }])
  await screen.findAllByText('缺少输入，无法试算')
  fireEvent.keyDown(screen.getByLabelText(local), { key: 'Escape' })
  expect(screen.queryByLabelText(local)).toBeNull()
})

it('discards stale responses when the round or viewer changes and retains the original comparison on failure', async () => {
  const fetch = serveRules()
  let finish!: (r: Response) => void
  fetch.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const { rerender } = render(sample())
  const signal = fetch.mock.calls[0][1].signal!
  rerender(sample({ ...locator, revision: 4 }, { ...profile, tab: 'other' }))
  expect(signal.aborted).toBe(true)
  await screen.findByText(/退出码策略变化/)
  await act(async () => finish(Response.json({ ...report, interpreter: 'obsolete' })))
  expect(screen.queryByText(/obsolete/)).toBeNull()
  fetch.mockResolvedValueOnce(Response.json({ ...report, revision: 3 }))
  rerender(sample({ ...locator, scenario_id: 'trial-b' }))
  await screen.findByText(/解释暂不可用/)
  expect(screen.getByText('任务定义')).toBeTruthy()
  fetch.mockResolvedValueOnce(Response.json({ code: 'unknown_review' }, { status: 404 }))
  click('重试解释')
  await screen.findByText(/原评审已不可用/)
  fetch.mockResolvedValueOnce(Response.json({ code: 'unknown_trial' }, { status: 404 }))
  click('重试解释')
  await screen.findByText(/试跑已失效/)
  fetch.mockResolvedValueOnce(Response.json({}, { status: 403 }))
  click('重试解释')
  await screen.findByText(/权限已变化/)
  expect(screen.queryByText('重试解释')).toBeNull()
})

it('clears the earlier result before a pending edit can be applied', async () => {
  const fetch = serveRules()
  render(sample())
  fireEvent.click(await screen.findByText('试算这条依赖'))
  await screen.findAllByText('缺少输入，无法试算')
  choose(local, 'Failure')
  choose(market, 'Success')
  await screen.findByText('整体满足')
  fetch.mockResolvedValueOnce(Response.json({}, { status: 422 }))
  choose(local, 'logs')
  expect(screen.queryByText('整体满足')).toBeNull()
  await screen.findByText(/核对假设/)
  click('重试解释')
  await screen.findByText('整体满足')
  fireEvent.click(screen.getByText('放行条件'))
  await waitFor(() => expect(screen.queryByLabelText(local)).toBeNull())
})
