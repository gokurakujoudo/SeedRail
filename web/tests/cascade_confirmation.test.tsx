import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { SessionContext } from '../src/desk_client'
import { CascadeLauncher } from '../src/recovery/cascade_workspace'
import { matchesRequirement, describeRequirement } from '../src/desk_client'
import { ExecutionOutcome } from '../src/execution_outcome'
import { makeNetwork, observed, profile, taskKey, logTime } from './monitor_fixture'

const quote = {
  id: 8,
  key: taskKey,
  version: 1,
  execution_number: 1,
  state: 'Abolished',
  parents: [],
  actual: [],
  action: 'new',
  deadline: '2040-02-09T09:00:00Z',
}
const nav = {
  ...quote,
  id: 9,
  key: { ...taskKey, task_instance_id: 'publish.nav' },
  state: 'Success',
  parents: [8],
  actual: [8],
  current_actual: [],
  inputs: [
    {
      parent_id: 8,
      key: taskKey,
      execution_id: 8,
      execution_number: 1,
      task_instance_version: 1,
      state: 'Success',
      correction_count: 0,
    },
  ],
  conditions: 8,
}
const click = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }))
async function openReview(source = nav) {
  const network = makeNetwork()
  network.data['cascades/preview'] = { ...observed, roots: [8], items: [quote, source], missing: [], token: 'quoted' }
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SessionContext.Provider value={profile}>
        <CascadeLauncher task={taskKey} source={observed.source} disabled={false} />
      </SessionContext.Provider>
    </QueryClientProvider>,
  )
  await click('级联重跑')
  await click('预览影响')
  await click(/^publish.nav ·/)
  await click('核对 2 项')
  return network
}
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('keeps the recovery list intact when inspecting NAV and applies a selection immediately', async () => {
  await openReview()
  await click('返回调整')
  const visit = vi.fn()
  vi.stubGlobal('open', () => ({ opener: null, location: { replace: visit } }))
  const button = screen.getByRole('button', { name: /^publish.nav ·/ })
  const confirm = () => screen.getByRole('button', { name: '核对 2 项' }) as HTMLButtonElement
  fireEvent.doubleClick(button)
  expect(visit).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: /^在新标签页打开任务详情 publish.nav ·/ }))
  expect(visit).toHaveBeenCalledOnce()
  expect(visit.mock.calls[0][0]).toContain('&run=9')
  expect(confirm().disabled).toBe(false)
  fireEvent.click(button, { detail: 1 })
  expect(screen.getByRole('button', { name: '核对 1 项' })).toBeTruthy()
})

