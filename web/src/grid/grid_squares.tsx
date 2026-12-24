import React, { useEffect, useMemo, useState } from 'react'
import { Plus } from 'lucide-react'
import { createPortal } from 'react-dom'
import { showExecution, showEvidence, showTime, TaskKey } from '../desk_client'
import { placeCells, width, height, square, top } from './grid_geometry'
import { getId, showStart, GridCell } from './grid_order'
import { GridLines, GridLink } from './grid_links'
import './grid_squares.css'

type Positions = ReturnType<typeof placeCells>
type Direction = GridLink['direction']
type Hover = { id: string; rect: DOMRect; edge: number }
type SquareProps = {
  anchor: string
  positions: Positions
  shown: Positions
  focus: string
  links: GridLink[]
  fullWidth: number
  fullHeight: number
  onSelect: (key: TaskKey, inspect?: boolean) => void
  onExpand?: (direction: Direction) => void
}

function GridTip({
  rect,
  edge,
  cell,
  related,
  absent,
}: {
  rect: DOMRect
  edge: number
  cell: GridCell
  related: GridLink[]
  absent: boolean
}) {
  const right = rect.right + 24
  const w = Math.min(innerWidth - 20, 330)
  const x =
    right + w <= edge - 8 || (rect.left < w + 32 && right + w <= innerWidth - 8)
      ? right
      : Math.max(8, rect.left - w - 24)
  const y = Math.max(10, Math.min(rect.top - 55, innerHeight - 320))
  return createPortal(
    <div
      id="grid-hover"
      role="tooltip"
      className="gridTip"
      style={{ left: x, top: y, width: w, maxHeight: innerHeight - y - 8 }}
    >
      <strong>{cell.key.task_instance_id}</strong>
      <div>
        <b>{cell.state}</b> · {cell.key.as_of_date}
        {!cell.masked && ' · v' + cell.version}
      </div>
      {!cell.masked && (
        <>
          <dl>
            <dt>状态更新</dt>
            <dd>{showTime(cell.state_changed_at || '')}</dd>
            <dt>最早启动</dt>
            <dd>
              {showStart(cell)}
              {cell.not_before && <small>{showTime(cell.not_before)}</small>}
            </dd>
            {cell.retry_at && (
              <>
                <dt>重试时间</dt>
                <dd>{showTime(cell.retry_at)}</dd>
              </>
            )}
            {!cell.limited && (
              <>
                <dt>总执行次数</dt>
                <dd>
                  {cell.total_attempts ?? '—'}
                  {cell.attempts != null && ' · 本版 ' + cell.attempts + ' 次'}
                </dd>
              </>
            )}
          </dl>
          {cell.switching && <div>等待换版</div>}
          {cell.restricted && <div>存在受限依赖</div>}
          {absent && <div>有上游未登记或范围外</div>}
          {cell.more && <div>更多派发依据见执行历史</div>}
          {related.map(({ direction, recorded, restricted, facts }) => (
            <div key={direction} className="tipRelation">
              {direction === 'upstream' ? '上游' : '下游'} ·{' '}
              {recorded ? '派发依据' : restricted ? '候选 · 派发依据受限' : '未用候选'}
              {facts.slice(-1).map(({ run, input, execution_number }) => (
                <small key={run}>
                  {showExecution(execution_number)} ← {showEvidence(input)}
                  <br />
                  全局执行 ID：{run} ← {input.execution_id || '—'}
                </small>
              ))}
            </div>
          ))}
        </>
      )}
    </div>,
    document.body,
  )
}

export function GridSquares({
  anchor,
  positions,
  shown,
  focus,
  links,
  fullWidth,
  fullHeight,
  onSelect,
  onExpand,
}: SquareProps) {
  const [hover, setHover] = useState<Hover>()
  useEffect(() => {
    if (!hover) return
    const close = () => setHover(undefined)
    window.addEventListener('scroll', close, true)
    window.addEventListener('resize', close)
    return () => {
      window.removeEventListener('scroll', close, true)
      window.removeEventListener('resize', close)
    }
  }, [hover])
  const current = shown.get(focus)
  const hot = hover?.id || ''
  const cell = shown.get(hot)?.t
  const nodes = useMemo(() => {
    const peers = new Map(links.map((l) => [getId(l.peer), l.direction]))
    return [...positions].map(([id, { x, y, t }]) => {
      const reveal = (e: React.SyntheticEvent<HTMLButtonElement>) =>
        setHover({
          id,
          rect: e.currentTarget.getBoundingClientRect(),
          edge: e.currentTarget.closest('.matrixPane')!.getBoundingClientRect().right,
        })
      const hide = () => setHover(undefined)
      return (
        <button
          className="matrixCell"
          style={{ left: x + (width - square) / 2, top: y + (height - square) / 2 }}
          key={id}
          data-state={t.state}
          data-anchor={t.key.task_instance_id === anchor}
          aria-pressed={id === focus}
          data-peer={peers.get(id)}
          data-masked={!!t.masked}
          disabled={!shown.has(id)}
          aria-disabled={t.masked || undefined}
          aria-label={[t.key.task_instance_id, t.key.as_of_date, t.state].join(' ')}
          onMouseEnter={reveal}
          onMouseLeave={hide}
          onFocus={reveal}
          onBlur={hide}
          onKeyDown={(e) => {
            if (e.key === 'Escape') hide()
          }}
          onClick={() => {
            hide()
            if (!t.masked) onSelect(t.key)
          }}
          onDoubleClick={() => {
            if (!t.masked) onSelect(t.key, true)
          }}
        />
      )
    })
  }, [links, positions, shown, focus, onSelect, anchor])
  return (
    <>
      {nodes}
      <GridLines coords={shown} focus={focus} links={links} hot={hot} width={fullWidth} height={fullHeight} />
      {onExpand &&
        current &&
        !current.t.masked &&
        current.t.expandable?.map((direction) => {
          const up = direction === 'upstream'
          const label = up ? '展开直接上游' : '展开直接下游'
          return (
            <button
              type="button"
              className="gridExpand"
              key={direction}
              aria-label={label}
              title={label}
              data-direction={direction}
              style={{
                left: current.x + width / 2 + (up ? -width / 2 : width / 2),
                top: current.y + (current.y === top || (!up && current.y + height < fullHeight) ? height : 0),
              }}
              onClick={() => onExpand(direction)}
            >
              <Plus size={14} strokeWidth={2.6} />
            </button>
          )
        })}
      {hover && cell && (
        <GridTip
          rect={hover.rect}
          edge={hover.edge}
          cell={cell}
          related={links.filter((l) => getId(l.peer) === hot)}
          absent={cell.parents.some((key) => !positions.has(getId(key)))}
        />
      )}
    </>
  )
}
