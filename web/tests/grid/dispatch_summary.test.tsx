import React from 'react'
import { render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { DispatchSummary } from '../../src/execution_outcome'
import { initialRun, fridayKey } from '../monitor_fixture'
import { endReview, first, getButton, press, startReview, summary } from './dispatch_fixture'

afterEach(endReview)

it('distinguishes a zero threshold with a missing backup price from an unconditional release', () => {
  const depends = { rule: 'AT_LEAST_N', n: 0, children: [{ target: fridayKey }] }
  const definition = {
    task_id: 'valuation',
    parameters: {},
    argv: ['valuation'],
    template: 'fund',
    group: 'fund',
    version: '1',
    not_before: '',
    deadline: '',
    scope: ['fund'],
  }
  const run = { ...initialRun, reason: 'exit', stop_pending: false, inputs: [] }
  const { rerender } = render(<DispatchSummary run={{ ...run, definition: { ...definition, depends } }} />)
  expect(screen.getByText('未采用依赖')).toBeTruthy()
  rerender(<DispatchSummary run={{ ...run, definition }} />)
  expect(screen.getByText('无依赖')).toBeTruthy()
  rerender(<DispatchSummary run={run} />)
  expect(screen.getByText('未采用依赖')).toBeTruthy()
})

it('keeps the effective state when two consumers used opposite sides of a manual correction', async () => {
  const net = startReview()
  const quote = { ...first, state: 'Abolished', varied: true }
  const consumers = ['Success', 'Abolished'].map((observed_state, i) => ({
    ...first,
    key: { ...first.key, task_instance_id: i ? 'notify' : 'report' },
    execution_id: 12 + i,
    parents: [{ ...quote, observed_state, offset: null, used: true }],
  }))
  net.data['executions/1/dispatch'] = { ...summary, items: [quote, ...consumers], conditions: [], total: 0 }
  await press('复盘本次派发')
  const node = await getButton(/^valuation.A .*Abolished.*多次观察不同/)
  expect(node.title).toMatch(/report .*Success/)
  expect(node.title).toMatch(/notify .*Abolished/)
})

it('shows a single consumer’s original price state after the price was abolished', async () => {
  const net = startReview()
  const quote = { ...first, state: 'Abolished' }
  const consumer = {
    ...first,
    key: { ...first.key, task_instance_id: 'report' },
    execution_id: 12,
    parents: [{ ...quote, observed_state: 'Success', offset: null, used: true }],
  }
  net.data['executions/1/dispatch'] = { ...summary, items: [quote, consumer], conditions: [], total: 0 }
  await press('复盘本次派发')
  const node = await getButton(/^valuation.A .*Abolished/)
  expect(node.title).toMatch(/report .*Success/)
  expect(node.title).not.toContain('多次观察不同')
})
