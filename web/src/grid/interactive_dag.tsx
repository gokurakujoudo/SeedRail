import React, { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Crosshair, Maximize, Minus, Network, Plus, X } from 'lucide-react'
import type { TaskKey } from '../desk_client'
import { getVertexId, layoutTasks } from './dag_layout'
import { DiagramDrawing, colors, measureCards, type DiagramItem } from './diagram_drawing'
import './grid_links.css'
import './task_dag.css'
export type { DiagramItem } from './diagram_drawing'

type DiagramProps = {
  nodes: DiagramItem[]
  label: string
  className?: string
  onClose?: () => void
  truncated?: boolean
  fitInitially?: boolean
  legend?: React.ReactNode
  anchor?: TaskKey
  bookmark?: DiagramBookmark
  toolbar?: (key: TaskKey) => React.ReactNode
  inspector?: React.ReactNode
  locate?: string
}
export type DiagramBookmark = { view?: CameraView; chosen?: string; locate?: string }
type CameraView = { x: number; y: number; scale: number }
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

export function InteractiveDag({
  nodes,
  label,
  className,
  onClose,
  truncated,
  legend,
  anchor,
  fitInitially,
  bookmark,
  toolbar,
  inspector,
  locate,
}: DiagramProps) {
  const dialog = useRef<HTMLDialogElement>(null)
  const viewport = useRef<HTMLDivElement>(null)
  const drag = useRef<DragPoint | null>(null)
  const suppressClick = useRef(false)
  const plan = useMemo(() => {
    const { width, height } = measureCards(nodes)
    return layoutTasks(
      nodes.map((n) => ({
        key: n.key,
        parents: n.parents,
        candidate_parents: n.candidates ?? n.parents,
        evidence_parents: n.used ?? n.parents,
      })),
      width,
      height,
    )
  }, [nodes])
  const { cardWidth: nodeWidth, cardHeight: nodeHeight } = plan
  const [view, setView] = useState({ x: 0, y: 0, scale: 100 })
  const { scale } = view
  const home = anchor ? (plan.lookup.get(getVertexId(anchor)) ?? plan.nodes[0]) : plan.nodes[0]
  const [chosen, setChosen] = useState(bookmark?.chosen ?? '')
  const lastLocation = useRef(bookmark?.locate)
  const focus = plan.lookup.get(chosen) ?? home
  const hasBack = plan.edges.some((e) => e.back)
  useLayoutEffect(() => {
    const modal = dialog.current
    const el = viewport.current!
    modal?.showModal()
    const fit =
      fitInitially && el.clientWidth && el.clientHeight
        ? Math.max(55, Math.floor(100 * Math.min(1, el.clientWidth / plan.width, el.clientHeight / plan.height)))
        : 100
    const ratio = fit / 100
    setView(
      bookmark?.view ?? {
        x: initialPosition(el.clientWidth, plan.width * ratio, home ? (home.x + nodeWidth / 2) * ratio : 0),
        y: initialPosition(el.clientHeight, plan.height * ratio, home ? (home.y + nodeHeight / 2) * ratio : 0),
        scale: fit,
      },
    )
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
      modal?.close?.()
    }
  }, [])
  useLayoutEffect(() => {
    if (bookmark) Object.assign(bookmark, { view, chosen, locate })
  }, [bookmark, view, chosen, locate])

  function startDrag(event: React.PointerEvent<HTMLDivElement>) {
    if (event.button !== 0 || drag.current) return
    const target = (event.target as Element).closest('button, .dagCard, .dagHit') ?? event.currentTarget
    target.setPointerCapture?.(event.pointerId)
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
  const selectNode = useCallback(
    (id: string, x: number, y: number, reset = false) => {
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
    },
    [nodeWidth, nodeHeight],
  )
  useLayoutEffect(() => {
    const previous = lastLocation.current
    lastLocation.current = locate
    if (!locate || previous === locate) return
    const peer = plan.lookup.get(locate)!
    selectNode(home.id, (home.x + peer.x) / 2, (home.y + peer.y) / 2)
  }, [locate])
  const controls = (
    <div className="dagTools">
      <button type="button" aria-label="缩小" disabled={scale <= 10} onClick={() => zoomCenter(-20)}>
        <Minus size={15} />
      </button>
      <output>{scale}%</output>
      <button type="button" aria-label="放大" disabled={scale >= 200} onClick={() => zoomCenter(20)}>
        <Plus size={15} />
      </button>
      <button type="button" title="适应画布" aria-label="适应画布" onClick={fitDiagram}>
        <Maximize size={15} />
      </button>
      {anchor && home && (
        <button type="button" title="定位当前实例" onClick={() => selectNode(home.id, home.x, home.y, true)}>
          <Crosshair size={15} />
          {onClose && '定位当前实例'}
        </button>
      )}
      {onClose && (
        <button type="button" title="关闭任务 DAG" aria-label="关闭任务 DAG" onClick={onClose}>
          <X size={17} />
        </button>
      )}
    </div>
  )
  const canvas = (
    <div
      className="dagViewport"
      ref={viewport}
      tabIndex={0}
      aria-label={label}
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
        <DiagramDrawing plan={plan} focus={focus} nodes={nodes} selectNode={selectNode} />
      </div>
    </div>
  )
  if (!onClose)
    return (
      <div className={'inlineDiagram ' + (className ?? '')}>
        {canvas}
        {controls}
      </div>
    )
  return createPortal(
    <dialog ref={dialog} aria-label="任务 DAG" className="taskDag matrix" onCancel={onClose}>
      <div className="dagHeader">
        <Network size={19} />
        <h2>任务 DAG</h2>
        {toolbar?.(focus.cell.key)}
        <span>
          {plan.nodes.length} 个{inspector ? '节点' : '实例'} · {plan.edges.length} 条依赖
        </span>
        {truncated && <span style={{ color: colors.history }}>已达查询上限，仅部分展示</span>}
        {controls}
      </div>
      <div className="dagLegend">
        <strong title={focus.cell.key.task_instance_id}>
          {focus.cell.key.task_instance_id} · {focus.cell.key.as_of_date}
        </strong>
        <span style={{ color: colors.upstream }}>上游 →</span>
        <span style={{ color: colors.downstream }}>→ 下游</span>
        {legend}
        {hasBack && <span style={{ color: colors.history }}>历史回边</span>}
      </div>
      <div className="dagContent">
        {canvas}
        {inspector}
      </div>
    </dialog>,
    document.body,
  )
}
