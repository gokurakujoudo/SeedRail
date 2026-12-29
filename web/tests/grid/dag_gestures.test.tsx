import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TaskDag } from '../../src/grid/task_dag'
import { InteractiveDag } from '../../src/grid/interactive_dag'
import { layoutTasks, nodeHeight, nodeWidth } from '../../src/grid/dag_layout'
import { type GridCell } from '../../src/grid/grid_order'

const quotes = {
  key: { task_instance_id: 'market.quotes', as_of_date: '2026-12-11' },
  group: 'market',
  state: 'Success',
  parents: [],
  candidate_parents: [],
  evidence_parents: [],
} as GridCell
const ledger = {
  ...quotes,
  key: { task_instance_id: 'nav.close', as_of_date: '2026-12-14' },
  group: 'nav',
  parents: [quotes.key],
  candidate_parents: [quotes.key],
  evidence_parents: [quotes.key],
}
const cells = [quotes, ledger]
const button = (name: string) => screen.getByRole('button', { name })
const readCamera = () => {
  const style = document.querySelector<HTMLElement>('.dagStage')!.style
  return style.transform.match(/-?[\d.]+/g)!.map(Number)
}

function pointAt(el: Element, event: string, x: number, y: number, id = 1, button = 0) {
  const pointer = new MouseEvent(event, { bubbles: true, clientX: x, clientY: y, button })
  Object.defineProperty(pointer, 'pointerId', { value: id })
  fireEvent(el, pointer)
}

function openLedger() {
  const view = render(<TaskDag selected={ledger} cells={cells} onClose={vi.fn()} />)
  const viewport = screen.getByLabelText('任务依赖画布')
  const upstream = button('market.quotes 2026-12-11 Success')
  const capture = vi.fn()
  Object.assign(viewport, { setPointerCapture: capture })
  Object.assign(upstream, { setPointerCapture: capture })
  return { view, viewport, upstream, capture }
}

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
    Object.defineProperties(this.querySelector('.dagViewport')!, {
      clientWidth: { value: 920 },
      clientHeight: { value: 510 },
    })
  }
})
afterEach(cleanup)

it('opens upstream details only from the icon and keeps the selected instance and camera', () => {
  const visit = vi.fn()
  render(
    <InteractiveDag
      label="复核估值"
      anchor={ledger.key}
      nodes={[
        { ...quotes, focusable: true, onOpen: visit },
        { ...ledger, current: true, onOpen: visit },
      ]}
    />,
  )
  const upstream = button('market.quotes · 2026-12-11')
  const original = readCamera()
  const details = button('在新标签页打开任务详情 market.quotes · 2026-12-11')
  expect(screen.getAllByRole('button', { name: /^在新标签页打开任务详情 / })).toHaveLength(1)
  fireEvent.click(details)
  expect(visit).toHaveBeenCalledOnce()
  expect(readCamera()).toEqual(original)
  expect(upstream.getAttribute('aria-pressed')).toBe('false')
  fireEvent.click(upstream, { detail: 1 })
  expect(upstream.getAttribute('aria-pressed')).toBe('true')
  fireEvent.doubleClick(upstream)
  fireEvent.click(details, { detail: 2 })
  expect(visit).toHaveBeenCalledOnce()
})

it('pans from a reference detail icon without opening it and accepts the next keyboard click', () => {
  const visit = vi.fn()
  render(<InteractiveDag label="行情来源" nodes={[{ ...quotes, onOpen: visit }]} />)
  const icon = button('在新标签页打开任务详情 market.quotes · 2026-12-11')
  const capture = vi.fn()
  Object.defineProperty(icon, 'setPointerCapture', { value: capture })
  pointAt(icon, 'pointerdown', 20, 20)
  expect(capture).toHaveBeenCalledWith(1)
  pointAt(icon, 'pointermove', 34, 45)
  pointAt(icon, 'pointerup', 34, 45)
  fireEvent.click(icon, { detail: 1 })
  expect(visit).not.toHaveBeenCalled()
  fireEvent.click(icon, { detail: 0 })
  expect(visit).toHaveBeenCalledOnce()
})

