import React, { useState } from 'react'
import { GitCompare, ClipboardCheck, MessagesSquare } from 'lucide-react'

import type { ConfigDesk } from './use_config_desk'
import { PolicySummary } from './policy_panel'
import { ImpactPanel } from './impact_panel'
import { ProposalForm } from './proposal_form'
import { SourceEditor } from './source_editor'
import { ReviewChanges } from './review_changes'
import { ScenarioDesk } from './scenario_desk'
import { ReviewDecisions } from './review_decisions'
import {
  describeStatus,
  listScenarios,
  type ReviewAction,
  type ReviewDetail,
  type SaveReview,
  type ReviewRound,
} from './review_models'

const ignoreEdit = () => {}
type ReviewProps = { desk: ConfigDesk; review: ReviewDetail; save: SaveReview }
export function ReviewDetailPanel(props: ReviewProps) {
  const [selected, selectRound] = useState(props.review.revision)
  return <RoundPanel {...props} key={selected} round={props.review.rounds[selected - 1]} selectRound={selectRound} />
}
function RoundPanel({
  desk: d,
  review: r,
  round,
  save,
  selectRound,
}: ReviewProps & { round: ReviewRound; selectRound: (n: number) => void }) {
  const [tab, selectTab] = useState('变更')
  const [split, setSplit] = useState(true)
  const [latest, setLatest] = useState(false)
  const scenarios = listScenarios(round)
  const [scenario, select] = useState('')
  const [trial, setTrial] = useState('')
  const current = round.revision === r.revision
  const open = current && r.state === 'open'
  const mine = d.session.principal === r.owner
  const key = d.catalog.files.find((f) => f.template === r.template)?.folder_id
  const approve = key != null && d.permits(key, 'approval'),
    edit = key != null && d.permits(key, 'edit')
  const voter = open && !r.pending_update && approve && !mine
  const merger = open && (approve || (mine && edit))
  const participant = edit || approve
  const act: ReviewAction = (action, body = {}, done) =>
    d.runAction(async () => {
      await save(action, { template: r.template, pr: r.pr, revision: round.revision, ...body })
      done?.()
    })
  const showLatest = !!r.pending_update && latest && current
  const original = showLatest ? r.latest.source : round.before
  return (
    <div className="reviewFrame">
      <header className="reviewHeader">
        <div className="prBar">
          <span className="badge" data-state={open ? 'available' : undefined}>
            {describeStatus(r.state)}
          </span>
          <h2>
            #{r.pr} · {r.title}
          </h2>
          <select aria-label="评审轮次" value={round.revision} onChange={(e) => selectRound(Number(e.target.value))}>
            {r.rounds.map((item) => (
              <option key={item.revision} value={item.revision}>
                第 {item.revision} 轮 · main v{item.official}
              </option>
            ))}
          </select>
          {open && mine && edit && (
            <>
              <button onClick={() => selectTab('重新提交')}>更新提交</button>
              <button onClick={() => confirm('关闭此 PR 并保留支线？') && act('close_review')}>关闭 PR</button>
            </>
          )}
          {open && participant && r.checks === 'failed' && !r.pending_update && (
            <button onClick={() => act('retry_checks')}>重试检查</button>
          )}
        </div>
        <div className="prBar metaBar">
          <b>{r.template}.lclcfg</b> {r.owner} / {r.branch} → main v{round.official}
          <span>{r.reason}</span>
          {round.cause !== 'open' && <small>{describeStatus(round.cause)}</small>}
          <b>{round.activate ? '合并即激活' : '保留原激活版本'}</b>
          <ImpactPanel desk={d} template={r.template} source={round.source} />
          {!current && <b className="errorText">旧轮次只读 · 最新第 {r.revision} 轮</b>}
        </div>
        {open && (
          <details className="gateDetails">
            <summary>
              {describeStatus(r.checks)}　有效批准 {r.approvals.length} / {r.policy.minimum} ·{' '}
              {r.blockers.map(describeStatus).join(' · ') || '可合并'}
            </summary>
            <p>
              批准　{r.approvals.join('、') || '无'}　要求修改　{r.requests.join('、') || '无'}
            </p>
            <PolicySummary rule={r.policy} />
          </details>
        )}
      </header>
      <div className="prBar reviewTabs">
        {(
          [
            ['变更', GitCompare],
            ['正式检查', ClipboardCheck],
            ['讨论', MessagesSquare],
          ] as const
        ).map(([name, Icon]) => (
          <button key={name} aria-pressed={tab === name} onClick={() => selectTab(name)}>
            <Icon size={15} />
            {name}
          </button>
        ))}
        {tab === '变更' && (
          <>
            <div className="prBar splitModes">
              {!!r.pending_update && current && (
                <button onClick={() => setLatest(!latest)}>
                  {showLatest ? '恢复原比较' : '对比最新 main v' + r.latest.official}
                </button>
              )}
              <button aria-pressed={split} onClick={() => setSplit(true)}>
                并排
              </button>
              <button aria-pressed={!split} onClick={() => setSplit(false)}>
                统一
              </button>
            </div>
          </>
        )}
      </div>
      <div className="reviewContent" hidden={tab !== '变更'}>
        {split ? (
          <>
            <div className="diffTitle">
              <b>main v{showLatest ? r.latest.official : round.official}</b>
              <b>支线 · {r.branch}</b>
              {open && participant && !showLatest && <small>点击或拖动行号添加评论</small>}
            </div>
            <ReviewChanges
              key={original}
              round={round}
              original={original}
              principal={d.session.principal}
              canWrite={open && participant && !showLatest}
              act={act}
              latest={showLatest}
            />
          </>
        ) : (
          <SourceEditor original={original} value={round.source} editable={false} mode="统一" update={ignoreEdit} />
        )}
      </div>
      <div className="reviewContent" hidden={tab !== '正式检查'}>
        <ScenarioDesk
          active={tab === '正式检查'}
          desk={d}
          review={r}
          round={round}
          scenarios={scenarios}
          open={open}
          participant={participant}
          act={act}
          selected={scenario || scenarios[0]?.id || ''}
          select={select}
          link={
            voter
              ? (id) => {
                  setTrial(id)
                  selectTab('讨论')
                }
              : undefined
          }
        />
      </div>
      <div className="reviewContent" hidden={tab !== '讨论'}>
        <ReviewDecisions
          review={r}
          round={round}
          voter={voter}
          merger={merger}
          act={act}
          scenarios={scenarios}
          trial={trial}
          setTrial={setTrial}
          inspect={(id) => {
            select(id)
            selectTab('正式检查')
          }}
        />
      </div>
      {tab === '重新提交' && open && mine && (
        <ProposalForm
          desk={d}
          review={r}
          save={async (...args) => {
            await save(...args)
            selectTab('正式检查')
          }}
        />
      )}
    </div>
  )
}
