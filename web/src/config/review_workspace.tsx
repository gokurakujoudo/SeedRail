import React, { useState, useEffect } from 'react'
import { ArrowLeft, GitPullRequest } from 'lucide-react'
import { notifyTabs } from '../desk_client'
import type { ConfigDesk } from './use_config_desk'
import { PolicyPanel } from './policy_panel'
import { ReviewDetailPanel } from './review_detail'
import { ProposalForm } from './proposal_form'
import { describeStatus, type FolderPolicy, type ReviewDetail, type SaveReview } from './review_models'

export function ReviewWorkspace({ desk: d }: { desk: ConfigDesk }) {
  const page = d.reviewPage
  const [rule, setRule] = useState<FolderPolicy>()
  const [review, setReview] = useState<ReviewDetail>()
  const [error, setError] = useState('')
  const [pending, setPending] = useState('')
  const folder_id = d.folder?.folder_id ?? ''
  useEffect(() => {
    let active = true
    setError('')
    async function loadPage() {
      if (typeof page === 'number') {
        const result = await d.callConfig<ReviewDetail>('review', { pr: page })
        if (active) setReview(result)
      } else if (page === 'policy') {
        const result = await d.callConfig<FolderPolicy>('folder_policy', { folder_id })
        if (active) setRule(result)
      }
    }
    void loadPage().catch((e) => {
      if (active) setError(e.message)
    })
    return () => {
      active = false
    }
  }, [page, d.reviewRevision, folder_id])
  async function acceptResult(result: { pr?: number }, action: string) {
    setPending('')
    notifyTabs('config')
    await d.refreshList()
    if (action === 'submit_review') d.openReview(result.pr)
    if (action === 'set_policy') d.openReview(undefined)
  }
  const save: SaveReview = async (action, body = {}) => {
    const request_id = crypto.randomUUID()
    let result
    try {
      result = await d.callConfig<{ pr?: number }>(action, { ...body, request_id })
    } catch (e) {
      if ((e as Error).message !== '连接中断，请核对请求记录') throw e
      setPending(request_id)
      result = await d.callConfig<{ pr?: number }>('receipt', { request_id })
    }
    await acceptResult(result, action)
  }
  return (
    <div className="reviewDesk">
      <div className="configLine">
        <button className="quiet" disabled={d.busy} onClick={() => d.openReview(undefined)}>
          <ArrowLeft size={16} />
          返回模板
        </button>
        <h2>配置 PR</h2>
        {page !== 'list' && <button onClick={() => d.openReview('list')}>全部 PR</button>}
        <button onClick={() => d.runAction(d.refreshList)}>刷新评审</button>
        {d.busy && <span role="status">正在核对评审…</span>}
      </div>
      {error && <p role="alert">{error}</p>}
      {pending && (
        <p role="alert">
          结果待核对 · {pending}{' '}
          <button
            onClick={() =>
              d.runAction(async () => acceptResult(await d.callConfig('receipt', { request_id: pending }), 'lookup'))
            }
          >
            查询回执
          </button>
        </p>
      )}
      <fieldset disabled={d.busy || !!pending}>
        {page === 'list' && (
          <section className="card reviewSection">
            <h3>全部评审 · {d.catalog.reviews?.length ?? 0}</h3>
            {d.catalog.reviews?.map((r) => (
              <button key={r.pr} className="proposalRow" onClick={() => d.openReview(r.pr)}>
                <GitPullRequest size={18} />
                <span>
                  <b>
                    #{r.pr}　{r.title}
                  </b>
                  <small>
                    {r.template} / {r.branch} → main v{r.official} · {r.owner} · 第 {r.revision} 轮
                  </small>
                </span>
                <span className="badge">
                  {describeStatus(r.pending_update ? 'pending_update' : r.state === 'open' ? r.checks : r.state)}
                </span>
              </button>
            ))}
          </section>
        )}
        {page === 'policy' && rule && (
          <PolicyPanel
            key={rule.folder_id}
            rule={rule}
            canEdit={d.policy}
            save={(action, body) => d.runAction(() => save(action, body))}
          />
        )}
        {page === 'new' && <ProposalForm desk={d} save={save} />}
        {review && page === review.pr && <ReviewDetailPanel key={review.pr} desk={d} review={review} save={save} />}
      </fieldset>
    </div>
  )
}
