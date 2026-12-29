import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { SessionGate } from '../src/session_gate'
import { initialRun, logTime, makeNetwork, observed, receipt, taskRow } from './monitor_fixture'
import { DefinitionDiff, VersionComparison } from '../src/version_comparison'

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
const click = async (name: string) => fireEvent.click(await screen.findByRole('button', { name }))
const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })

function showTask(temporary = false) {
  const net = makeNetwork()
  const runs = [0, 2, 3].map((version, index) => ({
    ...initialRun,
    execution_id: index + 1,
    version,
    version_created_at: logTime,
    version_origin: version === 3 ? 'priority' : temporary ? 'temporary' : 'seed',
    ...(temporary
      ? { priority_summary: { priority: index + 2000 } }
      : {
          definition: {
            priority: index + 3000,
            template: 'nav',
            task_id: 'check',
            parameters: { source: index ? 'trade' : 'book' },
            argv: ['close', String(version)],
          },
        }),
  }))
  net.data['instances/detail'] = {
    ...taskRow,
    version: 3,
    priority: temporary ? 2002 : 3002,
    latest_id: 4,
    active_id: temporary ? 4 : null,
    owner: temporary ? 'Alice' : null,
    actions: [temporary ? 'mark_as_ready' : 'force_rerun'],
    state: temporary ? 'Paused' : 'Failure',
  }
  const latest = { ...runs[2], execution_id: 4, execution_number: 2 }
  const paused = {
    ...latest,
    state: 'Paused',
    worker: null,
    assignments: [],
    started_at: null,
    finished_at: null,
    exit_code: null,
  }
  net.data.executions = { ...observed, items: [...runs, temporary ? paused : latest] }
  history.replaceState({}, '', '/#page=tasks&id=valuation.A&date=2026-02-09&source=run-a')
  render(<SessionGate />)
  return net
}

it('compares authorized attempt versions once each and leaves the selected execution intact', async () => {
  const versions = [0, 2, 3].map((version, index) => ({
    ...initialRun,
    execution_id: index + 1,
    version,
    version_created_at: logTime,
    stop_pending: false,
    version_origin: version === 3 ? 'priority' : 'seed',
    definition: {
      priority: index + 3000,
      template: 'nav',
      task_id: 'check',
      parameters: { source: index ? 'trade' : 'book' },
      argv: ['close', String(version)],
    },
  }))
  const view = render(<VersionComparison runs={[...versions, versions[2]]} task={taskRow.key} />)
  await click('比较版本')
  const dialog = within(screen.getByRole('dialog'))
  const left = dialog.getByLabelText('左侧版本') as HTMLSelectElement
  expect([...left.options].map((o) => o.value)).toEqual(['0', '2', '3'])
  expect(left.value).toBe('2')
  expect(dialog.getByText('3002')).toBeTruthy()
  await click('交换版本')
  expect(left.value).toBe('3')
  change('右侧版本', '0')
  expect(dialog.getByText('book')).toBeTruthy()
  change('左侧版本', '2')
  fireEvent.click(dialog.getByLabelText('仅看差异'))
  expect(dialog.getAllByText('check').length).toBe(2)
  await click('关闭比较')
  expect(screen.queryByRole('dialog')).toBeNull()
  view.rerender(<VersionComparison runs={[versions[2]]} task={taskRow.key} />)
  expect(screen.queryByText('比较版本')).toBeNull()
})

it('sends an explicit zero for a fresh forced version and never promises a retry', async () => {
  const net = showTask()
  await click('强制一次')
  change('临时优先级', '0')
  expect(screen.getByText(/新建 v4/)).toBeTruthy()
  expect(screen.getByRole('dialog').textContent).toContain('不自动重试')
  fireEvent.click(screen.getByLabelText('已核对重复写入风险'))
  await click('确认强制一次')
  await waitFor(() =>
    expect(net.handle.mock.calls.find(([p, o]) => p.endsWith('operations') && o.method === 'POST')?.[1].body).toContain(
      '"priority":0',
    ),
  )
})

it('keeps a temporary command private and limits priority changes on a paused attempt', async () => {
  showTask(true)
  await click('比较版本')
  expect(screen.getByText('2002')).toBeTruthy()
  await click('关闭比较')
  await click('直接放行')
  const input = screen.getByLabelText('临时优先级') as HTMLInputElement
  expect([input.min, input.max]).toEqual(['1000', '8000'])
  change('临时优先级', '8001')
  expect((screen.getByText('确认直接放行') as HTMLButtonElement).disabled).toBe(true)
  change('临时优先级', '8000')
  expect(screen.getByText(/旧执行记为 Error/)).toBeTruthy()
  await click('返回')
})

it('explains a temporary priority in the request receipt', async () => {
  const net = makeNetwork()
  net.data['operations/retry'] = { ...receipt, previous_priority: 3000, priority: 0, remaining_retries: 0 }
  history.replaceState({}, '', '/#page=requests&request=retry')
  render(<SessionGate />)
  expect(await screen.findByText(/3000 → 0/)).toBeTruthy()
})

it('shows equivalent definitions, suppresses unavailable dependencies on both sides and formats dates', () => {
  const input = { not_before: logTime, depends: { private: true }, parameters: { source: 'trade' }, tags: ['market'] }
  render(
    <DefinitionDiff
      before={input}
      after={{ ...input, restricted: true, depends: null }}
      leftLabel="v3"
      rightLabel="候选"
    />,
  )
  expect(screen.getByText(/无可见差异/)).toBeTruthy()
  fireEvent.click(screen.getByLabelText('仅看差异'))
  expect(document.body.textContent).not.toContain('private')
  expect(screen.getAllByText(new Date(logTime).toLocaleString('zh-CN', { hour12: false })).length).toBe(2)
})

it('distinguishes a removed parameter from an unavailable credential', () => {
  render(
    <DefinitionDiff
      before={{ parameters: { old: 'LON' }, deadline: null, env: { USER: 'secret' } }}
      after={{ parameters: { new: 'AMS' }, deadline: logTime }}
      leftLabel="v1"
      rightLabel="v2"
    />,
  )
  expect(screen.getByText('AMS')).toBeTruthy()
  expect(screen.getByText('LON')).toBeTruthy()
  expect(document.body.textContent).not.toContain('secret')
})

it('shows an explicit default for the one-off draft without borrowing the formal range', async () => {
  makeNetwork()
  history.replaceState({}, '', '/#page=new')
  render(<SessionGate />)
  const field = (await screen.findByPlaceholderText('默认 2000 · 1000–8000')) as HTMLInputElement
  expect([field.min, field.max]).toEqual(['1000', '8000'])
})
