import React from 'react'
import { combination, keyName, pathName, stateName, type Condition, type Effect, type TaskPair } from './rule_model'

function Clause({ row }: { row: Condition }) {
  return (
    <li className="ruleBranch">
      <div>
        <small>{pathName(row.path)}　</small>
        <b>{row.target ? keyName(row.target) : combination(row)}</b>
      </div>
      {row.target && (
        <>
          {row.required === null && <strong>默认接受跳过</strong>}
          <div className="ruleStates">
            {['Success', 'ManuallySucceeded', 'Skipped'].map((state) => (
              <span key={state} data-accepted={row.accepts!.includes(state)}>
                {stateName(state)} · {row.accepts!.includes(state) ? '接受' : '不接受'}
              </span>
            ))}
          </div>
          <details>
            <summary>全部接受状态</summary>
            {row.accepts!.map(stateName).join('、')}
          </details>
        </>
      )}
    </li>
  )
}

export function Policy({ task, label, restricted }: { task: Effect; label: string; restricted: boolean }) {
  const allowed = task.allowed?.join('、')
  return (
    <section className="rulePolicy">
      <div className="ruleHeading">
        <b>{label}</b>
        {task.seeder && <span>接续任务 · 退出码 3 表示组未激活或已禁用</span>}
        {task.skip_when ? (
          <span>首次登记先跳过，以下只说明实际运行时的规则</span>
        ) : (
          task.initial_state === 'Paused' && <span>初始暂停</span>
        )}
      </div>
      <div className="ruleCodes">
        <span>成功退出码</span>
        {allowed && allowed.length > 34 ? (
          <details>
            <summary>查看全部允许码</summary>
            {allowed}
          </details>
        ) : (
          <b>{allowed ? '仅 ' + allowed : '未限制'}</b>
        )}
      </div>
      <div className="ruleStates">
        {['0', '2', '3', '99'].map((value) => (
          <span key={value} data-state={task.examples[value]}>
            返回 {value} · {stateName(task.examples[value])}
          </span>
        ))}
      </div>
      {!restricted &&
        (task.conditions.length ? (
          <ol>
            {task.conditions.map((row) => (
              <Clause key={pathName(row.path)} row={row} />
            ))}
          </ol>
        ) : (
          <small>无依赖要求</small>
        ))}
    </section>
  )
}

export function Changes({ entry, labels }: { entry: TaskPair; labels: [string, string] }) {
  return (
    <>
      {entry.exclusive && <span>仅 {entry.first ? labels[0] : labels[1]}</span>}
      {entry.codes.map((change) => (
        <span key={change}>{change}</span>
      ))}
      {[...entry.changed].map(([path, changes]) => (
        <span key={path}>
          条件 {path} ·{' '}
          {changes.map((change) => (
            <b key={change}>{change}</b>
          ))}
        </span>
      ))}
      {entry.restricted && <span>依赖受限，无法比较依赖要求</span>}
    </>
  )
}
