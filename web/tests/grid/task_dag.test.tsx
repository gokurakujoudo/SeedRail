import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TaskDag } from '../../src/grid/task_dag'
import { layoutTasks, nodeWidth } from '../../src/grid/dag_layout'
import { getId, type GridCell } from '../../src/grid/grid_order'

function buildQuote(id: string, day: string, upstream: GridCell[] = [], used = upstream) {
  return {
    key: { task_instance_id: 'prices.UK.' + id, as_of_date: day },
    group: 'prices.UK',
    state: 'Success',
    parents: upstream.map((cell) => cell.key),
    candidate_parents: upstream.map((cell) => cell.key),
    evidence_parents: used.map((cell) => cell.key),
  } as GridCell
}

const friday = '2026-12-11'
const monday = '2026-12-14'
const prior = buildQuote('publish', friday)
const primary = { ...buildQuote('primary', monday), state: 'Failure' }
const backup = buildQuote('backup', monday)
const choose = buildQuote('choose', monday, [primary, backup], [backup])
const check = buildQuote('check', monday, [choose, prior])
const publish = buildQuote('publish', monday, [check, backup])
const prices = [publish, check, primary, backup, choose, prior]

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
})
afterEach(cleanup)

it('shows the frozen task name and the local state update in a compact layer', () => {
  const update = '2026-12-14T09:30:01Z'
  const feed = { ...backup, state: 'ManuallySucceeded', task_id: 'official_market_close', state_changed_at: update }
  render(<TaskDag cells={[feed, choose]} selected={choose} onClose={vi.fn()} />)
  const card = screen.getByRole('button', { name: 'prices.UK.backup 2026-12-14 Success' })
  expect(card.textContent).toContain('official_market_close')
  expect(card.textContent).toContain('prices.UK')
  expect(card.textContent).toContain('Success')
  expect(card.title).not.toContain('ManuallySucceeded')
  expect(card.querySelector('[data-state]')?.getAttribute('data-state')).toBe('Success')
  expect(feed.state).toBe('ManuallySucceeded')
  expect(card.querySelector('time')!.dateTime).toBe(update)
  expect(card.querySelector('time')!.textContent).toContain(new Date(update).toTimeString().slice(0, 8))
  const [a, b] = layoutTasks([feed, choose]).nodes
  expect(b.x - a.x - nodeWidth).toBe(48)
})

it('places every visible quote after its inputs, including the previous Friday close', () => {
  const plan = layoutTasks(prices)
  expect(plan.nodes).toHaveLength(prices.length)
  expect(plan.edges).toHaveLength(6)
  expect(plan.edges.every((edge) => edge.from.x + nodeWidth < edge.to.x)).toBe(true)
  expect(new Set(plan.nodes.map((n) => n.x + ',' + n.y)).size).toBe(prices.length)
  expect(plan.edges.filter((e) => !e.used).map((e) => e.from.id)).toEqual([getId(primary.key)])
  const longEdge = plan.edges.find((e) => e.from.cell === backup && e.to.cell === publish)!
  expect(longEdge.path.match(/C/g)!.length).toBeGreaterThan(1)
  const filtered = layoutTasks([check, choose])
  expect(filtered.edges).toHaveLength(1)
  expect(filtered.nodes).toHaveLength(2)
})

it('highlights incoming and outgoing links and supports zoom, fit, recenter and dismissal', () => {
  const close = vi.fn()
  render(<TaskDag cells={prices} selected={choose} onClose={close} />)
  const dialog = screen.getByRole('dialog', { name: '任务 DAG' })
  const button = (name: string) => screen.getByRole('button', { name })
  expect(dialog.querySelectorAll('path[data-direction=upstream]')).toHaveLength(2)
  expect(dialog.querySelectorAll('path[data-direction=downstream]')).toHaveLength(1)
  expect(dialog.querySelectorAll('path[stroke-dasharray]')).toHaveLength(1)
  const market = button('prices.UK.backup 2026-12-14 Success')
  fireEvent.click(market)
  expect(market.getAttribute('aria-pressed')).toBe('true')
  expect(dialog.querySelectorAll('path[data-direction=downstream]')).toHaveLength(2)
  fireEvent.click(button('放大'))
  expect(screen.getByText('120%')).toBeTruthy()
  fireEvent.click(button('缩小'))
  expect(screen.getByText('100%')).toBeTruthy()
  const viewport = dialog.querySelector('.dagViewport')!
  Object.defineProperties(viewport, { clientWidth: { value: 550 }, clientHeight: { value: 420 } })
  fireEvent.click(button('适应画布'))
  expect(screen.queryByText('100%')).toBeNull()
  fireEvent.click(button('定位当前实例'))
  expect(button('prices.UK.choose 2026-12-14 Success').getAttribute('aria-pressed')).toBe('true')
  fireEvent(dialog, new Event('cancel'))
  fireEvent.click(button('关闭任务 DAG'))
  expect(close).toHaveBeenCalledTimes(2)
})

it('routes a former approval dependency back without reversing the current candidate', () => {
  const correction = buildQuote('correct', monday)
  const second = buildQuote('review', monday, [correction], [])
  const replaced = { ...correction, parents: [second.key], evidence_parents: [second.key] }
  const publish = { ...buildQuote('publish', monday, [second]), candidate_parents: [] }
  const plan = layoutTasks([publish, replaced, second])
  expect(plan.edges.filter((e) => e.back).map((e) => e.to.id)).toEqual([getId(replaced.key)])
  expect(plan.lookup.get(getId(publish.key))!.x).toBeGreaterThan(plan.lookup.get(getId(second.key))!.x)
  expect(plan.edges.find((e) => !e.used)?.back).toBe(false)
  render(<TaskDag cells={[replaced, second]} selected={second} onClose={vi.fn()} />)
  expect(screen.getByText(/历史回边/)).toBeTruthy()
})

it('shows the limited boundary name, day and state without rendering its private portfolio', () => {
  const masked = { ...primary, masked: true, group: 'confidential' }
  const view = render(<TaskDag cells={[masked, backup, choose]} selected={choose} truncated onClose={vi.fn()} />)
  const inactive = screen.getByRole('button', { name: 'prices.UK.primary 2026-12-14 Failure' })
  expect(inactive.hasAttribute('disabled')).toBe(true)
  expect(inactive.outerHTML).not.toContain('confidential')
  expect(screen.getByText('无可见派发依据')).toBeTruthy()
  expect(screen.getByText(/部分展示/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'prices.UK.backup 2026-12-14 Success' }))
  view.rerender(<TaskDag cells={[choose]} selected={choose} onClose={vi.fn()} />)
  expect(screen.getByRole('button', { name: 'prices.UK.choose 2026-12-14 Success' }).getAttribute('aria-pressed')).toBe(
    'true',
  )
})
