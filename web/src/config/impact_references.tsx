import React from 'react'
import { showVersion } from './config_client'
import type { SourceHit } from './impact_models'

type ReferenceProps = { hits: SourceHit[]; task: string; readFile: (item: SourceHit) => void }

export function ImpactReferences({ hits, task, readFile }: ReferenceProps) {
  return (
    <>
      <h3>引用位置 · 激活版、最新主线、支线及开放 PR</h3>
      <table>
        <thead>
          <tr>
            <th>模板</th>
            <th>来源</th>
            <th>行</th>
            <th>引用任务</th>
          </tr>
        </thead>
        <tbody>
          {hits
            .filter((r) => !task || !r.task || r.task === task)
            .map((r, i) => (
              <tr key={i}>
                <td>
                  {!r.pr ? (
                    <button type="button" title="在新标签页查看引用" onClick={() => readFile(r)}>
                      {r.template}
                    </button>
                  ) : (
                    r.template
                  )}
                </td>
                <td>
                  {r.pr ? 'PR #' + r.pr : showVersion(r)} {r.active ? '· 激活' : ''}
                </td>
                <td>{r.line || '—'}</td>
                <td>{r.task || '动态或间接引用 · 待核实'}</td>
              </tr>
            ))}
        </tbody>
      </table>
    </>
  )
}
