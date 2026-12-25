import React from 'react'
import { showTime } from '../desk_client'
import { showVersion, showAuthor, type VersionSummary } from './config_client'
import type { ConfigDesk } from './use_config_desk'
import { VersionTools } from './version_tools'

export function VersionShelf({ desk: d }: { desk: ConfigDesk }) {
  const { head } = d.graph!

  function renderVersion(row: VersionSummary) {
    const selected = row.version === d.opened?.version
    const active = d.file!.published === row.version
    const label = showVersion(row)
    const review = d.catalog.reviews?.find(
      (r) => r.merged === row.version || (r.version === row.version && r.state === 'open'),
    )
    return (
      <div key={row.version} className={row.branch ? 'branchRow' : 'mainRow'}>
        <button
          disabled={d.busy}
          className="versionOpen"
          aria-label={row.branch ? undefined : label}
          aria-pressed={selected}
          onClick={() => {
            if (selected && !d.stale) d.changePage('source')
            else if (d.leaveEditor()) void d.runAction(async () => d.openVersion(d.template, await d.readVersion(row)))
          }}
        >
          <div className="versionSummary">
            <div className="versionName">
              <strong>{label}</strong>
              {(row === head || active) && (
                <span className="badge" data-state={active ? 'Success' : ''}>
                  {row === head ? '最新主线' : '历史主线'} · {active ? '已激活' : '未激活'}
                </span>
              )}
              {selected && <small className="currentVersion">当前打开</small>}
              {selected && d.dirty && <small className="unsaved">本页有未保存修改</small>}
            </div>
            {row.note && <span className="versionNote">{row.note}</span>}
          </div>
          <small>
            {showAuthor(row)} · {showTime(row.updated)}
          </small>
        </button>
        {review && (
          <button
            className="versionReview"
            aria-label={label + ' · PR #' + review.pr}
            disabled={d.busy}
            onClick={() => d.openReview(review.pr)}
          >
            PR #{review.pr}
          </button>
        )}
      </div>
    )
  }

  return (
    <>
      {(d.comparison || d.opened) && <VersionTools desk={d} />}
      {!d.comparison && (
        <section className="versionGraph card" aria-label="版本历史图">
          {d.rows.map(renderVersion)}
        </section>
      )}
    </>
  )
}
