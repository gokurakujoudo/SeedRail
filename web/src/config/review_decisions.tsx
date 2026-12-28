import React, { useState } from 'react'
import { GitMerge, Check, MessageSquareWarning } from 'lucide-react'
import { showTime } from '../desk_client'
import { PolicySummary } from './policy_panel'
import { showOutcome } from './review_samples'
import {
  describeStatus,
  type ReviewDetail,
  type ReviewRound,
  type ReviewAction,
  type ReviewScenario,
} from './review_models'

export function ReviewDecisions({
  review: r,
  round,
  voter,
  merger,
  act,
  scenarios,
  trial,
  setTrial,
  inspect,
}: {
  review: ReviewDetail
  round: ReviewRound
  voter: boolean
  merger: boolean
  act: ReviewAction
  scenarios: ReviewScenario[]
  trial: string
  setTrial: (id: string) => void
  inspect: (id: string) => void
}) {
  const [message, setMessage] = useState('')

  const [note, setNote] = useState('')
  const decide = (action: string) =>
    act(action, { message, trial: action === 'withdraw' ? '' : trial }, () => {
      setMessage('')
      setTrial('')
    })
  const skips = round.checks.at(-1)?.results.filter((item) => item.after.skipped).length ?? 0
  const events = round.events.filter((e) => !e.data.side)
  return (
    <div className="decisionDesk">
      <section className="reviewTimeline">
        <h3>评审记录 · {events.length}</h3>
        {events.map(({ id, actor, action, created, data }) => {
          const scenario = scenarios.find((s) => s.id === data.trial)
          return (
            <article key={id}>
              <div className="prBar">
                <strong>
                  {actor} · {describeStatus(action)}{' '}
                  {data.official && '→ main v' + data.official + (data.activate ? ' · 已激活' : ' · 未激活')}
                </strong>
                <small>{showTime(created)}</small>
              </div>
              {data.message && <div className="noteText">{data.message}</div>}
              {scenario && (
                <button className="textButton" onClick={() => inspect(scenario.id)}>
                  {scenario.title} · {showOutcome(scenario.report.after)}
                </button>
              )}
              {data.approvals && <p>合并时批准人 · {data.approvals.join('、')}</p>}
              {data.policy && (
                <details>
                  <summary>当时的策略</summary>
                  <PolicySummary rule={data.policy} />
                </details>
              )}
            </article>
          )
        })}
      </section>
      {(voter || merger) && (
        <div className="decisionBar">
          {voter && (
            <section>
              <h3>评审决定</h3>
              {skips > 0 && <p>本轮有 {skips} 项跳过，批准时须填写放行说明。</p>}
              <label>
                关联情景
                <select value={trial} onChange={(e) => setTrial(e.target.value)}>
                  <option value="">不关联</option>
                  {scenarios.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.title} · {s.report.sample.day ?? '停用检查'} · {s.origin} · {showOutcome(s.report.after)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                评审意见
                <textarea
                  placeholder="说明业务判断，求值通过仍可要求修改"
                  maxLength={3000}
                  value={message}
                  onChange={(e) => setMessage(e.target.value)}
                />
              </label>
              <div className="prBar">
                <button
                  disabled={!['passed', 'partial', 'skipped'].includes(r.checks) || (skips > 0 && !message.trim())}
                  onClick={() => decide('approve')}
                >
                  <Check size={14} />
                  批准
                </button>
                <button onClick={() => decide('request_changes')}>
                  <MessageSquareWarning size={14} />
                  要求修改
                </button>
                <button className="quiet" onClick={() => decide('withdraw')}>
                  撤回决定
                </button>
              </div>
            </section>
          )}
          {merger && (
            <section>
              <h3>
                合并至 main <small>整份替换 · 删除支线</small>
              </h3>
              <p>{r.rounds.at(-1)?.activate ? '合并后立即激活新版' : '合并后保持原激活状态'}</p>
              <label>
                合并备注
                <textarea value={note} maxLength={3000} onChange={(e) => setNote(e.target.value)} />
              </label>
              {r.checks === 'partial' && <p className="errorText">请说明为何接受失败的正式情景。</p>}
              <div className="prBar">
                <button
                  className="primary"
                  disabled={!!r.blockers.length || (r.checks === 'partial' && !note.trim())}
                  onClick={() =>
                    confirm('确认将整份支线合并到 main v' + r.official + '？') && act('merge_review', { message: note })
                  }
                >
                  <GitMerge size={14} />
                  合并 PR
                </button>
                <small>{r.blockers.map(describeStatus).join(' · ')}</small>
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  )
}
