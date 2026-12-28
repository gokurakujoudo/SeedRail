import React, { useMemo } from 'react'
import { TaskKey } from '../desk_client'
import { connectCells } from './grid_geometry'
import type { GridForecast } from './grid_forecast'
import { getId, GridCell } from './grid_order'
import './grid_links.css'

type Positions = ReadonlyMap<string, { x: number; y: number }>
const colors = { upstream: '#1d63c8', downstream: '#a43985', creation: '#e48222' }
type Direction = keyof typeof colors
const directions = Object.keys(colors) as Direction[]

export type GridLink = {
  a: string
  b: string
  peer: TaskKey
  direction: Direction
  recorded: boolean
  restricted: boolean
  facts: GridCell['inputs']
}

export function collectLinks(cells: (GridCell | GridForecast)[], focus: string) {
  const links: GridLink[] = []
  for (const child of cells) {
    const b = getId(child.key)
    const used = new Set('seeder' in child ? [] : child.evidence_parents.map(getId))
    const creator = 'seeder' in child ? child.seeder : child.created_by?.key
    if (creator && (b === focus || getId(creator) === focus)) {
      links.push({
        a: getId(creator),
        b,
        peer: b === focus ? creator : child.key,
        direction: 'creation',
        recorded: !('seeder' in child),
        restricted: false,
        facts: [],
      })
    }
    for (const parent of child.parents ?? []) {
      const a = getId(parent)
      if (a !== focus && b !== focus) continue
      links.push({
        a,
        b,
        peer: b === focus ? parent : child.key,
        direction: b === focus ? 'upstream' : 'downstream',
        recorded: used.has(a),
        restricted: !!child.restricted,
        facts: ('seeder' in child ? [] : (child.inputs ?? [])).filter(({ input }) => getId(input.key) === a),
      })
    }
  }
  return links
}

export function GridLegend({ cells, children }: { cells: GridCell[]; children: React.ReactNode }) {
  const counts = new Map<string, number>()
  for (const cell of cells) counts.set(cell.state, (counts.get(cell.state) || 0) + 1)
  if (!counts.has('Interrupted')) counts.set('Interrupted', 0)
  return (
    <div className="matrixLegend" aria-label="状态与关系图例">
      <div>
        {[...counts].map(([state, count]) => (
          <span key={state}>
            <i className="stateSwatch" data-state={state} />
            {state} <b>{count}</b>
          </span>
        ))}
      </div>
      <div>{children}</div>
      <div>
        {cells.some((c) => c.masked) && (
          <span>
            <i className="stateSwatch faded" />
            仅显示状态
          </span>
        )}
        <span style={{ color: colors.creation }} title="橙色实线为实际登记，虚线为预计创建">
          Seeder →
        </span>
        <span style={{ color: colors.upstream }}>上游 →</span>
        <span style={{ color: colors.downstream }}>→ 下游</span>
        <span>
          <i className="linkSample" />
          派发依据
        </span>
        <span>
          <i className="linkSample unused" />
          {cells.some((c) => c.restricted) ? '无可见派发依据' : '未用候选'}
        </span>
      </div>
    </div>
  )
}

type Selection = {
  coords: Positions
  focus: string
  links: GridLink[]
  hot: string
}

export function GridLines({ coords, focus, links, hot, width, height }: Selection & { width: number; height: number }) {
  const routes = useMemo(() => connectCells(coords, focus, links), [coords, focus, links])
  const isolate = routes.some((edge) => getId(edge.peer) === hot)
  const paths = isolate
    ? [...routes].sort((a, b) => Number(getId(a.peer) === hot) - Number(getId(b.peer) === hot))
    : routes
  return (
    <svg width={width} height={height} aria-hidden="true">
      <defs>
        {directions.map((direction) => (
          <marker
            key={direction}
            id={'tip-' + direction}
            markerUnits="userSpaceOnUse"
            markerWidth="6"
            markerHeight="6"
            refX="6"
            refY="3"
            orient="auto"
          >
            <path d="M0 0L6 3L0 6Z" fill={colors[direction]} />
          </marker>
        ))}
      </defs>
      {paths.map(({ a, b, peer, direction, path, recorded }) => {
        const active = getId(peer) === hot
        const muted = isolate && !active
        return (
          <g key={JSON.stringify([a, b, direction])} fill="none" opacity={muted ? 0.17 : 1} strokeLinejoin="round">
            <path d={path} className="lineGap" />
            <path
              d={path}
              data-direction={direction}
              data-muted={muted}
              stroke={colors[direction]}
              strokeWidth={active ? 4 : 3}
              strokeDasharray={recorded ? undefined : '4 3'}
              markerEnd={'url(#tip-' + direction + ')'}
            />
          </g>
        )
      })}
    </svg>
  )
}
