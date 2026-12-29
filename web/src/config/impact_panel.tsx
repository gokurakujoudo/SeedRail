import React, { useEffect, useRef, useState } from 'react'
import { GitFork, RefreshCw, X } from 'lucide-react'
import { describeRequirement, showTime, type RouteState, type TaskKey } from '../desk_client'
import { openDocument } from '../document_navigation'
import { getReference } from './config_client'
import { ImpactReferences } from './impact_references'
import { blockedTab } from './reference_routes'
import { describeIdentity, type SourceHit, type TaskImpact, type ImpactReport } from './impact_models'
import type { ConfigDesk } from './use_config_desk'
import './impact_styles.css'

export { describeIdentity } from './impact_models'

type PanelProps = {
  desk: ConfigDesk
  template: string
  source: string
  task?: string
  auto?: boolean
  close?: () => void
}
export function ImpactPanel({ desk, template, source, task = '', auto, close }: PanelProps) {
  const [open, setOpen] = useState(!!close)
  const [generation, refresh] = useState(0)
  const [report, receive] = useState<ImpactReport>()
  const [message, show] = useState('')
  const [blocked, setBlocked] = useState(false)
  const modal = useRef<HTMLDialogElement>(null)
  const active = open || !!auto
  useEffect(() => {
    if (!active) return
    let cancelled = false
    setBlocked(false)
    receive(undefined)
    show('')
    desk
      .callConfig<ImpactReport>('impact', { template, source })
      .then((result) => {
        if (!cancelled) receive(result)
      })
      .catch((error) => {
        if (!cancelled) show(error.message)
      })
    return () => {
      cancelled = true
    }
  }, [template, source, generation, active, desk.catalog])
  useEffect(() => {
    if (open) modal.current?.showModal?.()
  }, [open])
  const before = report?.before,
    after = report?.after
  const removed = before?.task_names?.filter((k) => !after?.task_names?.includes(k)) || []
  const added = after?.task_names?.filter((k) => !before?.task_names?.includes(k)) || []
  const changed = before?.enabled && after?.enabled && describeIdentity(before) !== describeIdentity(after)
  const runtime = report?.runtime
  const limited = report?.restricted || runtime?.restricted || report?.truncated || runtime?.truncated
  function hideImpact() {
    setOpen(false)
    close?.()
  }
  function visit(route: RouteState) {
    setBlocked(!openDocument(route))
  }
  function readFile(row: SourceHit) {
    visit({ page: 'config', ...getReference(row), line: String(row.line) })
  }
  function visitTask({ task_instance_id: id, as_of_date: date }: TaskKey, version: number, eid?: number) {
    if (runtime)
      visit({
        page: 'tasks',
        id,
        date,
        source: runtime.source,
        ...(eid != null ? { run: String(eid) } : { runVersion: String(version) }),
      })
  }
  function showImpact() {
    if (auto && (message || report)) refresh((n) => n + 1)
    setOpen(true)
  }
  function showLink(item: TaskImpact, index: number) {
    return (
      <tr key={index}>
        <td>
          <button
            type="button"
            title="在新标签页查看任务"
            onClick={() => visitTask(item.key, item.version, item.execution)}
          >
            {item.key.task_instance_id}
          </button>{' '}
          · v{item.version}
          {item.number ? ' #' + item.number : ''}
        </td>
        <td>{item.key.as_of_date}</td>
        <td>{item.condition ?? item.state}</td>
        <td>
          {item.target.task_instance_id} · {item.target.as_of_date}
          {item.target_version != null ? ' · v' + item.target_version : ''}
          {item.target_number ? ' · #' + item.target_number : ''}
        </td>
        <td>{describeRequirement(item.required)}</td>
      </tr>
    )
  }
  const matchesTask = (item: TaskImpact) => !task || item.target.task_instance_id.endsWith('.' + task)
  return (
    <>
      {!close && (
        <button type="button" onClick={showImpact} title="查看接续、候选依赖与派发依据">
          <GitFork size={14} />
          下游影响
          {auto &&
            (message
              ? ' · 未核实'
              : !report
                ? ' · 核对中'
                : after?.error || report.observation !== 'current' || limited
                  ? ' · 范围受限'
                  : changed || removed.length
                    ? ' · 有变更'
                    : ' · 已核对')}
        </button>
      )}
      {open && (
        <dialog
          className="impactPanel"
          aria-label="下游影响"
          ref={modal}
          onCancel={hideImpact}
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              e.stopPropagation()
              e.preventDefault()
              hideImpact()
            }
          }}
        >
          <header>
            <h3>
              {template}
              {task ? '.' + task : ''} · 下游影响
            </h3>
            <button type="button" disabled={!message && !report} onClick={() => refresh((n) => n + 1)}>
              <RefreshCw size={14} />
              重新核对
            </button>
            <button type="button" onClick={hideImpact}>
              <X size={14} />
              返回
            </button>
          </header>
          {blocked && (
            <p role="alert" className="notice">
              {blockedTab}
            </p>
          )}
          <div className="impactBody" aria-busy={!report && !message}>
            {!report ? (
              message ? (
                <p role="alert">未核实 · {message}</p>
              ) : (
                <div className="impactProgress">
                  <progress aria-label="正在核对下游影响" />
                  <span>正在核对当前激活版、可见模板和生产登记…</span>
                </div>
              )
            ) : (
              <>
                <p>
                  当前激活 {report.official ? 'v' + report.official : ''} <code>{describeIdentity(report.before)}</code>{' '}
                  → 目标 <code>{describeIdentity(report.after)}</code>
                </p>
                {changed && (
                  <p className="impactCaution">
                    身份参数变化可能让旧编排合并，或改变同一 ID
                    的含义。同日先登记的接续会保留，普通任务可能来自不同参数组合。
                  </p>
                )}
                {!after?.error && (
                  <p>
                    不再提供　{removed.join(' · ') || '—'}　　　 新增　{added.join(' · ') || '—'}
                  </p>
                )}
                <p>既有依赖仍查原 ID 和业务日。缺实例时等待。不会自动迁移、改名或重跑下游。</p>
                {limited && <p className="impactCaution">范围受限 · 仅列有权查看的内容，每类最多 300 项。</p>}
                <ImpactReferences hits={report.references} task={task} readFile={readFile} />
                {!runtime ? (
                  <p>
                    {report.observation === 'offline'
                      ? 'Scheduler 暂不可用 · 运行影响未核实'
                      : '运行影响需要对应目录的正式执行权限'}
                  </p>
                ) : (
                  <>
                    <h3>
                      未来接续{' '}
                      <small>
                        {showTime(runtime.observed_at)} · 只核对已登记的下一次接续，未覆盖其他参数及后续日期
                      </small>
                    </h3>
                    <table>
                      <thead>
                        <tr>
                          <th>原组</th>
                          <th>目标业务日</th>
                          <th>新组或引用</th>
                          <th>检查结果</th>
                        </tr>
                      </thead>
                      <tbody>
                        {runtime.future.map((r, i) => (
                          <tr key={i}>
                            <td>
                              <button
                                type="button"
                                title="在新标签页查看任务"
                                onClick={() => visitTask(r.key, r.version)}
                              >
                                {r.group}
                              </button>{' '}
                              · {r.key.as_of_date}
                              {r.paused ? ' · 已暂停' : ''}
                            </td>
                            <td>{r.day || '—'}</td>
                            <td>
                              {r.after ||
                                r.targets?.map((t) => t.task + ' → ' + t.target + ' · ' + t.day).join(' / ') ||
                                '—'}
                            </td>
                            <td className={r.problem || r.conflict ? 'impactCaution' : ''}>
                              {r.problem
                                ? '未核实 · ' + r.problem
                                : r.conflict === 'confirmed'
                                  ? '同组同日冲突'
                                  : r.conflict
                                    ? '恢复后可能冲突'
                                    : r.after && r.after !== r.group
                                      ? '目标改变'
                                      : '未发现冲突'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    <h3>
                      未派发候选 <small>ANY 的单项变动不一定阻塞任务。</small>
                    </h3>
                    <table>
                      <thead>
                        <tr>
                          <th>下游</th>
                          <th>业务日</th>
                          <th>条件</th>
                          <th>依赖目标</th>
                          <th>要求</th>
                        </tr>
                      </thead>
                      <tbody>{runtime.candidates.filter(matchesTask).map(showLink)}</tbody>
                    </table>
                    <h3>
                      历史派发证据 <small>仅证明调度时观察到的状态，已派发的任务继续。</small>
                    </h3>
                    <table>
                      <thead>
                        <tr>
                          <th>下游</th>
                          <th>业务日</th>
                          <th>观察结果</th>
                          <th>派发依据</th>
                          <th>要求</th>
                        </tr>
                      </thead>
                      <tbody>{runtime.evidence.filter(matchesTask).map(showLink)}</tbody>
                    </table>
                  </>
                )}
              </>
            )}
          </div>
        </dialog>
      )}
    </>
  )
}
