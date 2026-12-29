import React from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { sendRequest, SessionContext, type ExecutionFact } from '../../src/desk_client'
import { type PairedReport } from '../../src/config/review_models'
import { type PreviewReport } from '../../src/config/config_client'
import { SampleResult } from '../../src/config/review_samples'
import { PreviewPanel } from '../../src/config/preview_panel'
import { TaskDefinition } from '../../src/task_definition'
import { DefinitionDiff } from '../../src/version_comparison'
import { buildTask, TemporaryDesk } from '../../src/temporary_desk'
import { makeNetwork, profile, taskKey } from '../monitor_fixture'
import { check, locator, publish, report as rules, serveRules, side as ruleSide } from './rule_fixture'

const before = '9007199254740992'
const after = '9007199254740993'
const giant = '-1' + '0'.repeat(320) + '1'
const original = '{"task_id":"publish_nav","expected_exit_codes":[' + before + ']}'
const candidate = original.replace(before, after)
const side = (task: string) =>
  '{"enabled":true,"preview":{"group":"UK","date":"2026-12-18","parameters":{},"tasks":[' + task + ']}}'
function respond(body: string) {
  const network = vi.fn(async (_name: string, _options: RequestInit) => new Response(body))
  vi.stubGlobal('fetch', network)
  return network
}
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it.each(['config/review', 'config/simulate_review'])('keeps adjacent exit codes distinct in %s', async (path) => {
  respond('{"sample":{},"before":' + side(original) + ',"after":' + side(candidate) + '}')
  const report = await sendRequest<PairedReport>(path, profile, {})
  const { container } = render(<SampleResult report={report} />)
  expect(screen.queryByText('两侧任务定义一致')).toBeNull()
  expect(screen.getByText('已修改')).toBeTruthy()
  expect(container.querySelector('[data-side="before"][data-change="true"] code')?.textContent).toContain(before)
  expect(container.querySelector('[data-side="after"][data-change="true"] code')?.textContent).toContain(after)
})

it('agrees with the server explanation when the downstream code changes by one', async () => {
  respond('{"sample":{},"before":' + side(original) + ',"after":' + side(candidate) + '}')
  const report = await sendRequest<PairedReport>('config/review', profile, {})
  const scenario = (code: string) => ruleSide(check, { ...publish, allowed: [code] })
  serveRules({ ...rules, before: scenario(before), after: scenario(after) })
  render(
    <SessionContext.Provider value={profile}>
      <SampleResult report={report} location={locator} />
    </SessionContext.Provider>,
  )
  await screen.findByText('新增接受 ' + after)
  expect(screen.getByText('不再接受 ' + before)).toBeTruthy()
  expect(screen.queryByText('下游定义未改')).toBeNull()
  expect(screen.getByText('已修改')).toBeTruthy()
})

it('keeps the JSON type and digits in a single preview, including negative codes beyond floating point range', async () => {
  const literal = JSON.stringify(['--help', '"expected_exit_codes":[' + after + ']', 'a\\b', giant])
  respond(side('{"task_id":"check_limits","argv":' + literal + ',"expected_exit_codes":[0,' + giant + ']}'))
  const report = await sendRequest<PreviewReport>('config/preview', profile, {})
  const { container } = render(<PreviewPanel report={report} busy={false} simulateGroup={vi.fn()} />)
  expect(report.preview!.tasks[0].argv).toEqual(JSON.parse(literal))
  expect(container.querySelector('pre')!.textContent).toMatch(new RegExp('0,\\s*' + giant + '\\s*\\]'))
})

