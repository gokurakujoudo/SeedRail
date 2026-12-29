import React, { useContext, useEffect, useState } from 'react'
import { SessionContext, sendRequest } from '../desk_client'
import type { RuleQuery, RuleReport } from './rule_model'
import { isRuleSide } from './rule_validation'

function errorMessage(error: { status?: number; code?: string }) {
  if (error.status === 403 || error.status === 401) return '权限已变化，请重新核对身份。'
  if (error.code === 'unknown_trial') return '试跑已失效，请重新试跑。'
  if (error.code === 'unknown_review') return '原评审已不可用，请刷新情景。'
  if (error.status === 422) return '请核对假设、日期和退出码。'
  return '解释暂不可用，仍可核对原始定义。'
}

// Each mounted query owns exactly one request. A prop change drops the visible
// result before any effect runs, even if an earlier fetch ignores cancellation.
export function RuleRequest({
  query,
  children,
}: {
  query: RuleQuery
  children: (report: RuleReport) => React.ReactNode
}) {
  const session = useContext(SessionContext)
  if (!session) return null
  const payload = JSON.stringify(query)
  const owner = [session.tab, session.principal, session.rights, session.folders]
  return <Observation key={JSON.stringify([owner, payload])} payload={payload} show={children} />
}

function Observation({ payload, show }: { payload: string; show: (report: RuleReport) => React.ReactNode }) {
  const session = useContext(SessionContext)
  const [attempt, retry] = useState(0)
  const [problem, fail] = useState<{ status?: number; code?: string }>()
  const [result, setResult] = useState<RuleReport>()
  useEffect(() => {
    const controller = new AbortController()
    const input: RuleQuery = JSON.parse(payload)
    void sendRequest<RuleReport>('config/explain_release', session, input, controller.signal)
      .then((row) => {
        if (
          !row ||
          row.format_version !== 1 ||
          typeof row.interpreter !== 'string' ||
          !row.interpreter.trim() ||
          row.pr !== input.pr ||
          row.revision !== input.revision ||
          row.scenario_id !== input.scenario_id ||
          row.task_id !== (input.task_id ?? null) ||
          row.downstream?.task_instance_id !== input.downstream?.task_instance_id ||
          row.downstream?.as_of_date !== input.downstream?.as_of_date ||
          !isRuleSide(row.before) ||
          !isRuleSide(row.after)
        ) {
          throw Error('解释材料与当前情景不符。')
        }
        if (!controller.signal.aborted) setResult(row)
      })
      .catch((error) => {
        if (!controller.signal.aborted) fail(error)
      })
    return () => controller.abort()
    // Renewing the idle deadline leaves the binding and this frozen pair intact.
  }, [payload, attempt, session.lifetime, session.csrf, session.tab])
  if (problem)
    return (
      <div className="ruleIssue" role="status">
        {errorMessage(problem)}
        {problem.status !== 401 && problem.status !== 403 && (
          <button
            type="button"
            onClick={() => {
              fail(undefined)
              retry(attempt + 1)
            }}
          >
            重试解释
          </button>
        )}
      </div>
    )
  return result ? (
    show(result)
  ) : (
    <small role="status" className="ruleIssue">
      正在核对放行条件…
    </small>
  )
}
