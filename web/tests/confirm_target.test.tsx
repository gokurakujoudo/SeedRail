import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ControlDialog } from '../src/control_intent'
import { type ExecutionFact, type TaskRecord } from '../src/desk_client'
import { initialRun, taskKey, taskRow } from './monitor_fixture'

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
})
afterEach(cleanup)
function review(action: string, extra: object = {}) {
  const task = {
    ...taskRow,
    state: 'WaitTime',
    priority: 3000,
    actions: [action],
    deadline: '2026-02-09T11:00:00Z',
    registered_deadline: '2026-02-09T10:00:00Z',
    ...extra,
  } as unknown as TaskRecord
  const target = { ...initialRun, execution_id: 2, execution_number: 2, state: task.state } as unknown as ExecutionFact
  const post = vi.fn()
  const intent = { action, task, target, request_id: 'verify' }
  const dialog = (live: TaskRecord) => (
    <ControlDialog intent={intent} live={live} blocked={false} close={() => {}} submit={post} />
  )
  const view = render(dialog(task))
  const form = screen.getByRole('dialog').querySelector('form')!
  return { post, form, change: (next: object) => view.rerender(dialog({ ...task, ...next })) }
}

it('reports an extension independently of the registered deadline and never infers a retry from the attempt number', () => {
  const { form, post } = review('mark_as_ready', { dependencies: null, normal_retries: 2, remaining_retries: 0 })
  expect(form.textContent).toContain('登记时最晚启动')
  expect(form.textContent).toContain('无登记依赖')
  expect(form.textContent).toContain('最多再自动重试 0 次')
  fireEvent.submit(form)
  const body = post.mock.calls[0][0]
  expect(body).not.toHaveProperty('priority')
  expect(body).toMatchObject({ expected_execution_id: 2, expected_state: 'WaitTime', expected_correction: 0 })
})
it('keeps the old contract usable with absent quota fields and no finite window', () => {
  const { form, post } = review('mark_as_ready', { not_before: null, deadline: null, registered_deadline: null })
  expect(form.textContent).toContain('无限期')
  expect(form.textContent).toContain('自动重试额度未提供，沿用剩余额度')
  fireEvent.change(screen.getByLabelText('临时优先级'), { target: { value: '7000' } })
  expect(form.textContent).toContain('恢复完整额度')
  fireEvent.change(screen.getByLabelText('临时优先级'), { target: { value: '1.5' } })
  fireEvent.submit(form)
  expect(post).not.toHaveBeenCalled()
})
it('withdraws sensitive confirmation details immediately when a dependency is hidden', () => {
  const { form, post, change } = review('mark_as_ready')
  expect(form.textContent).toContain('quotes')
  change({ restricted: true, dependencies: null })
  expect(form.textContent).not.toContain('quotes')
  fireEvent.submit(form)
  expect(post).not.toHaveBeenCalled()
})
it.each(['cancel', 'interrupt'])('keeps the intended execution semantics for %s', (action) => {
  const { form, post } = review(action, { state: 'Running' })
  fireEvent.submit(form)
  const body = post.mock.calls[0][0]
  expect(body).toMatchObject({ action, expected_source: 'run-a', expected_version: 0, key: taskKey })
  if (action === 'cancel') expect(body).not.toHaveProperty('expected_execution_id')
  else expect(body.expected_execution_id).toBe(2)
  expect(body).not.toHaveProperty('expected_state')
  expect(body).not.toHaveProperty('expected_correction')
})
it.each([{ correction_count: 2 }, { actions: [] }, { state: 'Success' }, { latest_id: 3 }])(
  'invalidates an operator correction on a new observation %j',
  (patch) => {
    const { form, post, change } = review('abolish', {
      state: 'ManuallySucceeded',
      outcome: 'Failure',
      correction_count: 1,
    })
    expect(form.textContent).toContain('原始结果 Failure')
    change(patch)
    expect(screen.getByRole<HTMLButtonElement>('button', { name: '确认废弃成功结果' }).disabled).toBe(true)
    fireEvent.submit(form)
    expect(post).not.toHaveBeenCalled()
  },
)
