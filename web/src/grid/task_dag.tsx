import React, { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Crosshair, Maximize, Minus, Network, Plus, X } from 'lucide-react'
import { showTime } from '../desk_client'
import { getId, type GridCell } from './grid_order'
import { showGridState } from './grid_status'
import { layoutTasks, nodeHeight, nodeWidth } from './dag_layout'
import './task_dag.css'

type DiagramProps = { cells: GridCell[]; selected: GridCell; onClose: () => void; truncated?: boolean }
const colors = { upstream: '#1d63c8', downstream: '#a43985', other: '#859b95', history: '#ae5d10' }

type CameraView = { x: number; y: number; scale: number }
type DiagramLayout = ReturnType<typeof layoutTasks>
type DiagramContent = {
  plan: DiagramLayout
  focus: DiagramLayout['nodes'][number]
  selectNode: (id: string, x: number, y: number) => void
}
type DragPoint = { id: number; x: number; y: number; moved: boolean }

function zoomAt(view: CameraView, step: number, x: number, y: number) {
  const scale = Math.min(200, Math.max(Math.min(view.scale, 10), view.scale + step))
  if (scale === view.scale) return view
  // Keep the same diagram coordinate under the pointer before and after zoom.
  const ratio = scale / view.scale
  return { x: x + (view.x - x) * ratio, y: y + (view.y - y) * ratio, scale }
}

function initialPosition(size: number, extent: number, center: number) {
  return size >= extent ? (size - extent) / 2 : Math.min(0, Math.max(size - extent, size / 2 - center))
}

export function TaskDag({ cells, selected, onClose, truncated }: DiagramProps) {
  const dialog = useRef<HTMLDialogElement>(null)
  const viewport = useRef<HTMLDivElement>(null)
  const drag = useRef<DragPoint | null>(null)
  const suppressClick = useRef(false)
  const plan = useMemo(() => layoutTasks(cells), [cells])
  const [view, setView] = useState({ x: 0, y: 0, scale: 100 })
  const { scale } = view
  const [chosen, setChosen] = useState(getId(selected.key))
  const focus = plan.lookup.get(chosen) ?? plan.lookup.get(getId(selected.key))!
  const hasBack = plan.edges.some((e) => e.back)

  useLayoutEffect(() => {
    const modal = dialog.current!
    const el = viewport.current!
    modal.showModal()
    // Initialize once. A refreshed task snapshot must not move an operator's view.
    setView({
      x: initialPosition(el.clientWidth, plan.width, focus.x + nodeWidth / 2),
      y: initialPosition(el.clientHeight, plan.height, focus.y + nodeHeight / 2),
      scale: 100,
    })
    function zoomWheel(event: WheelEvent) {
      event.preventDefault()
      if (!event.deltaY) return
      const bounds = el.getBoundingClientRect()
      const x = event.clientX - bounds.left
      const y = event.clientY - bounds.top
      const step = event.deltaY < 0 ? 10 : -10
      setView((v) => zoomAt(v, step, x, y))
    }
    el.addEventListener('wheel', zoomWheel, { passive: false })
    return () => {
      el.removeEventListener('wheel', zoomWheel)
      modal.close?.()
    }
  }, [])

  function startDrag(event: React.PointerEvent<HTMLDivElement>) {
    if (event.button !== 0 || drag.current) return
    const target = (event.target as Element).closest('button') ?? event.currentTarget
    target.setPointerCapture(event.pointerId)
    drag.current = { id: event.pointerId, x: event.clientX, y: event.clientY, moved: false }
    suppressClick.current = false
  }
  function moveDrag(event: React.PointerEvent<HTMLDivElement>) {
    const point = drag.current
    if (!point || point.id !== event.pointerId) return
    const dx = event.clientX - point.x
    const dy = event.clientY - point.y
    if (!point.moved && Math.hypot(dx, dy) < 4) return
    drag.current = { id: point.id, x: event.clientX, y: event.clientY, moved: true }
    setView((v) => ({ ...v, x: v.x + dx, y: v.y + dy }))
  }
  function stopDrag(event: React.PointerEvent<HTMLDivElement>) {
    if (drag.current?.id !== event.pointerId) return
    suppressClick.current = drag.current.moved
    drag.current = null
  }
  function zoomCenter(step: number) {
    const { clientWidth, clientHeight } = viewport.current!
    setView((v) => zoomAt(v, step, clientWidth / 2, clientHeight / 2))
  }
  function fitDiagram() {
    const { clientWidth, clientHeight } = viewport.current!
    const fit = Math.max(1, Math.floor(100 * Math.min(1, clientWidth / plan.width, clientHeight / plan.height)))
    setView({
      x: (clientWidth - (plan.width * fit) / 100) / 2,
      y: (clientHeight - (plan.height * fit) / 100) / 2,
      scale: fit,
    })
  }
  const selectNode = useCallback((id: string, x: number, y: number, reset = false) => {
    const { clientWidth, clientHeight } = viewport.current!
    setChosen(id)
    setView((v) => {
      const scale = reset ? 100 : v.scale
      return {
        x: clientWidth / 2 - ((x + nodeWidth / 2) * scale) / 100,
        y: clientHeight / 2 - ((y + nodeHeight / 2) * scale) / 100,
        scale,
      }
    })
  }, [])
  function locateSelection() {
    const current = plan.lookup.get(getId(selected.key))!
    selectNode(current.id, current.x, current.y, true)
  }
  return createPortal(
    <dialog ref={dialog} aria-label="任务 DAG" className="taskDag matrix" onCancel={onClose}>
      <div className="dagHeader">
        <Network size={19} />
        <h2>任务 DAG</h2>
        <span>
          {plan.nodes.length} 个实例 · {plan.edges.length} 条依赖
        </span>
        {truncated && <span style={{ color: colors.history }}>已达查询上限，仅部分展示</span>}
        <div className="dagTools">
          <button aria-label="缩小" disabled={scale <= 10} onClick={() => zoomCenter(-20)}>
            <Minus size={15} />
          </button>
          <output>{scale}%</output>
          <button aria-label="放大" disabled={scale >= 200} onClick={() => zoomCenter(20)}>
            <Plus size={15} />
          </button>
          <button title="适应画布" aria-label="适应画布" onClick={fitDiagram}>
            <Maximize size={15} />
          </button>
          <button onClick={locateSelection}>
            <Crosshair size={15} />
            定位当前实例
          </button>
          <button title="关闭任务 DAG" aria-label="关闭任务 DAG" onClick={onClose}>
            <X size={17} />
          </button>
        </div>
      </div>
      <div className="dagLegend">
        <strong title={focus.cell.key.task_instance_id}>
          {focus.cell.key.task_instance_id} · {focus.cell.key.as_of_date}
        </strong>
        <span style={{ color: colors.upstream }}>上游 →</span>
        <span style={{ color: colors.downstream }}>→ 下游</span>
        <span>
          <i className="linkSample" />
          派发依据
        </span>
        <span>
          <i className="linkSample unused" />
          {cells.some((c) => c.restricted || c.masked) ? '无可见派发依据' : '未用候选'}
        </span>
        {hasBack && <span style={{ color: colors.history }}>历史回边</span>}
      </div>
      <div
        className="dagViewport"
        ref={viewport}
        tabIndex={0}
        aria-label="任务依赖画布"
        onPointerDown={startDrag}
        onPointerMove={moveDrag}
        onPointerUp={stopDrag}
        onPointerCancel={stopDrag}
        onLostPointerCapture={stopDrag}
        onClickCapture={(e) => {
          if (suppressClick.current && e.detail > 0) e.stopPropagation()
        }}
      >
        <div
          className="dagStage"
          style={{
            width: plan.width,
            height: plan.height,
            transform: `translate(${view.x}px, ${view.y}px) scale(${scale / 100})`,
          }}
        >
          <DagDrawing plan={plan} focus={focus} selectNode={selectNode} />
        </div>
      </div>
    </dialog>,
    document.body,
  )
}

