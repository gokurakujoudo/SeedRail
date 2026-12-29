import React, { useRef, useState } from 'react'
import { ChevronDown, ChevronRight, FlaskConical, ListTree } from 'lucide-react'
import {
  explainReason,
  identity,
  keyName,
  pairTasks,
  type Effect,
  type RuleLocation,
  type RulePair,
  type TaskPair,
} from './rule_model'
import { Policy, Changes } from './rule_policy'
import { RuleSimulator } from './rule_simulator'
import { isRuleSide } from './rule_validation'
import './release_table.css'

export type Jump = (task: string, button: HTMLButtonElement) => void
type Options = RulePair & {
  location?: RuleLocation
  jump?: Jump
  interpreter?: string
  unchanged?: Set<string>
  labels?: [string, string]
}

export function ReleaseTable(props: Options) {
  if ([props.before, props.after].some((side) => side !== undefined && !isRuleSide(side)))
    return (
      <p role="status" className="ruleIssue">
        解释暂不可用，仍可核对原始定义。
      </p>
    )
  return <RuleTable {...props} />
}

function RuleTable({
  before,
  after,
  jump,
  location,
  unchanged,
  interpreter = before?.interpreter,
  labels = ['main', '支线'],
}: Options) {
  const tasks = pairTasks({ before, after })
  const comparable = before?.available && after?.available && !tasks.some((t) => t.restricted)
  const firstChange = tasks.find((t) => t.modified)
  const [open, expand] = useState(!!firstChange || !comparable)
  const [active, select] = useState('')
  const [expanded, reveal] = useState(
    () => new Set(tasks.filter((t, i) => t.modified || (!firstChange && i < 3)).map((t) => t.id)),
  )
  const headings = useRef(new Map<string, HTMLButtonElement>())
  const trigger = useRef<HTMLButtonElement>(null)
  const trial = useRef<HTMLButtonElement>(null)
  const codes = tasks.filter((t) => t.codes.length).length
  const changes = tasks.reduce((n, t) => n + t.changed.size, 0)
  const exclusive = tasks.filter((t) => t.exclusive)
  const references = new Map<string, Set<TaskPair>>()
  for (const task of tasks) {
    for (const rule of [task.first, task.second]) {
      if (!rule) continue
      if (task.restricted) continue
      for (const row of rule.conditions) {
        if (!row.target) continue
        const id = identity(row.target)
        if (!references.has(id)) references.set(id, new Set())
        references.get(id)!.add(task)
      }
    }
  }
  const pending = useRef('')
  React.useLayoutEffect(() => {
    if (pending.current) {
      headings.current.get(pending.current)!.focus()
      pending.current = ''
    }
  }, [expanded])
  function focusEntry(id: string) {
    pending.current = id
    expand(true)
    reveal(new Set(expanded).add(id))
  }
  function closeTrial() {
    select('')
    trial.current!.focus()
  }
  function toggle() {
    expand(!open)
    select('')
    trigger.current!.focus()
  }
  return (
    <section className="releaseTable" aria-label="放行条件">
      <div className="ruleHeading ruleTop">
        <button type="button" aria-expanded={open} ref={trigger} onClick={toggle}>
          {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}放行条件
        </button>
        {comparable && (
          <>
            {(!exclusive.length || !!codes) && (
              <button
                type="button"
                data-changed={!!codes}
                disabled={!codes}
                onClick={() => focusEntry(tasks.find((t) => t.codes.length)!.id)}
              >
                退出码策略变化 {codes} 项
              </button>
            )}
            {(!exclusive.length || !!changes) && (
              <button
                type="button"
                data-changed={!!changes}
                disabled={!changes}
                onClick={() => focusEntry(tasks.find((t) => t.changed.size)!.id)}
              >
                依赖要求变化 {changes} 项
              </button>
            )}
            {!!exclusive.length && (
              <button type="button" data-changed onClick={() => focusEntry(exclusive[0].id)}>
                仅单侧有定义 {exclusive.length} 项
              </button>
            )}
          </>
        )}
        {[before, after].map(
          (side, i) =>
            side &&
            !side.available && (
              <span key={i} className="ruleIssue">
                {labels[i]} · {explainReason(side.reason)}
              </span>
            ),
        )}
      </div>
      {open && (
        <>
          <p>
            退出码只适用于按时正常退出。超时、启动或日志异常另行判定。
            {interpreter && '按当前规则解释历史定义 · ' + interpreter}
          </p>
          {tasks.map((entry) => {
            const { id, first, second, item, restricted } = entry
            const shown = expanded.has(id)
            const testing = active === id
            const effects = [first, second].filter((row): row is Effect => !!row)
            const dependent =
              !restricted && !effects.some((t) => t.restricted) && effects.some((t) => t.conditions.length)
            const canTry = location && dependent
            return (
              <article className="ruleTask" key={id} data-changed={entry.modified}>
                <div className="ruleHeading">
                  <button
                    type="button"
                    className="ruleTaskName"
                    aria-expanded={shown}
                    ref={(el) => {
                      if (el) headings.current.set(id, el)
                      else headings.current.delete(id)
                    }}
                    onClick={() => {
                      const updated = new Set(expanded)
                      if (shown) updated.delete(id)
                      else updated.add(id)
                      reveal(updated)
                      if (testing) select('')
                    }}
                  >
                    {shown ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                    {item.task_id}
                  </button>
                  <small>{keyName(item.key)}</small>
                  {dependent && unchanged?.has(item.task_id) && <small>下游定义未改</small>}
                  {jump && (
                    <button
                      type="button"
                      aria-label={'查看定义 · ' + item.task_id}
                      onClick={(e) => jump(item.task_id, e.currentTarget)}
                    >
                      <ListTree size={14} />
                      查看定义
                    </button>
                  )}
                </div>
                <div className="ruleDeltas">
                  <Changes entry={entry} labels={labels} />
                </div>
                {shown && (
                  <>
                    <div className="ruleColumns" data-single={!first || !second}>
                      {first && <Policy task={first} label={labels[0]} restricted={restricted} />}
                      {second && <Policy task={second} label={labels[1]} restricted={restricted} />}
                    </div>
                    <div className="ruleHeading ruleActions">
                      {[...(references.get(id) ?? [])].map((ref) => (
                        <button type="button" key={ref.id} onClick={() => focusEntry(ref.id)}>
                          被 {ref.item.task_id} 引用
                        </button>
                      ))}
                      {canTry && (
                        <button
                          type="button"
                          ref={testing ? trial : undefined}
                          aria-expanded={testing}
                          onClick={() => (testing ? closeTrial() : select(id))}
                        >
                          <FlaskConical size={14} />
                          {testing ? '收起试算' : '试算这条依赖'}
                        </button>
                      )}
                    </div>
                    {testing && location && (
                      <RuleSimulator location={location} task={item.task_id} effects={effects} close={closeTrial} />
                    )}
                  </>
                )}
              </article>
            )
          })}
          {tasks.some((t) => !t.restricted && (t.first?.conditions.length || t.second?.conditions.length)) && (
            <p>
              只接受自然成功可用 <code>status.Success.Natural</code>，仍需核对允许的退出码。
            </p>
          )}
        </>
      )}
    </section>
  )
}
