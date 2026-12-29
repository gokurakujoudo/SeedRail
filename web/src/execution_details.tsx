import React from 'react'
import { ArrowUpRight } from 'lucide-react'
import { executionTitle, showEvidence, type ExecutionFact, type InputFact, type TaskKey } from './desk_client'
import { DispatchSummary, ExecutionOutcome, ExecutionOutput } from './execution_outcome'
import { DispatchLauncher } from './grid/dispatch_review'
import { RepairLinks } from './repair_links'
import { TaskDefinition } from './task_definition'

type ExecutionProps = {
  run: ExecutionFact
  source: string
  stale: boolean
  readOnly?: boolean
  follow: (key: TaskKey, evidence: InputFact) => void
}

export function ExecutionDetails({ run, source, stale, readOnly, follow }: ExecutionProps) {
  return (
    <>
      {!stale && <DispatchLauncher key={source + '/' + run.execution_id} source={source} id={run.execution_id} />}
      {!readOnly && <RepairLinks run={run} source={source} disabled={stale} />}
      <TaskDefinition run={run} source={source} />
      <ExecutionOutcome run={run} />
      <DispatchSummary run={run} />
      {run.inputs.length > 0 && (
        <>
          <h3>首次放行证据</h3>
          {run.inputs.map((e, i) => (
            <button
              key={i}
              title={executionTitle(e.execution_id)}
              className="upstream"
              onClick={() => follow(e.key, e)}
            >
              {e.key.task_instance_id} · {e.key.as_of_date} · {showEvidence(e)}
            </button>
          ))}
        </>
      )}
      {!stale ? <ExecutionOutput run={run} source={source} /> : <small>日志不可用或未授权</small>}
    </>
  )
}
