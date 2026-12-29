import React, { useState } from 'react'
import { notifyTabs } from '../desk_client'
import { LineComparison } from './line_comparison'
import { ImpactPanel } from './impact_panel'
import type { ConfigDesk } from './use_config_desk'

export function PublicationControl({ desk: d }: { desk: ConfigDesk }) {
  const file = d.file!,
    graph = d.graph!
  const active = graph.main.find((v) => v.version === file.published)
  const [pending, setPending] = useState<{
    target: string
    title: string
    source: string
    before: string
    head: string
    sequence?: number
    published?: string | null
    template: string
  }>()
  const changed =
    pending &&
    (pending.template !== file.template ||
      pending.head !== file.head ||
      pending.sequence !== file.sequence ||
      pending.published !== file.published)
  async function chooseVersion(target: string) {
    const next = graph.main.find((v) => v.version === target)
    const before = active ? (await d.readVersion(active)).source : ''
    const source = next ? (await d.readVersion(next)).source : ''
    const title = (active ? 'v' + active.official : '未激活') + ' → ' + (next ? 'v' + next.official : '停用')
    const { head, sequence, published, template } = file
    setPending({ target, title, source, before, head, sequence, published, template })
  }
  async function publishVersion() {
    if (!pending || changed) return
    const version = pending.target
    await d.callConfig('publish', {
      template: pending.template,
      head: pending.head,
      version,
      sequence: pending.sequence,
      active: !!version,
      request_id: crypto.randomUUID(),
    })
    setPending(undefined)
    await d.refreshList()
    notifyTabs('config')
  }
  return (
    <>
      <small>
        最新 v{graph.head?.official} {file.disabled ? ' · 模板已禁用' : ''}
      </small>
      {d.policy ? (
        <label>
          生效主线{' '}
          <select
            aria-label="生效主线"
            disabled={d.busy}
            value={file.published ?? ''}
            onChange={(e) => {
              const id = e.target.value
              void d.runAction(() => chooseVersion(id))
            }}
          >
            <option value="">未激活</option>
            {graph.main.map((v) => (
              <option key={v.version} value={v.version}>
                main v{v.official}
              </option>
            ))}
          </select>
        </label>
      ) : (
        <small>{active ? '生效 v' + active.official : '未激活'}</small>
      )}
      {pending && d.policy && (
        <div
          className="publicationShade"
          role="dialog"
          aria-modal="true"
          aria-label="确认主线版本"
          onKeyDown={(e) => {
            if (e.key === 'Escape') setPending(undefined)
          }}
        >
          <section className="card">
            <h3>
              {file.template} · {pending.title}
            </h3>
            <p>
              仅影响后续 Seed，已登记实例保持原样。
              {!pending.target
                ? '停用后自动接续将跳过。'
                : /^enabled\s*:\s*False\s*$/m.test(pending.source)
                  ? '目标模板已禁用。'
                  : ''}
            </p>
            <div style={{ overflow: 'auto', maxHeight: '58vh' }}>
              <LineComparison original={pending.before} source={pending.source} />
            </div>
            <div className="buttons">
              {changed ? (
                <p role="alert">主线或激活版本已变化，请取消后重新选择。</p>
              ) : (
                <ImpactPanel desk={d} template={pending.template} source={pending.source} auto />
              )}
              <button autoFocus disabled={d.busy} onClick={() => setPending(undefined)}>
                取消
              </button>
              <button className="primary" disabled={d.busy || changed} onClick={() => d.runAction(publishVersion)}>
                确认切换
              </button>
            </div>
          </section>
        </div>
      )}
    </>
  )
}
