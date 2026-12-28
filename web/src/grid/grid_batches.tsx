import React, { useEffect, useMemo, useRef, useState } from 'react'
import { X } from 'lucide-react'
import { ExecutionFact, showTime, useSnapshot, ViewPage } from '../desk_client'
import { DefinitionDiff } from '../version_comparison'
import { getId } from './grid_order'
import './grid_batches.css'

type Change = { task: string; version: number; restricted: boolean }
type Receipt = {
  day: string
  submission: string
  waiting: boolean
  kept?: boolean
  official: number | null
  changes: Change[]
}
type Batch = { id: string; kind: keyof typeof kinds; created: string; days: Receipt[] }
type Mark = Change & { receipt: Receipt }
export type GridJournal = {
  batches?: Batch[]
  batches_incomplete?: boolean
  registered_total?: number
  registered_counts?: Record<string, number>
  next_page?: { day: string; task: string }
}
const kinds = { automatic: '自动接续', manual: '手工登记', offline: '离线导入', history: '历史补登' }
const noBatches: Batch[] = []

function showBatch(batch: Batch) {
  const label = batch.created && showTime(batch.created)
  const waiting = batch.days.some((d) => d.waiting)
  const id = batch.id.slice(0, 8)
  return [kinds[batch.kind], label, id, waiting && '等待生效'].filter(Boolean).join(' · ')
}

export function useBatchOverlay(data?: GridJournal & { source: string }) {
  const [selection, select] = useState({ id: '', source: '' })
  const [cell, inspect] = useState('')
  const entries = data?.batches ?? noBatches
  const batch = data?.source === selection.source ? entries.find((b) => b.id === selection.id) : undefined
  const marks = useMemo(() => {
    const result = new Map<string, Mark>()
    for (const receipt of batch?.days ?? []) {
      for (const change of receipt.changes) {
        const id = getId({ task_instance_id: change.task, as_of_date: receipt.day })
        result.set(id, { ...change, receipt })
      }
    }
    return result
  }, [batch])
  const mark = marks.get(cell)
  const choose = (id: string) => {
    inspect('')
    select({ id, source: data?.source ?? '' })
  }
  const created = [...marks.values()].filter((m) => !m.version).length
  const controls = (
    <>
      {!!entries.length && (
        <select aria-label="登记批次" value={batch?.id || ''} onChange={(e) => choose(e.target.value)}>
          <option value="">按登记批次回看</option>
          {entries.map((b) => (
            <option value={b.id} key={b.id}>
              {showBatch(b)}
            </option>
          ))}
        </select>
      )}
      {data?.batches_incomplete && <span role="status">部分登记来源不完整</span>}
      {batch && (
        <>
          {marks.size ? (
            <span title="标记统计本页实际登记，点击带标记的格子查看登记定义">
              <i className="batchAdd" />
              新增 {created}
              <i className="batchReplace" />
              换版 {marks.size - created}
            </span>
          ) : (
            <span role="status">等待整批生效</span>
          )}
          <details className="batchJournal">
            <summary>本页 {batch.days.length} 个每日回执</summary>
            <div>
              <strong>批次参考号 · {batch.id}</strong>
              {batch.days.map((d) => (
                <div key={d.submission}>
                  <b>{d.day}</b> {d.official && 'main v' + d.official} ·{' '}
                  {d.waiting ? '等待生效' : d.kept ? '全部保留' : d.changes.length + ' 格变动'}
                  <code title="每日回执参考号">{d.submission}</code>
                </div>
              ))}
            </div>
          </details>
          <button onClick={() => choose('')}>退出回看</button>
        </>
      )}
      {mark && data && <RegistrationDialog key={cell} mark={mark} source={data.source} close={() => inspect('')} />}
    </>
  )
  return { controls, marks, inspect }
}

function RegistrationDialog({ mark, source, close }: { mark: Mark; source: string; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    dialog.current?.showModal()
  }, [])
  return (
    <dialog ref={dialog} className="versionDialog" aria-label="登记版本" onClose={close}>
      <header>
        <strong>
          {mark.task} · {mark.receipt.day} · {mark.version ? '本批换版' : '本批新增'}
        </strong>
        <button aria-label="关闭登记版本" onClick={close}>
          <X size={16} />
        </button>
      </header>
      <small>每日回执参考号 · {mark.receipt.submission}</small>
      {mark.restricted ? <p>原版本受限，无法比较登记定义。</p> : <RegistrationDiff mark={mark} source={source} />}
    </dialog>
  )
}

function RegistrationDiff({ mark, source }: { mark: Mark; source: string }) {
  const { version, task, receipt } = mark
  const args = new URLSearchParams({ task_instance_id: task, as_of_date: receipt.day })
  const { data, error } = useSnapshot<ViewPage<ExecutionFact>>('executions?' + args, source)
  if (error) return <p role="alert">{error.message}</p>
  if (!data) return <p>读取登记定义…</p>
  const runs = data.items.filter((r) => r.version === version || r.version === version - 1)
  const definitions = new Map<number, Record<string, unknown>>()
  const extensions = []
  for (const run of runs) {
    if (!run.definition) continue
    const spec = run.definition as Record<string, unknown>
    const deadline = Object.hasOwn(spec, 'registered_deadline') ? spec.registered_deadline : spec.deadline
    definitions.set(run.version, { ...spec, restricted: run.restricted, deadline })
    if (spec.deadline && deadline !== spec.deadline) {
      extensions.push('v' + run.version + ' #' + run.execution_number + ' 至 ' + showTime(String(spec.deadline)))
    }
  }
  if (!definitions.has(version) || (version > 0 && !definitions.has(version - 1))) {
    return <p role="alert">登记版本不可用，无法查看完整差异。</p>
  }
  return (
    <>
      {!!extensions.length && <small>执行延期不改变登记截止 · {extensions.join('，')}</small>}
      <DefinitionDiff
        registered
        added={version === 0}
        before={definitions.get(version - 1) ?? {}}
        after={definitions.get(version)!}
        leftLabel={'登记前 v' + (version - 1)}
        rightLabel={'本批 v' + version}
      />
    </>
  )
}
