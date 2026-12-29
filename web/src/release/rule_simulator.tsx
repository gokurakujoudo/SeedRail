import React, { useState } from 'react'
import {
  collectTargets,
  combination,
  explainReason,
  identity,
  keyName,
  pathName,
  stateName,
  verdictName,
  type Effect,
  type Input,
  type RuleLocation,
  type Side,
} from './rule_model'
import { RuleRequest } from './scenario_rules'

const exceptions = { timeout: '超时', startup: '启动异常', logs: '日志异常' }
const choices = [
  'Success',
  'ManuallySucceeded',
  'Skipped',
  'Failure',
  'Error',
  'Overdue',
  'Cancelled',
  'Abolished',
  'Interrupted',
]
type Choice = { kind: string; code: string }

function Result({ side, task, label }: { side: Side; task: Effect; label: string }) {
  const item = side.tasks.find((row) => identity(row.key) === identity(task.key))
  return (
    <section>
      <div className="ruleVerdict">
        <b>{label}</b>
        <strong data-verdict={side.verdict}>
          {side.verdict ? '整体' + verdictName(side.verdict) : explainReason(side.reason)}
        </strong>
        {side.settled !== null && <small>{side.settled ? '全部已结算' : '仍有未结算项'}</small>}
      </div>
      {item &&
        !item.restricted &&
        item.conditions.map((row) => (
          <div className="ruleBranch" key={pathName(row.path)}>
            <span className="ruleCondition">
              {row.path.length ? pathName(row.path) : '要求'}　
              {row.target ? (
                <>
                  {row.target.task_instance_id} <time>· {row.target.as_of_date}</time>
                </>
              ) : (
                combination(row)
              )}
            </span>
            <b data-verdict={row.verdict}>{verdictName(row.verdict)}</b>
            {row.target && (
              <span className="ruleOutcome">
                原始结果 · {row.outcome ? stateName(row.outcome) : '未假设'} → 有效状态 ·{' '}
                {row.effective_state ? stateName(row.effective_state) : row.settled === false ? '尚未结算' : '未假设'}
              </span>
            )}
            {row.settled === false && <small>尚未全部结算</small>}
          </div>
        ))}
    </section>
  )
}

export function RuleSimulator({
  location,
  task,
  effects,
  close,
}: {
  location: RuleLocation
  task: string
  effects: Effect[]
  close: () => void
}) {
  const [values, setValues] = useState<Record<string, Choice>>({})
  const targets = collectTargets(effects)
  const inputs: Input[] = []
  let invalid = false
  for (const { target } of targets) {
    const choice = values[identity(target)]
    if (!choice?.kind) continue
    if (choice.kind === 'exit') {
      if (!/^-?\d+$/.test(choice.code)) invalid = true
      inputs.push({ ...target, exit_code: choice.code })
    } else if (Object.hasOwn(exceptions, choice.kind)) inputs.push({ ...target, exception: choice.kind })
    else inputs.push({ ...target, state: choice.kind })
  }
  return (
    <section
      className="ruleLab"
      aria-label={'假设上游结果 · ' + task}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.stopPropagation()
          close()
        }
      }}
    >
      <div className="ruleHeading">
        <b>假设上游结果</b>
        <span>{keyName(effects[0].key)}</span>
        <button type="button" onClick={() => setValues({})}>
          恢复示例
        </button>
      </div>
      <p>每个上游只填一次。未提供假设时，保留单项结果，整条依赖不作判断。外组状态由你假设，未经核实。</p>
      {targets.map(({ target, local }) => {
        const id = identity(target)
        const label = keyName(target)
        const choice = values[id] ?? { kind: '', code: '0' }
        const update = (value: Partial<Choice>) => setValues({ ...values, [id]: { ...choice, ...value } })
        return (
          <div className="ruleInput" key={id}>
            <div>
              <b>{target.task_instance_id}</b>
              <small>
                {target.as_of_date} · {local ? '本组' : '仅假设状态'}
              </small>
            </div>
            <select
              aria-label={'假设 · ' + label}
              autoComplete="off"
              value={choice.kind}
              onChange={(e) => update({ kind: e.target.value })}
            >
              <option value="">未提供假设</option>
              <option value="Unsettled">尚未结算（含等待重试）</option>
              {local && (
                <optgroup label="本组执行结果">
                  <option value="exit">按时正常退出</option>
                  {Object.entries(exceptions).map(([key, name]) => (
                    <option value={key} key={key}>
                      {name}
                    </option>
                  ))}
                </optgroup>
              )}
              <optgroup label="有效状态">
                {choices.map((key) => (
                  <option value={key} key={key}>
                    {stateName(key)}
                  </option>
                ))}
              </optgroup>
            </select>
            {choice.kind === 'exit' && (
              <input
                aria-label={'退出码 · ' + label}
                placeholder="退出码"
                autoComplete="off"
                maxLength={4300}
                value={choice.code}
                onChange={(e) => update({ code: e.target.value })}
              />
            )}
          </div>
        )
      })}
      <div aria-live="polite" aria-atomic="true">
        {invalid ? (
          <p className="errorText">请输入十进制整数作为退出码。</p>
        ) : (
          <RuleRequest query={{ ...location, task_id: task, downstream: effects[0].key, inputs }}>
            {(data) => (
              <div className="ruleColumns ruleResults">
                <Result label="main" side={data.before} task={effects[0]} />
                <Result label="支线" side={data.after} task={effects[0]} />
              </div>
            )}
          </RuleRequest>
        )}
      </div>
      <p>失败按没有待重试执行处理。结果只对本次假设有效，不检查实际产物、时间或节点容量，也不会派发任务。</p>
    </section>
  )
}
