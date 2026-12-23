import React, { useState } from 'react'
import type { FolderPolicy, SaveReview } from './review_models'

export function PolicySummary({ rule }: { rule: FolderPolicy }) {
  return (
    <div className="reviewPolicy">
      <span>
        至少 {rule.minimum} 名非作者批准 <small>来自 {rule.minimum_from}</small>
      </span>
      <span>
        要求修改{rule.blocking ? '阻止合并' : '仅供参考'} <small>来自 {rule.blocking_from}</small>
      </span>
    </div>
  )
}

export function PolicyPanel({ rule, canEdit, save }: { rule: FolderPolicy; canEdit: boolean; save: SaveReview }) {
  const [count, setCount] = useState(String(rule.local_minimum ?? ''))
  const [blocking, setBlocking] = useState(String(rule.local_blocking ?? ''))
  return (
    <section className="card reviewSection">
      <h2>审批策略 · {rule.path}</h2>
      <PolicySummary rule={rule} />
      <form
        onSubmit={(e) => {
          e.preventDefault()
          void save('set_policy', {
            folder_id: rule.folder_id,
            stamp: rule.stamp,
            minimum: count ? Number(count) : null,
            blocking: blocking === '' ? null : blocking === 'true',
          })
        }}
      >
        <label>
          本级批准人数
          <input
            disabled={!canEdit}
            type="number"
            min="1"
            required={!rule.folder_id}
            value={count}
            placeholder="继承上级"
            onChange={(e) => setCount(e.target.value)}
          />
        </label>
        <label>
          本级要求修改
          <select disabled={!canEdit} value={blocking} onChange={(e) => setBlocking(e.target.value)}>
            {rule.folder_id && <option value="">继承上级</option>}
            <option value="true">阻止合并</option>
            <option value="false">仅供参考</option>
          </select>
        </label>
        <h3>目录内的模板与开放 PR</h3>
        <small>子目录的显式设置优先。保存后按当前权限重新计票。</small>
        {rule.impact.map((file) => (
          <p key={file.template}>
            {file.template}.lclcfg · {file.reviews.map((n) => '#' + n).join('、') || '暂无开放 PR'}
          </p>
        ))}
        {canEdit && <button className="primary">保存审批策略</button>}
      </form>
    </section>
  )
}
