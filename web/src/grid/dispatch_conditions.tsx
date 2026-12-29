import React, { useLayoutEffect, useRef } from 'react'
import { ArrowUpRight, ChevronLeft, ChevronRight, LocateFixed } from 'lucide-react'
import { describeRequirement, showExecution, showTime } from '../desk_client'
import {
  getObservationKey,
  pageSize,
  type Candidate,
  type ConditionGroup,
  type DecisionNode,
  type DecisionPage,
  type TraceVisit,
  type TraceTarget,
} from './dispatch_records'
import { getVertexId } from './dag_layout'

const decisions = { SATISFIED: '已满足', WAITING: '等待中', IMPOSSIBLE: '无法满足' }

function describeRole(candidate: Candidate, historical: boolean, used: boolean) {
  const { reason, matched, state } = candidate
  if (used) return matched ? '放行依据' : '计数依据，未命中'
  if (matched) return historical ? '已命中，未采用' : '已命中'
  if (reason === 'switching') return '换版中'
  if (reason === 'missing') return '未登记'
  if (reason === 'pending') return state === 'Running' ? '运行中，等待结果' : '等待结果'
  return '未命中'
}

function GroupSummary({ row, historical }: { row: ConditionGroup; historical: boolean }) {
  return (
    <div className="decisionGroup">
      <div className="line">
        <strong>
          {row.rule} · 门槛 {row.n}
        </strong>
        <b>
          {decisions[row.verdict]}
          {historical && row.matched && !row.used && ' · 未采用'}
        </b>
      </div>
      <small>
        命中 {row.matched_count} · 等待 {row.waiting} · {row.settled ? '候选均已确定' : '仍有未决候选'}
      </small>
    </div>
  )
}

type CandidateProps = {
  row: Candidate
  historical: boolean
  used: boolean
  selected: boolean
  peer?: DecisionNode
  locate: () => void
  follow: () => void
}

function CandidateRow({ row, historical, used, selected, peer, locate, follow }: CandidateProps) {
  const role = describeRole(row, historical, used)
  return (
    <button
      className="decisionLeaf"
      aria-pressed={peer ? selected : undefined}
      onClick={peer ? locate : follow}
      disabled={!peer && !row.execution_id}
    >
      <span className="line">
        <b>{row.key.task_instance_id}</b>
        {peer ? (
          <LocateFixed size={14} />
        ) : (
          !!row.execution_id && (
            <span className="decisionFollow">
              追溯执行
              <ArrowUpRight size={14} />
            </span>
          )
        )}
      </span>
      <small>
        {row.key.as_of_date}
        {row.version != null && ' · v' + row.version}
        {!!row.execution_id && ' ' + showExecution(row.execution_number ?? undefined) + ' · ID ' + row.execution_id}
        {row.correction_count != null && ' · 修正 ' + row.correction_count}
      </small>
      <small>要求 {describeRequirement(row.required)}</small>
      <span className="decisionResult">
        {row.state && (
          <>
            <i className="stateSwatch" data-state={row.state} />
            {row.state}
          </>
        )}
        <strong data-used={used}>{role}</strong>
      </span>
      {historical && row.corrected_at && (
        <small className="decisionCorrection">
          后续修正 {row.corrected_state} · {showTime(row.corrected_at)}
        </small>
      )}
    </button>
  )
}

type PanelProps = {
  data: DecisionPage
  visit: TraceVisit
  goTo: (target: TraceTarget) => void
  setPage: (offset: number, position?: number) => void
}
export function DispatchConditions({ data, visit, setPage, goTo }: PanelProps) {
  const body = useRef<HTMLDivElement>(null)
  const { offset, position } = visit
  const { total, conditions, bypassed } = data
  const restricted = data.conditions_restricted ?? data.restricted
  const nodes = new Map(data.items.map((item) => [getVertexId(getObservationKey(item)), item]))
  const historical = visit.mode === 'dispatch'
  const automatic = historical && !bypassed
  const recorded = data.frame != null
  useLayoutEffect(() => {
    const list = body.current!
    const row = list.querySelector<HTMLElement>('[aria-pressed=true]')
    list.scrollTop = row ? row.offsetTop - (list.clientHeight - row.offsetHeight) / 2 : 0
  }, [offset, position])
  return (
    <aside className="decisionPanel" aria-label="判定明细">
      <div className="decisionSummary">
        <div className="line">
          <h3>放行条件</h3>
          <b>
            v{data.version} {showExecution(data.execution_number)} · ID {data.execution_id}
          </b>
        </div>
        {!historical ? (
          <>
            <p>核对时刻 {showTime(data.observed_at)}</p>
            <small>按当前定义和最新执行重新核对</small>
          </>
        ) : recorded ? (
          <>
            <p title={data.dispatched_at!}>
              首次派发 {showTime(data.dispatched_at!)} · 帧 {data.frame}
            </p>
            <small>{bypassed ? '人工绕过，未采用依赖' : '自动判定 · 实际读取的内容请核对业务日志'}</small>
          </>
        ) : (
          <p>{data.dispatched ? '当时未记录' : '本次执行尚未派发'}</p>
        )}
      </div>
      <div className="decisionList" aria-label="依赖条件" ref={body}>
        {restricted ? (
          <p className="empty">依据受限，无法核实完整条件。</p>
        ) : (
          <>
            {!total && (recorded || !historical) && (
              <p className="empty">{historical ? '本次派发无依赖' : '当前无依赖'}</p>
            )}
            {conditions.map((row, i) => (
              <div className="decisionEntry" key={offset + i} style={{ paddingLeft: Math.min(row.path.length, 4) * 8 }}>
                <span>{[1, ...row.path.map((part) => part + 1)].join('.')}</span>
                {'rule' in row ? (
                  <GroupSummary row={row} historical={automatic} />
                ) : (
                  <CandidateRow
                    row={row}
                    historical={historical}
                    used={automatic && row.used}
                    selected={position === offset + i}
                    peer={nodes.get(getVertexId(getObservationKey(row)))}
                    locate={() => setPage(offset, offset + i)}
                    follow={() => goTo({ id: row.execution_id!, mode: visit.mode })}
                  />
                )}
              </div>
            ))}
          </>
        )}
      </div>
      {!restricted && total > pageSize && (
        <div className="decisionPages">
          <button disabled={!offset} aria-label="上一页条件" onClick={() => setPage(offset - pageSize)}>
            <ChevronLeft size={16} />
          </button>
          <span>
            {offset + 1}–{Math.min(total, offset + pageSize)} / {total}
          </span>
          <button
            disabled={offset + pageSize >= total}
            aria-label="下一页条件"
            onClick={() => setPage(offset + pageSize)}
          >
            <ChevronRight size={16} />
          </button>
        </div>
      )}
    </aside>
  )
}
