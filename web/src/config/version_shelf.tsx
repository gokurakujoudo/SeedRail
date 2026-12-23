import React from 'react'
import { GitBranch, FileCode2, Archive } from 'lucide-react'
import { showVersion } from './config_client'
import type { ConfigDesk } from './use_config_desk'

export function VersionShelf({ desk: d }: { desk: ConfigDesk }) {
  return (
    <aside className="card">
      <h3>
        <GitBranch size={17} />
        main
      </h3>
      <small>当前主线为空</small>
      {d.rows
        .filter((r) => r.official)
        .map((r) => (
          <button
            key={r.version}
            disabled={d.busy}
            aria-pressed={d.opened?.version === r.version}
            onClick={() => d.leaveEditor() && d.runAction(async () => d.openVersion(d.template, await d.readVersion(r)))}
          >
            <Archive size={15} />
            {showVersion(r)}
          </button>
        ))}
      <h3>已保存支线</h3>
      {d.rows
        .filter((r) => r.branch)
        .map((r) => (
          <button
            className="branchRow"
            key={r.version}
            disabled={d.busy}
            aria-pressed={d.opened?.version === r.version}
            onClick={() => d.leaveEditor() && d.runAction(async () => d.openVersion(d.template, await d.readVersion(r)))}
          >
            <FileCode2 size={16} />
            <span>
              {r.branch}
              <small>
                {r.owner} · {new Date(r.updated).toLocaleDateString()}
              </small>
            </span>
          </button>
        ))}
      <p>支线保存后对有配置权限的用户可见。只有创建者可以覆盖或删除。</p>
      <p>请只填写非敏感连接名，业务程序在 Worker 本机取密。</p>
    </aside>
  )
}
