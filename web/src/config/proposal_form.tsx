import React, { useState } from 'react'
import type { ConfigDesk } from './use_config_desk'
import { SampleFields } from './review_samples'
import { copySample, parseSamples, listScenarios, type ReviewDetail, type SaveReview } from './review_models'

export function ProposalForm({ desk: d, review, save }: { desk: ConfigDesk; review?: ReviewDetail; save: SaveReview }) {
  const [activate, setActivate] = useState(Boolean(review?.rounds.at(-1)?.activate ?? true))
  const [title, setTitle] = useState('')
  const [reason, setReason] = useState('')
  const [rows, change] = useState(() =>
    review
      ? review.rounds.at(-1)!.samples.map((sample) => copySample({ ...sample, skip_reason: undefined }))
      : [copySample()],
  )
  const [selection] = useState(() => ({
    template: review?.template ?? d.template,
    version: review?.version ?? d.opened!.version,
    stamp: review?.draft_stamp ?? d.opened!.stamp,
    base: review?.head ?? d.file!.head,
    pr: review?.pr,
    revision: review?.revision,
  }))
  const file = d.catalog.files.find((f) => f.template === selection.template)
  const draft = d.catalog.versions.find((v) => v.version === selection.version)
  const stale =
    draft?.stamp !== selection.stamp || file?.head !== selection.base || review?.revision !== selection.revision
  return (
    <section className="card reviewSection">
      <h2>
        {review ? '重新提交' : '发起 PR'} · {selection.template} / {draft?.branch} → main
      </h2>
      {!review && (
        <>
          <label>
            标题
            <input maxLength={160} value={title} onChange={(e) => setTitle(e.target.value)} />
          </label>
          <label>
            变更原因
            <textarea value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
        </>
      )}
      <label>
        <input type="checkbox" checked={activate} onChange={(e) => setActivate(e.target.checked)} />
        合并后立即激活新版
      </label>
      <h3>正式模拟</h3>
      <p>上游未激活时可逐项说明跳过原因，审批人须确认。停用组可移除全部情景，只检查标识和停用标记。</p>
      {review &&
        listScenarios(review.rounds.at(-1)!)
          .filter((s) => !s.id.startsWith('formal:'))
          .map((item) => (
            <button key={item.id} onClick={() => change([...rows, copySample(item.report.sample)])}>
              加入正式检查 · {item.title}
            </button>
          ))}
      <SampleFields rows={rows} change={change} />
      {stale && <p role="alert">提交对象已变化，请重新打开并核对。</p>}
      <button
        className="primary"
        disabled={stale || (!review && (!title.trim() || !reason.trim()))}
        onClick={() =>
          d.runAction(() =>
            save('submit_review', { ...selection, activate, title, reason, samples: parseSamples(rows) }),
          )
        }
      >
        提交评审
      </button>
    </section>
  )
}