it('compares exact values during registration without changing the confirmation', async () => {
  const data = '{"confirmation":"same","before":' + original + ',"after":' + candidate + '}'
  const network = respond(data)
  const plan = await sendRequest<{ confirmation: string; before: object; after: object }>(
    'seeders/history',
    profile,
    {},
  )
  render(<DefinitionDiff before={plan.before} after={plan.after} leftLabel="当前" rightLabel="拟登记" />)
  expect(screen.getByText('期待退出码')).toBeTruthy()
  expect(screen.getByText(new RegExp('\\[\\s*' + before + '\\s*\\]'))).toBeTruthy()
  expect(screen.getByText(new RegExp('\\[\\s*' + after + '\\s*\\]'))).toBeTruthy()
  await sendRequest('seeders/history', profile, { confirmation: plan.confirmation, selected: ['today'] })
  expect(network.mock.calls[1][1].body).toBe('{"confirmation":"same","selected":["today"]}')
})

it('preserves a pasted code without converting argument text or changing the confirmation payload', async () => {
  const args = ['check.exe', after, '"quoted"', '__seedrail_integer__', '[$0]', '🌕']
  const data = new FormData()
  const codes = '[0,' + after + ',' + giant + ']'
  data.set('expected_exit_codes', codes)
  const body = buildTask(data, args)
  const network = respond('{"status":"preview","definition":{"expected_exit_codes":' + codes + '}}')
  await sendRequest('temporary-tasks/preview', profile, body)
  expect(network.mock.calls[0][1].body).toBe(
    '{"argv":' + JSON.stringify(args) + ',"expected_exit_codes":' + codes + '}',
  )
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SessionContext.Provider value={profile}>
        <TemporaryDesk route={{ preview: 'saved' }} />
      </SessionContext.Provider>
    </QueryClientProvider>,
  )
  const raw = (await screen.findByText(/expected_exit_codes/)).textContent
  expect(raw).toContain(after + ',')
  expect(raw).toContain(giant)
  await sendRequest('temporary-tasks/previews/saved/confirm', profile, {})
  expect(network.mock.calls.at(-1)![1].body).toBe('{}')
})

it.each(['executions?source=s', 'executions/42'])('shows the original code on %s', async (path) => {
  respond('{"definition":' + candidate.replace('"task_id"', '"parameters":{},"task_id"') + '}')
  const run = await sendRequest<ExecutionFact>(path, profile)
  render(<TaskDefinition run={run} source="s" />)
  expect(screen.getByText('[' + after + ']')).toBeTruthy()
})

it('fills in the code when copying a failed execution without sending a new command', async () => {
  const network = makeNetwork()
  const execution = {
    key: taskKey,
    source: 'run-a',
    repair: { source: 'run-a', execution_id: 42, state: 'Failure', latest_id: 42, correction_count: 0 },
    definition: { scope: [''], argv: ['check.exe'], expected_exit_codes: [0] },
  }
  network.data['executions/42'] = new Response(JSON.stringify(execution).replace('[0]', '[' + after + ']'))
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SessionContext.Provider value={profile}>
        <TemporaryDesk route={{ repair: '42', source: 'run-a' }} />
      </SessionContext.Provider>
    </QueryClientProvider>,
  )
  const input = await screen.findByLabelText<HTMLInputElement>('期待退出码')
  expect(input.value).toBe('[' + after + ']')
  expect(network.handle.mock.calls.some(([path]) => path.endsWith('/preview'))).toBe(false)
})

it('preserves null, empty lists, small numbers, unrelated values and user strings', async () => {
  const payload = [
    { expected_exit_codes: null },
    { expected_exit_codes: [] },
    { expected_exit_codes: [2, -3, Number.MAX_SAFE_INTEGER] },
    { expected_exit_codes: [after] },
    { expected_exit_codes: [2.3e-8] },
    { known: 'expected_exit_codes', other: [after, before] },
  ]
  respond(JSON.stringify(payload))
  expect(await sendRequest('config/preview', profile, {})).toEqual(payload)
  const form = new FormData()
  form.set('expected_exit_codes', '[1,' + after + ',]')
  expect(() => buildTask(form, [])).toThrow('expected_exit_codes 的 JSON 格式有误')
  form.set('expected_exit_codes', 'null')
  expect(buildTask(form, [])).toEqual({ argv: [], expected_exit_codes: null })
})