it('shows the exact successful input the NAV used before the same quote attempt was abolished', async () => {
  await openReview()
  expect(screen.getByText(/本次采用旧结果.*valuation.A.*v1 #1.*Success/)).toBeTruthy()
  expect(screen.getByText('Abolished')).toBeTruthy()
})

it('identifies a manual settlement from an earlier version even after a fresh quote attempt', async () => {
  const fact = { ...nav.inputs[0], execution_id: 6, execution_number: 2, task_instance_version: 0 }
  await openReview({ ...nav, inputs: [{ ...fact, state: 'ManuallySucceeded', correction_count: 1 }] })
  expect(screen.getByText(/本次采用旧结果.*v0 #2 ManuallySucceeded.*第 1 次修正/).title).toContain('6')
})

it('can extend a released publication only when pausing it restores the original time checks', async () => {
  const pending = { ...nav, state: 'Ready', action: 'reuse', inputs: [], actual: [], bypassed: true }
  const { data, handle } = await openReview(pending)
  await click('返回调整')
  const mode = screen.getByLabelText(/^初态 publish.nav/)
  const extend = screen.getByLabelText(/^延期 publish.nav/) as HTMLInputElement
  expect(extend.disabled).toBe(true)
  expect(screen.getByText('已直接放行')).toBeTruthy()
  expect(screen.getByRole('option', { name: '保留直接放行' })).toBeTruthy()
  expect(screen.getByText(/仍跳过时间和依赖检查/)).toBeTruthy()
  fireEvent.change(mode, { target: { value: 'paused' } })
  expect(screen.getByText(/恢复后重新检查原时间和依赖/)).toBeTruthy()
  expect(extend.disabled).toBe(false)
  fireEvent.click(extend)
  expect(extend.checked).toBe(true)
  fireEvent.change(mode, { target: { value: 'wait' } })
  expect(extend.disabled).toBe(true)
  expect(extend.checked).toBe(false)
  fireEvent.change(mode, { target: { value: 'paused' } })
  fireEvent.click(extend)
  await click('核对 2 项')
  data['cascades/run'] = { status: 'applied', recovery: 'recovery-id' }
  await click('确认级联重跑')
  await screen.findByText(/已生效/)
  const sent = handle.mock.calls.find(([path]) => path.endsWith('/run'))!
  expect(JSON.parse(String(sent[1].body)).items[1]).toEqual({ id: 9, paused: true, extend: true })
})

it('requires a fresh preview when the Scheduler rejects a plan after the quote was rerun', async () => {
  const { data, handle } = await openReview()
  data['cascades/run'] = Response.json({ code: 'stale_recovery' }, { status: 409 })
  await click('确认级联重跑')
  await screen.findByText(/请重新预览/)
  expect(screen.queryByText('查看请求')).toBeNull()
  expect(screen.queryByText('确认级联重跑')).toBeNull()
  await click('预览影响')
  await screen.findByText('已选 1 项')
  expect(handle.mock.calls.filter(([path]) => path.endsWith('/run'))).toHaveLength(1)
})

it('uses the cascade reason when an extended deadline exceeds the supported date range', async () => {
  const { data } = await openReview()
  data['cascades/run'] = Response.json({ code: 'invalid_deadline' }, { status: 422 })
  await click('确认级联重跑')
  await screen.findByText(/延期超出可用日期范围/)
  expect(screen.queryByText('查看请求')).toBeNull()
  expect((screen.getByRole('button', { name: '确认级联重跑' }) as HTMLButtonElement).disabled).toBe(true)
  await click('返回调整')
  expect(screen.getByText('已选 2 项')).toBeTruthy()
})

it('allows a deadline correction without losing selected consumers or looking up a nonexistent receipt', async () => {
  const { data, handle } = await openReview()
  data['cascades/run'] = Response.json({ code: 'deadline_passed' }, { status: 409 })
  await click('确认级联重跑')
  await screen.findByText(/仍有任务已过/)
  expect(screen.queryByText('查看请求')).toBeNull()
  expect((screen.getByRole('button', { name: '确认级联重跑' }) as HTMLButtonElement).disabled).toBe(true)
  await click('返回调整')
  fireEvent.change(screen.getByLabelText('延长分钟'), { target: { value: '90' } })
  await click('核对 2 项')
  data['cascades/run'] = { status: 'applied', recovery: 'recovery-id' }
  await click('确认级联重跑')
  await screen.findByText(/已生效/)
  const requests = handle.mock.calls.filter(([p]) => p.endsWith('/run')).map(([, o]) => JSON.parse(String(o.body)))
  expect(requests[1].request_id).not.toBe(requests[0].request_id)
  expect(requests[1].minutes).toBe(90)
  expect(requests[1].items).toEqual(requests[0].items)
})
it('offers an hour from the local clock, validates priority and leaves zero as an explicit override', async () => {
  const { data, handle } = await openReview()
  await click('返回调整')
  const priority = screen.getByLabelText('统一优先级')
  fireEvent.change(priority, { target: { value: '10000' } })
  expect(screen.getByRole('alert').textContent).toContain('9999')
  fireEvent.change(priority, { target: { value: '0' } })
  fireEvent.change(screen.getByLabelText('延期方式'), { target: { value: 'target' } })
  const time = (screen.getByLabelText('目标时刻') as HTMLInputElement).value
  expect(Math.abs(Date.parse(time.replace(' ', 'T')) - Date.now() - 3600000)).toBeLessThan(30000)
  await click('核对 2 项')
  data['cascades/run'] = { status: 'applied', recovery: 'recovery-id' }
  await click('确认级联重跑')
  await screen.findByText(/已生效/)
  const [, opts] = handle.mock.calls.find(([p]) => p.endsWith('/run'))!
  expect(JSON.parse(String(opts.body))).toMatchObject({
    priority: 0,
    target: new Date(time.replace(' ', 'T')).toISOString(),
  })
  await click('总览查看批次')
})

it('never interprets incomplete or exponential priority input as a default or an urgent repair', async () => {
  await openReview()
  await click('返回调整')
  const priority = screen.getByLabelText('统一优先级')
  const confirm = screen.getByRole('button', { name: '核对 2 项' }) as HTMLButtonElement
  for (const value of ['9e3', '8e', '-', '0.2']) {
    fireEvent.change(priority, { target: { value } })
    expect(confirm.disabled).toBe(true)
    expect(screen.getByRole('alert').textContent).toContain('9999')
  }
  fireEvent.change(priority, { target: { value: '' } })
  expect(confirm.disabled).toBe(false)
})

it('stops before confirmation when adding minutes would produce an unsupported business year', async () => {
  await openReview()
  await click('返回调整')
  fireEvent.change(screen.getByLabelText('延长分钟'), { target: { value: '5000000000' } })
  expect((screen.getByRole('button', { name: '核对 2 项' }) as HTMLButtonElement).disabled).toBe(true)
  expect(screen.getByRole('alert').textContent).toContain('日期范围')
})
it('distinguishes exact cash checks from success and failure groups, including previous manual corrections', () => {
  expect(matchesRequirement('SuccessGroup', 'ManuallySucceeded')).toBe(true)
  expect(matchesRequirement('FailureGroup', 'Abolished')).toBe(true)
  expect(matchesRequirement('Success', 'ManuallySucceeded')).toBe(false)
  expect(matchesRequirement(['Overdue', 'Error'], 'Error')).toBe(true)
  expect(describeRequirement(['Skipped', 'Failure'])).toBe('Skipped / Failure')
  expect(describeRequirement('SuccessGroup')).toContain('含人工确认')
  expect(describeRequirement('FailureGroup')).toContain('失败组')
  expect(describeRequirement('Success')).toContain('仅 Success')
  render(
    <ExecutionOutcome
      run={
        {
          state: 'ManuallySucceeded',
          outcome: 'Failure',
          corrections: [
            {
              at: logTime,
              principal: 'alice',
              reason: 'Published NAV verified',
              previous: 'Failure',
              state: 'ManuallySucceeded',
            },
          ],
        } as any
      }
    />,
  )
  expect(screen.getByText(/原始结果 Failure/)).toBeTruthy()
  expect(screen.getByText(/Published NAV verified/)).toBeTruthy()
})
