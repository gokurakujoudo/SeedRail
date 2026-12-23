import React from 'react'
import { GitBranch, History, GitCommitHorizontal } from 'lucide-react'
import { showTime } from '../desk_client'
import { splitVersions, showVersion, showAuthor, type VersionSummary } from './config_client'
import type { ConfigDesk } from './use_config_desk'
import { VersionTools } from './version_tools'

export function VersionShelf({ desk: d }: { desk: ConfigDesk }) {
  const { latest, branches, history, head } = splitVersions(d.catalog, d.file!)
  const active = d.file!.active
  function renderVersion(row: VersionSummary) {
    const selected = row.version === d.opened?.version
    const label = showVersion(row, head?.version)
    return (
      <button
        key={row.version}
        disabled={d.busy}
        className={row.branch ? 'branchRow' : 'officialRow'}
        aria-label={row.branch ? undefined : label}
        aria-pressed={selected}
        onClick={() => {
          if (selected && !d.stale) d.changePage('source')
          else if (d.leaveEditor()) void d.runAction(async () => d.openVersion(d.template, await d.readVersion(row)))
        }}
      >
        <strong>{label}</strong>
        <span>{row.note}</span>
        {selected && d.dirty && <small className="unsaved">本页有未保存修改</small>}
        <small>
          {showAuthor(row, head?.version)} · {showTime(row.updated)}
        </small>
      </button>
    )
  }
  return (
    <>
      {(d.comparison || d.opened) && <VersionTools desk={d} />}
      {!d.comparison && (
        <section className="versionGraph card" aria-label="版本历史图">
          <div className="graphTitle">
            <h3>
              <GitCommitHorizontal size={18} />
              最新主线版本
            </h3>
            <span className="badge" data-state={active ? 'Success' : ''}>
              {active ? '已激活' : '未激活'}
            </span>
            {!head && <small>当前 main 为空{latest && '，导入版本仅供参考'}</small>}
          </div>
          {latest && <div className={history.length ? 'mainTip linked' : 'mainTip'}>{renderVersion(latest)}</div>}
          <div className={history.length ? 'graphTitle linked' : 'graphTitle'}>
            <h3>
              <History size={17} />
              历史主线版本
            </h3>
            <small>{history.length} 份</small>
          </div>
          <div className="mainHistory">{history.map(renderVersion)}</div>
          <div className="graphTitle">
            <h3>
              <GitBranch size={17} />
              未合并支线
            </h3>
            {branches.length > 0 && <span className="branchOrigin">main</span>}
            <small>{branches.length} 条</small>
          </div>
          <div className="branchGraph">{branches.map(renderVersion)}</div>
          {d.dirty && (
            <button className="draftRow" onClick={() => d.changePage('source')}>
              <strong>编辑区 · {d.opened!.branch}</strong>
              <small className="unsaved">未保存 · 仅此标签页可见</small>
            </button>
          )}
          <p>虚线按版本号排列历史，支线均从 main 创建。只有创建者可以覆盖或删除自己的支线。</p>
        </section>
      )}
    </>
  )
}
