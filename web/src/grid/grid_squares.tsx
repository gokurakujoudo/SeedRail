import React, { useEffect, useMemo, useState } from 'react'
import { Plus } from 'lucide-react'
import { createPortal } from 'react-dom'
import { showExecution, showEvidence, showTime, TaskKey } from '../desk_client'
import { placeCells, width, height, square, top } from './grid_geometry'
import { getId, showStart, GridCell } from './grid_order'
import { showGridState } from './grid_status'
import { GridLines, GridLink } from './grid_links'
import { ForecastTip, type ForecastPositions, type GridForecast } from './grid_forecast'
import './grid_squares.css'

type Positions = ReturnType<typeof placeCells>
type Direction = Exclude<GridLink['direction'], 'creation'>
type Hover = { id: string; rect: DOMRect; edge: number; forecast: boolean }
type SquareProps = {
  anchor: string
  positions: Positions
  forecasts: ForecastPositions
  shown: Positions
  all: ReadonlyMap<string, { x: number; y: number; t: GridCell | GridForecast }>
  focus: string
  links: GridLink[]
  fullWidth: number
  fullHeight: number
  marks?: ReadonlyMap<string, { version: number }>
  onSelect: (key: TaskKey, inspect?: boolean) => void
  onExpand?: (direction: Direction) => void
}

function GridTip({ hover: { rect, edge }, children }: { hover: Hover; children: React.ReactNode }) {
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
      {children}
    </div>,
    document.body,
  )
}

function InstanceTip({ cell, related, absent }: { cell: GridCell; related: GridLink[]; absent: boolean }) {
  return (
    <>
      <strong>{cell.key.task_instance_id}</strong>
      <div>
        <b>{cell.state}</b> · {cell.key.as_of_date}
        {!cell.masked && ' · v' + cell.version}
      </div>
      {!cell.masked && (
        <>
          <div>
            {cell.phase === 'future' ? '未来 · 已登记，未派发' : '历史 · 最新执行'}
            {cell.attempts ? ' #' + cell.attempts : ''}
          </div>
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
          {cell.created_by && (
            <div className="tipRelation">
              创建者 · {cell.created_by.key.task_instance_id} · {cell.created_by.key.as_of_date}
              {' · v' + cell.created_by.version}
              {cell.created_by.execution_number && ' #' + cell.created_by.execution_number}
            </div>
          )}
          {cell.switching && <div>等待换版</div>}
          {cell.restricted && <div>存在受限依赖</div>}
          {absent && <div>有上游未登记或范围外</div>}
          {cell.more && <div>更多派发依据见执行历史</div>}
          {related.map(({ direction, recorded, restricted, facts }) => (
            <div key={direction} className="tipRelation">
              {direction === 'creation'
                ? recorded
                  ? 'Seeder · 实际创建'
                  : 'Seeder · 预计创建'
                : (direction === 'upstream' ? '上游' : '下游') +
                  ' · ' +
                  (recorded ? '派发依据' : restricted ? '候选 · 派发依据受限' : '未用候选')}
              {facts.slice(-1).map(({ run, input, execution_number }) => (
                <small key={run}>
                  {showExecution(execution_number)} ← {showEvidence(input, showGridState(input.state))}
                  <br />
                  全局执行 ID：{run} ← {input.execution_id || '—'}
                </small>
              ))}
            </div>
          ))}
        </>
      )}
    </>
  )
}

export function GridSquares({
  anchor,
  positions,
  forecasts,
  all,
  shown,
  focus,
  links,
  fullWidth,
  fullHeight,
  marks,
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
  const current = all.get(focus)
  const hot = hover?.id || ''
  const cell = hover?.forecast ? undefined : shown.get(hot)?.t
  const plans = forecasts
  const forecast = hover?.forecast && plans.get(hover.id)?.t
  function events(id: string, forecast: boolean) {
    const reveal = (e: React.SyntheticEvent<HTMLElement>) =>
      setHover({
        id,
        forecast,
        rect: e.currentTarget.getBoundingClientRect(),
        edge: e.currentTarget.closest('.matrixPane')!.getBoundingClientRect().right,
      })
    const hide = () => setHover(undefined)
    return {
      onMouseEnter: reveal,
      onMouseLeave: hide,
      onFocus: reveal,
      onBlur: hide,
      onKeyDown: (e: React.KeyboardEvent) => {
        if (e.key === 'Escape') hide()
      },
    }
  }
  const nodes = useMemo(() => {
    const peers = new Map(links.map((l) => [getId(l.peer), l.direction]))
    return [...positions].map(([id, { x, y, t }]) => {
      const mark = shown.has(id) && marks?.get(id)
      const change = mark && (mark.version ? '换版 v' + (mark.version - 1) + ' → v' + mark.version : '新增 v0')
      return (
        <button
          className="matrixCell"
          style={{ left: x + (width - square) / 2, top: y + (height - square) / 2 }}
          key={id}
          data-phase={t.masked ? undefined : t.phase}
          data-batch-change={mark ? (mark.version ? 'replaced' : 'added') : undefined}
          data-state={t.state}
          data-anchor={t.key.task_instance_id === anchor}
          aria-pressed={id === focus}
          data-peer={peers.get(id)}
          data-masked={!!t.masked}
          disabled={!shown.has(id)}
          aria-disabled={t.masked || undefined}
          aria-label={[t.key.task_instance_id, t.key.as_of_date, t.state, change].filter(Boolean).join(' ')}
          {...events(id, false)}
          onClick={() => {
            setHover(undefined)
            if (!t.masked) onSelect(t.key)
          }}
          onDoubleClick={() => {
            if (!t.masked) onSelect(t.key, true)
          }}
        />
      )
    })
  }, [links, positions, shown, focus, onSelect, anchor, marks])
  return (
    <>
      {nodes}
      {[...plans].map(([id, { x, y, t }]) => (
        <button
          type="button"
          aria-pressed={id === focus}
          onClick={() => onSelect(t.key)}
          key={id}
          className="matrixForecast"
          data-blocked={t.blocked || undefined}
          data-anchor={t.key.task_instance_id === anchor}
          aria-label={[t.key.task_instance_id, t.key.as_of_date, t.blocked ? '未 Seed' : '待 Seed'].join(' ')}
          aria-describedby={forecast && hover?.id === id ? 'grid-hover' : undefined}
          style={{ left: x + (width - square) / 2, top: y + (height - square) / 2 }}
          {...events(id, true)}
        />
      ))}
      <GridLines coords={all} focus={focus} links={links} hot={hot} width={fullWidth} height={fullHeight} />
      {onExpand &&
        current &&
        (!('masked' in current.t) || !current.t.masked) &&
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
      {hover && forecast && (
        <GridTip hover={hover}>
          <ForecastTip forecast={forecast} />
        </GridTip>
      )}
      {hover && cell && (
        <GridTip hover={hover}>
          <InstanceTip
            cell={cell}
            related={links.filter((l) => getId(l.peer) === hot)}
            absent={cell.parents.some((key) => !all.has(getId(key)))}
          />
        </GridTip>
      )}
    </>
  )
}