const DagDrawing = React.memo(function DagDrawing({ plan, focus, selectNode }: DiagramContent) {
  return (
    <>
      <svg width={plan.width} height={plan.height} aria-hidden="true">
        <defs>
          {Object.entries(colors).map(([name, color]) => (
            <marker
              key={name}
              id={'dag-' + name}
              orient="auto"
              refX="7"
              refY="3.5"
              markerWidth="7"
              markerHeight="7"
              markerUnits="userSpaceOnUse"
            >
              <path d="M0 0L7 3.5L0 7Z" fill={color} />
            </marker>
          ))}
        </defs>
        {plan.edges.map(({ from, to, back, used, path }) => {
          const direction = back ? 'history' : to === focus ? 'upstream' : from === focus ? 'downstream' : 'other'
          return (
            <g key={JSON.stringify([from.id, to.id])} fill="none" strokeLinejoin="round">
              <path d={path} stroke="#f8fbfa" strokeWidth="5" />
              <path
                d={path}
                data-direction={direction}
                stroke={colors[direction]}
                strokeWidth={direction === 'other' ? 1.5 : 2.3}
                strokeDasharray={used ? undefined : '5 4'}
                markerEnd={`url(#dag-${direction})`}
              />
            </g>
          )
        })}
      </svg>
      {plan.nodes.map(({ id, x, y, cell }) => {
        const name = cell.key.task_instance_id
        const group = cell.masked ? '' : cell.group
        const updated = cell.masked ? null : cell.state_changed_at
        const local = updated && new Date(updated)
        const stamp = local && local.toTimeString().slice(0, 8)
        const title = cell.masked ? name : cell.task_id || name
        const state = showGridState(cell.state)
        const label = [name, cell.key.as_of_date, state].join(' ')
        return (
          <button
            key={id}
            className="dagNode"
            aria-pressed={id === focus.id}
            aria-label={label}
            title={updated ? label + ' · 状态更新 ' + showTime(updated) : label}
            disabled={cell.masked}
            style={{ left: x, top: y, width: nodeWidth, height: nodeHeight }}
            onClick={() => selectNode(id, x, y)}
          >
            <b>{title}</b>
            <span>
              <small>{group}</small>
              {cell.key.as_of_date}
            </span>
            <span>
              <i
                className="stateSwatch"
                title={cell.masked ? undefined : cell.phase === 'future' ? '未来' : '历史'}
                data-state={state}
              />
              {state}
              {local && (
                <time dateTime={updated!} title={showTime(updated!)}>
                  {String(local.getMonth() + 1).padStart(2, '0')}/{String(local.getDate()).padStart(2, '0')} {stamp}
                </time>
              )}
            </span>
          </button>
        )
      })}
    </>
  )
})