it('pans a small graph, keeps manual position through polling and restores the selected task', () => {
  const { viewport, view, capture } = openLedger()
  const [x, y, scale] = readCamera()
  const plan = layoutTasks(cells)
  expect(x + plan.width / 2).toBe(460)
  expect(y + plan.height / 2).toBe(255)
  expect(scale).toBe(1)
  pointAt(viewport, 'pointerdown', 60, 70)
  pointAt(viewport, 'pointermove', 80, 100)
  pointAt(viewport, 'pointermove', 20, 145)
  pointAt(viewport, 'pointerup', 20, 145)
  expect(capture).toHaveBeenCalledWith(1)
  expect(readCamera()).toEqual([x - 40, y + 75, 1])
  const running = { ...ledger, state: 'Running' }
  view.rerender(<TaskDag selected={running} cells={[quotes, running]} onClose={vi.fn()} />)
  expect(readCamera()).toEqual([x - 40, y + 75, 1])
  fireEvent.click(button('适应画布'))
  expect(readCamera()).toEqual([x, y, 1])
  fireEvent.click(button('放大'))
  fireEvent.click(button('定位当前实例'))
  const node = plan.nodes.find((n) => n.cell === ledger)!
  expect(readCamera()).toEqual([460 - node.x - nodeWidth / 2, 255 - node.y - nodeHeight / 2, 1])
})

it('keeps the pointed quote in place while zooming and detaches the wheel handler on dismissal', () => {
  const { viewport, view } = openLedger()
  vi.spyOn(viewport, 'getBoundingClientRect').mockReturnValue({ left: 30, top: 55 } as DOMRect)
  const wheel = (deltaY: number) => fireEvent.wheel(viewport, { cancelable: true, clientX: 380, clientY: 275, deltaY })
  const [x, y] = readCamera()
  expect(wheel(-100)).toBe(false)
  const [xx, yy, scale] = readCamera()
  expect(scale).toBeGreaterThan(1)
  expect((350 - xx) / scale).toBeCloseTo(350 - x)
  expect((220 - yy) / scale).toBeCloseTo(220 - y)
  wheel(0)
  expect(readCamera()).toEqual([xx, yy, scale])
  wheel(100)
  expect(readCamera()[2]).toBeLessThan(scale)
  for (let i = 0; i < 25; i++) wheel(-100)
  expect(screen.getByText('200%')).toBeTruthy()
  for (let i = 0; i < 25; i++) wheel(100)
  expect(screen.getByText('10%')).toBeTruthy()
  view.unmount()
  expect(wheel(-100)).toBe(true)
})

it('distinguishes a drag from a click on the upstream task, including lost capture and cancellation', () => {
  const { viewport, upstream } = openLedger()
  const original = readCamera()
  pointAt(upstream, 'pointerdown', 20, 20, 1, 2)
  pointAt(upstream, 'pointermove', 80, 80)
  expect(readCamera()).toEqual(original)
  pointAt(upstream, 'pointerdown', 20, 20)
  pointAt(viewport, 'pointerdown', 100, 110, 2)
  pointAt(viewport, 'pointermove', 36, 45, 2)
  pointAt(viewport, 'pointerup', 36, 45, 2)
  expect(readCamera()).toEqual(original)
  pointAt(upstream, 'pointermove', 30, 45)
  pointAt(upstream, 'pointerup', 30, 45)
  fireEvent.click(upstream, { detail: 1 })
  expect(upstream.getAttribute('aria-pressed')).toBe('false')
  const dragged = readCamera()
  expect(dragged).not.toEqual(original)
  for (const stop of ['pointercancel', 'lostpointercapture']) {
    pointAt(viewport, 'pointerdown', 40, 50)
    pointAt(viewport, stop, 40, 50)
    pointAt(viewport, 'pointermove', 65, 76)
    expect(readCamera()).toEqual(dragged)
  }
  pointAt(upstream, 'pointerdown', 20, 20)
  pointAt(upstream, 'pointermove', 21, 21)
  pointAt(upstream, 'pointerup', 21, 21)
  fireEvent.click(upstream, { detail: 1 })
  expect(upstream.getAttribute('aria-pressed')).toBe('true')
})
