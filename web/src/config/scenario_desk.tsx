import React, { useState } from 'react'
import { FlaskConical, Play, Save, ClipboardCheck, Users } from 'lucide-react'
import type { ConfigDesk } from './use_config_desk'
import {
  copySample,
  parseSamples,
  type ReviewScenario,
  type ReviewAction,
  type PairedReport,
  type ReviewDetail,
  type ReviewRound,
} from './review_models'
import { SampleResult, ScenarioFields, showOutcome } from './review_samples'
import { showTime } from '../desk_client'

export function ScenarioDesk({
  active,
  desk: d,
  review,
  round,
  scenarios,
  open,
  participant,
  act,
  selected,
  select,
  link,
}: {
  active?: boolean
  desk: ConfigDesk
  review: ReviewDetail
  round: ReviewRound
  scenarios: ReviewScenario[]
  open: boolean
  participant: boolean
  act: ReviewAction
  selected: string
  select: (id: string) => void
  link?: (id: string) => void
}) {
  const current = scenarios.find((s) => s.id === selected) ?? (!open ? scenarios[0] : undefined)
  const [draft, setDraft] = useState(() => copySample(round.samples[0]))
  const [result, setResult] = useState<PairedReport>()
  const scratch = selected === 'private' && open
  const report = scratch ? result : current?.report
  const fields = report ?? scenarios[0]?.report
  const names = [
    ...new Set([...Object.keys(fields?.before.parameters ?? {}), ...Object.keys(fields?.after.parameters ?? {})]),
  ]
  const serial = React.useRef(0)
  React.useEffect(
    () => () => {
      serial.current++
    },
    [selected, round.revision, active],
  )
  function editScenario() {
    setDraft(copySample(current!.report.sample))
    setResult(undefined)
    select('private')
  }
  function runTrial() {
    const id = ++serial.current
    setResult(undefined)
    return d.runAction(async () => {
      const { results } = await d.callConfig<{ results: PairedReport[] }>('simulate_review', {
        template: review.template,
        pr: review.pr,
        revision: round.revision,
        samples: parseSamples([{ ...draft, skip_reason: undefined }]),
      })
      if (id === serial.current) setResult(results[0])
    })
  }
  const scenario_id = scratch ? report?.trial : current?.id
  const saved = result && scenarios.some((c) => c.id === result.trial)
  const latest = round.checks.at(-1)?.results ?? []
  const check = round.checks.find((c) => current?.id.startsWith('formal:' + c.attempt + ':'))
  return (
    <div className="scenarioDesk">
      <aside className="scenarioList">
        {(['正式情景', '本轮共享'] as const).map((label, i) => {
          const items = scenarios.filter((s) => s.id.startsWith('formal:') === (i === 0))
          return (
            items.length > 0 && (
              <section key={label}>
                <h3>
                  {i ? <Users size={14} /> : <ClipboardCheck size={14} />}
                  {label} · {items.length}
                  {i === 0 && latest.some((item) => item.after.skipped) && (
                    <small>
                      本轮通过 {latest.filter((item) => !item.after.error).length} · 跳过{' '}
                      {latest.filter((item) => item.after.skipped).length}
                    </small>
                  )}
                </h3>
                {items.map((item) => (
                  <div key={item.id} className="scenarioEntry">
                    <button aria-pressed={item.id === selected} onClick={() => select(item.id)}>
                      <strong>{item.title}</strong>
                      <small>
                        {item.report.sample.day ?? '仅检查标识'} · {item.origin}
                      </small>
                      <small
                        className={item.report.after.skipped ? '' : item.report.after.error ? 'errorText' : 'passText'}
                      >
                        {showOutcome(item.report.after)}
                      </small>
                    </button>
                    {open && item.id === selected && (
                      <div className="prBar entryTools">
                        <button onClick={editScenario}>编辑情景</button>
                        {link && <button onClick={() => link(item.id)}>关联评审</button>}
                      </div>
                    )}
                  </div>
                ))}
              </section>
            )
          )
        })}
        {open && (
          <button className="privateTrial" aria-pressed={scratch} onClick={() => select('private')}>
            <FlaskConical size={15} />
            个人试跑
          </button>
        )}
      </aside>
      <div className="scenarioBody">
        <div className="prBar scenarioHeading">
          {scratch ? (
            <>
              <b>个人试跑</b>
              <span className="modeTag">{saved ? '编辑 · 已共享' : '编辑 · 未保存'}</span>
              <button className="primary" onClick={runTrial}>
                <Play size={13} />
                运行试跑
              </button>
              {result && participant && (
                <button
                  disabled={!!saved}
                  onClick={() => act('share_trial', { trial: result.trial }, () => select(result.trial!))}
                >
                  <Save size={13} />
                  {saved ? '已共享' : '保存为共享情景'}
                </button>
              )}
            </>
          ) : current ? (
            <>
              <b>{current.title}</b>
              <span className="badge">只读</span>
              <span>运行日期 {report?.sample.day ?? '—'}</span>
            </>
          ) : (
            <span>等待检查结果</span>
          )}
        </div>
        <div className="scenarioContent" key={selected}>
          {scratch && (
            <ScenarioFields
              names={names}
              row={draft}
              change={(next) => {
                serial.current++
                setDraft(next)
                setResult(undefined)
              }}
            />
          )}
          {check && (
            <small className="checkStamp">
              检查 #{check.attempt} · Seeder {check.checker} · {showTime(check.finished)}
            </small>
          )}
          {report && (
            <SampleResult
              key={scenario_id}
              report={report}
              location={active && scenario_id ? { pr: review.pr, revision: round.revision, scenario_id } : undefined}
            />
          )}
        </div>
      </div>
    </div>
  )
}
