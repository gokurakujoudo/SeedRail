import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { PreviewPanel } from '../../src/config/preview_panel'
import { ReviewDetailPanel } from '../../src/config/review_detail'
import type { ReviewDetail } from '../../src/config/review_models'
import { SampleResult } from '../../src/config/review_samples'
import type { ConfigDesk } from '../../src/config/use_config_desk'
import { SessionContext } from '../../src/desk_client'
import { isRuleSide } from '../../src/release/rule_validation'
import { HistoryDefinition } from '../../src/seeders/history_definition'
import { TemporaryDesk } from '../../src/temporary_desk'
import { makeNetwork, profile } from '../monitor_fixture'
import {
  check,
  friday,
  group,
  leaf,
  localKey,
  locator,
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

const unavailable = '解释暂不可用，仍可核对原始定义。'
const withTask = (patch: object) => ({ ...side(), tasks: [{ ...check, ...patch }] })
const withRows = (...conditions: unknown[]) => withTask({ conditions })
const withLeaf = (patch: object) => withRows({ ...leaf, ...patch })

it.each(['before', 'after'])('keeps both definitions readable when HTTP 200 omits %s task fields', async (name) => {
  const fetch = serveRules()
  fetch.mockResolvedValueOnce(Response.json({ ...report, [name]: { ...side(), tasks: [{ task_id: 'x' }] } }))
  render(
    <SessionContext.Provider value={profile}>
      <SampleResult report={raw} location={locator} />
    </SessionContext.Provider>,
  )
  expect(await screen.findByText(unavailable)).toBeTruthy()
  expect(screen.queryByText('放行条件')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '仅看差异' }))
  for (const side of ['before', 'after']) {
    const lines = document.querySelectorAll('.sourceLine[data-side="' + side + '"]')
    expect([...lines].some((line) => line.textContent?.includes('check.exe'))).toBe(true)
  }
  const picker = screen.getByLabelText('定位任务') as HTMLSelectElement
  fireEvent.change(picker, { target: { value: publish.task_id } })
  fireEvent.click(screen.getByRole('button', { name: '重试解释' }))
  expect(await screen.findByText('放行条件')).toBeTruthy()
  expect(picker.value).toBe(publish.task_id)
  expect(fetch).toHaveBeenCalledTimes(2)
})

it.each(['failed', 'passed'])(
  'preserves a %s review and its draft comment when an explanation fails',
  async (checks) => {
    const round = {
      revision: 1,
      official: 3,
      before: 'enabled: True',
      source: 'enabled: False',
      cause: 'open',
      samples: [],
      events: [],
      checks: [{ attempt: 2, checker: '0.0.14', status: checks, finished: '2026-12-18T09:00:00Z', results: [raw] }],
    }
    const review = {
      pr: locator.pr,
      revision: 1,
      template: 'fund_nav',
      owner: 'Bob',
      state: 'open',
      checks,
      blockers: checks === 'failed' ? ['failed'] : [],
      approvals: [],
      requests: [],
      policy: { minimum: 1, blocking: true, minimum_from: 'NAV', blocking_from: 'Root' },
      rounds: [round],
    } as unknown as ReviewDetail
    const desk = {
      session: profile,
      catalog: { files: [{ template: review.template, folder_id: 'nav' }] },
      permits: () => true,
    } as unknown as ConfigDesk
    const save = vi.fn()
    serveRules().mockResolvedValueOnce(Response.json({ ...report, revision: 1, after: withLeaf({ accepts: null }) }))
    render(
      <SessionContext.Provider value={profile}>
        <ReviewDetailPanel desk={desk} review={review} save={save} />
      </SessionContext.Provider>,
    )
    const button = (name: string) => screen.getByRole('button', { name })
    fireEvent.click(button('讨论'))
    const message = '核对收盘日历'
    fireEvent.change(screen.getByLabelText('评审意见'), { target: { value: message } })
    fireEvent.click(button('正式检查'))
    expect(await screen.findByText(unavailable)).toBeTruthy()
    fireEvent.click(button('关联评审'))
    expect(screen.getByDisplayValue(message)).toBeTruthy()
    expect(button('批准').hasAttribute('disabled')).toBe(checks === 'failed')
    expect(button('合并 PR').hasAttribute('disabled')).toBe(checks === 'failed')
    expect(save).not.toHaveBeenCalled()
  },
)

