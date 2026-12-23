import React, { useState } from 'react'
import { canAccess, showTime } from '../desk_client'
import type { ConfigDesk } from './use_config_desk'
import { PolicySummary } from './policy_panel'
import { SampleFields, SampleResult } from './review_samples'
import { SourceEditor, type EditorMode } from './source_editor'
import { ProposalForm } from './proposal_form'
import {
  copySample,
  parseSamples,
  describeStatus,
  type PairedReport,
  type ReviewDetail,
  type SaveReview,
  type ReviewRound,
} from './review_models'

const ignoreEdit = () => {}
function ReviewTimeline({ round, copy }: { round: ReviewRound; copy: (result: PairedReport) => void }) {
  return (
    <div className="reviewTimeline">
      {round.events.map((event) => {
        const { data } = event
        return (
          <article key={event.id}>
            <b>
              {event.actor} · {describeStatus(event.action)} {data.official && '→ main v' + data.official + ' · 未激活'}
            </b>{' '}
            <small>{showTime(event.created)}</small>
            {data.side && (
              <pre>
                {data.side === 'before' ? 'main' : '支线'} · L{data.line}　{data.context}
              </pre>
            )}
            {data.message && <p>{data.message}</p>}
            {data.trial && <small>模拟 {data.trial}</small>}
            {data.result && (
              <>
                <SampleResult report={data.result} />
                <button onClick={() => copy(data.result!)}>复制到模拟</button>
              </>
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
    </div>
  )
}

export function ReviewDetailPanel({
  desk: d,
  review: r,
  save,
}: {
  desk: ConfigDesk
  review: ReviewDetail
  save: SaveReview
}) {
  const [selected, selectRound] = useState(r.revision)
  const round = r.rounds[selected - 1]
  const [tab, selectTab] = useState('变更')
  const [mode, changeMode] = useState<EditorMode>('并排')
  const [latest, useLatest] = useState(false)
  const [message, setMessage] = useState('')
  const [side, setSide] = useState('')
  const [line, setLine] = useState('1')
  const [cases, changeCases] = useState(() => round.samples.map(copySample))
  const [privateRuns, setRuns] = useState<(PairedReport & { revision: number })[]>([])
  const [trial, linkTrial] = useState('')
  const current = selected === r.revision
  const open = current && r.state === 'open'
  const mine = d.session.principal === r.owner
  const allowed = (right: string) => canAccess(d.session, right)
  const voter = allowed('config_approve') && !mine
  const merger = allowed('config_merge')
  const participant = d.editor || allowed('config_approve') || merger
  const ref = { template: r.template, pr: r.pr, revision: selected }
  const act = (action: string, body: object = {}) =>
    d.runAction(async () => {
      await save(action, { ...ref, ...body })
      setMessage('')
      linkTrial('')
      setSide('')
    })
  const copy = (result: PairedReport) => {
    changeCases([...cases, copySample(result.sample)])
    selectTab('模拟')
  }
  const runSamples = () =>
    d.runAction(async () => {
      const samples = parseSamples(cases.filter((c) => c.selected))
      const result = await d.callConfig<{ results: PairedReport[] }>('simulate_review', { ...ref, samples })
      setRuns((old) => [...result.results.map((item) => ({ ...item, revision: selected })), ...old])
    })
  const showLatest = !!r.pending_update && latest && current
  return (
    <>
      <section className="card reviewSection">
        <div className="configLine">
          <span className="badge">{describeStatus(r.state)}</span>
          <h2>
            #{r.pr} · {r.title}
          </h2>
          <select
            aria-label="评审轮次"
            value={selected}
            onChange={(e) => {
              selectRound(Number(e.target.value))
              linkTrial('')
              setSide('')
              useLatest(false)
            }}
          >
            {r.rounds.map((item) => (
              <option key={item.revision} value={item.revision}>
                第 {item.revision} 轮 · main v{item.official}
              </option>
            ))}
          </select>
        </div>
        <p>
          {r.template}.lclcfg · {r.owner} / {r.branch} → main v{round.official} · {describeStatus(round.cause)}
        </p>
        <p>{r.reason}</p>
        {!current && <p className="reviewWarning">旧轮次只读。请切换到第 {r.revision} 轮重新核对。</p>}
        {open && (
          <>
            <PolicySummary rule={r.policy} />
            <p>
              有效批准 {r.approvals.length} / {r.policy.minimum}　{r.approvals.join('、')}　要求修改{' '}
              {r.requests.join('、') || '无'}
            </p>
            <strong className={r.blockers.length ? 'reviewWarning' : ''}>
              {r.blockers.map(describeStatus).join(' · ') || '可合并'} · {describeStatus(r.checks)}
            </strong>
            <div className="buttons">
              {mine && d.editor && (
                <>
                  <button onClick={() => selectTab('重新提交')}>更新提交</button>
                  <button onClick={() => confirm('关闭此 PR 并保留支线？') && act('close_review')}>关闭 PR</button>
                </>
              )}
              {participant && r.checks === 'failed' && !r.pending_update && (
                <button onClick={() => act('retry_checks')}>重试检查</button>
              )}
            </div>
          </>
        )}
      </section>
      <section className="card reviewSection">
        <div className="buttons">
          {['变更', '正式检查', '模拟', '讨论'].map((name) => (
            <button key={name} aria-pressed={tab === name} onClick={() => selectTab(name)}>
              {name}
            </button>
          ))}
        </div>
        <div hidden={tab !== '变更'}>
          <div className="buttons">
            {(['并排', '统一'] as const).map((name) => (
              <button key={name} aria-pressed={mode === name} onClick={() => changeMode(name)}>
                {name}
              </button>
            ))}
            {!!r.pending_update && current && (
              <button onClick={() => useLatest(!latest)}>
                {showLatest ? '恢复原比较' : '对比最新 main v' + r.latest.official}
              </button>
            )}
          </div>
          <SourceEditor
            original={showLatest ? r.latest.source : round.before}
            value={round.source}
            mode={mode}
            editable={false}
            update={ignoreEdit}
          />
        </div>
        <div hidden={tab !== '正式检查'}>
          {round.checks.map((c) => (
            <section key={c.attempt}>
              <h3>
                {describeStatus(c.status)} · 检查 #{c.attempt} · Seeder {c.checker} · {showTime(c.finished)}
              </h3>
              {c.results.map((report, i) => (
                <div key={i}>
                  <SampleResult report={report} />
                  <button onClick={() => copy(report)}>复制并修改</button>
                </div>
              ))}
            </section>
          ))}
        </div>
        <div hidden={tab !== '模拟'}>
          <h3>个人试跑</h3>
          <small>仅自己可见。分享只用于讨论，不会改变正式检查或批准。</small>
          <SampleFields rows={cases} change={changeCases} select />
          <button disabled={!open || !cases.some((c) => c.selected)} onClick={runSamples}>
            运行选中
          </button>
          {privateRuns.map((result) => (
            <article key={result.trial}>
              <p>第 {result.revision} 轮 · 个人结果</p>
              <SampleResult report={result} />
              {participant && (
                <button
                  disabled={
                    !open || result.revision !== selected || round.events.some((e) => e.data.trial === result.trial)
                  }
                  onClick={() => act('share_trial', { trial: result.trial })}
                >
                  分享到讨论
                </button>
              )}
            </article>
          ))}
        </div>
        <div hidden={tab !== '讨论'}>
          <ReviewTimeline round={round} copy={copy} />
          {open && participant && (
            <div className="decisionBar">
              <label>
                评论、评审意见或合并备注
                <textarea value={message} onChange={(e) => setMessage(e.target.value)} />
              </label>
              <div className="buttons">
                <select aria-label="评论位置" value={side} onChange={(e) => setSide(e.target.value)}>
                  <option value="">整单</option>
                  <option value="before">main</option>
                  <option value="after">支线</option>
                </select>
                {side && (
                  <label>
                    行号
                    <input type="number" min="1" value={line} onChange={(e) => setLine(e.target.value)} />
                  </label>
                )}
                <button
                  disabled={!message.trim()}
                  onClick={() => act('comment', { side, line: side ? Number(line) : 0, message })}
                >
                  发表评论
                </button>
              </div>
              {voter && !r.pending_update && (
                <div className="buttons">
                  <select aria-label="关联共享模拟" value={trial} onChange={(e) => linkTrial(e.target.value)}>
                    <option value="">不关联模拟</option>
                    {round.events
                      .filter((e) => e.data.result)
                      .map((e) => (
                        <option value={e.data.trial} key={e.id}>
                          {e.actor} · {e.data.result!.sample.day} · #{e.id}
                        </option>
                      ))}
                  </select>
                  <button
                    disabled={!['passed', 'partial'].includes(r.checks)}
                    onClick={() => act('approve', { message })}
                  >
                    批准
                  </button>
                  <button onClick={() => act('request_changes', { message, trial })}>要求修改</button>
                  <button onClick={() => act('withdraw', { message })}>撤回决定</button>
                </div>
              )}
              {merger && (
                <>
                  <p>合并将用整份支线替换当前 main，删除支线。新版本保持未激活。</p>
                  {r.checks === 'partial' && <p className="reviewWarning">请在备注中说明为何接受失败样例。</p>}
                  <button
                    className="primary"
                    disabled={!!r.blockers.length || (r.checks === 'partial' && !message.trim())}
                    onClick={() =>
                      confirm('确认将整份支线合并到 main v' + r.official + '？') && act('merge_review', { message })
                    }
                  >
                    合并 PR
                  </button>
                </>
              )}
            </div>
          )}
        </div>
        {tab === '重新提交' && open && mine && <ProposalForm desk={d} review={r} save={save} />}
      </section>
    </>
  )
}
