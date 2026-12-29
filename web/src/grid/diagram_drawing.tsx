import React, { useEffect, useId, useRef } from 'react'
import { Plus } from 'lucide-react'
import { showTime, type TaskKey } from '../desk_client'
import { getId } from './grid_order'
import { type layoutTasks, nodeHeight, nodeWidth } from './dag_layout'

export const PendingSelection = React.createContext<React.Dispatch<React.SetStateAction<number>> | null>(null)

export type DiagramItem = {
  key: TaskKey
  parents: TaskKey[]
  used?: TaskKey[]
  candidates?: TaskKey[]
  recent?: TaskKey[]
  subtitle?: string
  caption?: string
  state?: string
  updated?: string
  selected?: boolean
  current?: boolean
  focusable?: boolean
  onSelect?: () => void
  onExpand?: () => void
  onOpen?: () => void
  title?: string
  label?: string
  phase?: string
}

export const colors = {
  upstream: '#1d63c8',
  downstream: '#a43985',
  other: '#859b95',
  history: '#ae5d10',
  recent: '#1d63c8',
  previous: '#6fa4ce',
  candidate: '#7894a4',
}

export function measureCards(nodes: DiagramItem[]) {
  // Budget two columns for wide glyphs. Keep long identities legible without unbounded horizontal growth.
  let columns = 0
  for (const item of nodes) {
    const count = Array.from(item.key.task_instance_id).reduce((n, c) => n + (c.charCodeAt(0) > 127 ? 2 : 1), 0)
    columns = Math.max(count, columns)
  }
  return {
    width: Math.max(nodeWidth, Math.min(44, columns) * 8 + 24),
    height: nodeHeight + Math.max(0, Math.ceil(columns / 44) - 1) * 17,
  }
}

type DiagramLayout = ReturnType<typeof layoutTasks>
type DiagramProps = {
  plan: DiagramLayout
  nodes: DiagramItem[]
  focus: DiagramLayout['nodes'][number]
  selectNode: (id: string, x: number, y: number) => void
}

function DiagramButton({
  item,
  focused,
  choose,
  height,
  width,
  x,
  y,
}: {
  item: DiagramItem
  focused: boolean
  choose: () => void
  height: number
  width: number
  x: number
  y: number
}) {
  const pending = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const track = React.useContext(PendingSelection)
  function stopSelection() {
    if (pending.current === undefined) return
    clearTimeout(pending.current)
    pending.current = undefined
    track?.((n) => n - 1)
  }
  useEffect(() => stopSelection, [])
  const activate = useRef(item.onSelect ?? choose)
  activate.current = item.onSelect ?? choose
  const name = item.key.task_instance_id
  const label = item.label ?? name + ' · ' + item.key.as_of_date
  const local = item.updated && new Date(item.updated)
  const disabled = !item.onSelect && !item.focusable
  const open = item.current ? undefined : item.onOpen
  function handleClick(e: React.MouseEvent) {
    if (disabled) return
    if (!open || !item.onSelect || !e.detail) return activate.current()
    stopSelection()
    if (e.detail === 1) {
      track?.((n) => n + 1)
      pending.current = setTimeout(() => {
        stopSelection()
        activate.current()
      }, 400)
    }
  }
  function handleDouble() {
    stopSelection()
    open?.()
  }
  return (
    <>
      <div className="dagCard" style={{ left: x, top: y, width, height }} onDoubleClick={handleDouble}>
        <button
          className="dagNode"
          type="button"
          aria-label={label}
          aria-pressed={item.selected ?? (item.focusable ? focused : undefined)}
          title={(item.title || label) + (open ? ' · 双击在新标签页打开任务' : '')}
          disabled={disabled}
          onClick={handleClick}
        >
          <b>{name}</b>
          <span>
            <small>{item.subtitle ?? item.key.as_of_date}</small>
          </span>
          <span>
            {item.state && (
              <>
                <i className="stateSwatch" title={item.phase} data-state={item.state} />
                {item.state}
              </>
            )}
            {item.caption && <small>{item.caption}</small>}
            {local && (
              <time dateTime={item.updated} title={showTime(item.updated!)}>
                {String(local.getMonth() + 1).padStart(2, '0')}/{String(local.getDate()).padStart(2, '0')}{' '}
                {local.toTimeString().slice(0, 8)}
              </time>
            )}
          </span>
        </button>
      </div>
      {item.onExpand && (
        <button
          className="cascadeExpand"
          type="button"
          aria-label={'展开 ' + label}
          onClick={item.onExpand}
          style={{ left: x + width - 4, top: y + height / 2 - 10 }}
        >
          <Plus size={15} />
        </button>
      )}
    </>
  )
}

export const DiagramDrawing = React.memo(function DiagramDrawing({ plan, nodes, focus, selectNode }: DiagramProps) {
  const marker = useId().replaceAll(':', '')
  const byId = new Map(nodes.map((node) => [getId(node.key), node]))
  return (
    <>
      <svg width={plan.width} height={plan.height} aria-hidden="true">
        <defs>
          {Object.entries(colors).map(([name, color]) => (
            <marker
              key={name}
              id={marker + name}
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
          const recent = byId.get(to.id)?.recent
          const direction = recent
            ? !used
              ? 'candidate'
              : recent.some((key) => getId(key) === from.id)
                ? 'recent'
                : 'previous'
            : back
              ? 'history'
              : to === focus
                ? 'upstream'
                : from === focus
                  ? 'downstream'
                  : 'other'
          return (
            <g key={JSON.stringify([from.id, to.id])} fill="none" strokeLinejoin="round">
              <path d={path} stroke="#f8fbfa" strokeWidth="5" />
              <path
                d={path}
                data-direction={direction}
                stroke={colors[direction]}
                strokeWidth={direction === 'other' ? 1.5 : 2.3}
                strokeDasharray={used ? undefined : '5 4'}
                markerEnd={`url(#${marker}${direction})`}
              />
            </g>
          )
        })}
      </svg>
      {plan.nodes.map(({ id, x, y }, index) => (
        <DiagramButton
          key={id}
          item={nodes[index]}
          focused={focus.id === id}
          choose={() => selectNode(id, x, y)}
          height={plan.cardHeight}
          width={plan.cardWidth}
          x={x}
          y={y}
        />
      ))}
    </>
  )
})