it('keeps the original simulation and allows another run with malformed evidence', () => {
  const simulate = vi.fn()
  const broken = side({ ...publish, conditions: [{ ...leaf, target: undefined }] })
  render(<PreviewPanel report={{ ...raw.before, rule_effects: broken }} busy={false} simulateGroup={simulate} />)
  expect(screen.getByText(unavailable)).toBeTruthy()
  expect(screen.getByText(/check\.exe/)).toBeTruthy()
  expect(simulate).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('模拟业务日'), { target: { value: friday } })
  fireEvent.click(screen.getByRole('button', { name: '运行模拟' }))
  expect(simulate).toHaveBeenCalledWith(friday, {})
})

it('keeps registration versions and the close action when a frozen policy has an unsupported format', () => {
  const close = vi.fn()
  const definition = { task_id: check.task_id, initial_state: 'Paused', skip_when: false }
  const focus = {
    day: friday,
    task: localKey.task_instance_id,
    key: 'now',
    version: 1,
    state: 'Paused',
    updated: friday,
    execution: null,
    worker: null,
    requires_worker_stop: false,
    current_priority: 3000,
    latest_ever_dispatched: false,
    same: false,
    decision: 'choose' as const,
    reason: '',
    downstream: [],
    before: { ...definition, argv: ['before.exe'] },
    after: { ...definition, argv: ['after.exe'] },
    rule_effects: { before: { ...side(check), format_version: 2 }, after: side(check) },
  }
  render(<HistoryDefinition focus={focus} close={close} />)
  expect(screen.getByText(unavailable)).toBeTruthy()
  expect(screen.getByRole('cell', { name: /before\.exe/ })).toBeTruthy()
  expect(screen.getByRole('cell', { name: /after\.exe/ })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '关闭比较' }))
  expect(close).toHaveBeenCalledOnce()
})

it('leaves a temporary command visible for confirmation and never auto-submits it', async () => {
  const net = makeNetwork()
  net.data['temporary-tasks/previews/tmp77'] = {
    status: 'preview',
    definition: { argv: ['visible.exe'] },
    rule_effects: side({ ...check, examples: {} }),
  }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SessionContext.Provider value={profile}>
        <TemporaryDesk route={{ preview: 'tmp77' }} />
      </SessionContext.Provider>
    </QueryClientProvider>,
  )
  expect(await screen.findByText(unavailable)).toBeTruthy()
  expect(screen.getByText(/visible\.exe/)).toBeTruthy()
  expect(screen.getByRole('button', { name: '确认提交' }).hasAttribute('disabled')).toBe(false)
  expect(net.handle.mock.calls.some(([path]) => path.endsWith('/confirm'))).toBe(false)
})

it('accepts frozen and embedded policies, repeated references and early group verdicts', () => {
  const exact = { ...group, rule: 'EXACTLY_N', n: 0 }
  const valid = [
    report.before,
    report.after,
    { ...side(), available: false, reason: 'skipped', format_version: 1, interpreter: '0.0.15' },
    { ...side(check), verdict: 'IMPOSSIBLE', settled: false },
    { ...side(publish), verdict: 'SATISFIED', settled: true },
    withTask({ initial_state: 'Paused', allowed: ['-2', '9007199254740993'] }),
    withTask({ restricted: true }),
    withRows(exact, leaf, { ...leaf, path: [1] }),
    withRows({ ...group, rule: 'ANY' }, outer),
    withRows({ ...group, rule: 'AT_LEAST_N', n: 1 }, leaf),
    withLeaf({ required: ['Cancelled', 'Abolished'] }),
    withLeaf({
      required: 'FailureGroup',
      accepts: ['Failure', 'Error', 'Overdue', 'Abolished'],
      outcome: 'Error',
      effective_state: 'Error',
      verdict: 'SATISFIED',
      settled: true,
    }),
    withLeaf({ required: 'Skipped', effective_state: 'Interrupted', verdict: 'WAITING', settled: false }),
    withLeaf({ outcome: null, effective_state: null }),
  ]
  for (const value of valid) expect(isRuleSide(value), JSON.stringify(value)).toBe(true)
})

it('rejects unknown formats, ambiguous task identities and incomplete decisions', () => {
  const invalid = [
    null,
    [],
    { ...side(), format_version: 0 },
    { ...side(), interpreter: {} },
    { ...side(), available: 'false' },
    { ...side(check), available: false, reason: 'skipped' },
    { ...side(), available: false },
    { ...side(), available: false, reason: 'skipped', verdict: 'WAITING', settled: false },
    { ...side(), reason: 'constructor' },
    { ...side(), reason: {} },
    { ...side(), verdict: 'FAILED', settled: true },
    { ...side(), verdict: 'WAITING', settled: true },
    { ...side(), verdict: 'SATISFIED', settled: null },
    { ...side(), settled: false },
    { ...side(), tasks: null },
    { ...side(), tasks: [null] },
    side(check, { ...publish, key: check.key }),
    side(check, { ...publish, task_id: check.task_id }),
    withTask({ task_id: ' ' }),
    withTask({ index: -1 }),
    withTask({ key: { ...localKey, task_instance_id: '' } }),
    withTask({ key: { ...localKey, as_of_date: '2026-02-30' } }),
    withTask({ key: { ...localKey, as_of_date: '2026-12-01T00:00:00Z' } }),
    withTask({ key: { ...localKey, as_of_date: '2026-13-01' } }),
    withTask({ allowed: [] }),
    withTask({ allowed: [0] }),
    withTask({ allowed: ['NaN'] }),
    withTask({ examples: null }),
    withTask({ examples: { ...check.examples, '99': 'Running' } }),
    withTask({ initial_state: 'Running' }),
    withTask({ seeder: 1 }),
    withTask({ skip_when: 'false' }),
    withTask({ restricted: null }),
    withTask({ restricted: true, conditions: [leaf] }),
    withTask({ conditions: {} }),
  ]
  for (const value of invalid) expect(isRuleSide(value), JSON.stringify(value)).toBe(false)
})

it('rejects missing leaf evidence and malformed group operators before rendering', () => {
  const invalid = [
    withRows(null),
    withRows(group, leaf, leaf),
    withRows(leaf, outer),
    withRows({ ...leaf, path: [] }, outer),
    withRows({ ...group, rule: 'NONE' }, leaf),
    withRows({ ...group, n: 1 }, leaf),
    withRows({ ...group, rule: 'EXACTLY_N', n: -1 }, leaf),
    withRows({ ...group, rule: 'EXACTLY_N', n: 0, verdict: 'SATISFIED', settled: false }, leaf),
    withRows({ ...group, rule: 'AT_LEAST_N', n: 2 }, leaf),
    withRows({ ...group, target: localKey }, leaf),
    withRows(group),
    withLeaf({ n: 1 }),
    withLeaf({ path: '0' }),
    withLeaf({ path: [1.5] }),
    withLeaf({ local: null }),
    withLeaf({ target: null }),
    withLeaf({ accepts: [] }),
    withLeaf({ accepts: ['Interrupted'] }),
    withLeaf({ required: undefined }),
    withLeaf({ required: ['Running'] }),
    withLeaf({ outcome: 'ManuallySucceeded' }),
    withLeaf({ effective_state: '__proto__' }),
    withLeaf({ verdict: 'IMPOSSIBLE' }),
    withLeaf({ verdict: 'SATISFIED', settled: false }),
  ]
  for (const value of invalid) expect(isRuleSide(value), JSON.stringify(value)).toBe(false)
})
