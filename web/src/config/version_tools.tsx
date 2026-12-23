import React, { useState } from 'react'
import { ArrowLeftRight, Eye, X } from 'lucide-react'
import { showVersion } from './config_client'
import type { ConfigDesk } from './use_config_desk'
import { SourceEditor } from './source_editor'

export function VersionTools({ desk: d }: { desk: ConfigDesk }) {
  const local = d.dirty || d.stale
  const current = d.selected?.version
  const main = d.file!.head
  const firstBranch = d.graph!.branches[0]?.version
  const prior = d.graph!.main.at(-2)?.version
  const showPrior = current === main && !firstBranch
  const [left, setLeft] = useState(
    local ? (current ?? main) : d.selected?.branch ? main : (showPrior && prior) || current || main,
  )
  const [right, setRight] = useState(
    local ? '' : current === main ? (firstBranch ?? main) : d.selected?.branch ? current! : main,
  )
  const options = d.rows.map((r) => (
    <option key={r.version} value={r.version}>
      {showVersion(r)}
    </option>
  ))
  const known = (id: string) => (!id && local) || d.rows.some((r) => r.version === id)
  const diff = d.comparison
  return diff ? (
    <section className="card configCode">
      <div className="configLine">
        <b className="modeLabel">
          <Eye size={16} />
          只读模式
        </b>
        <strong>{diff.title}</strong>
        <button onClick={() => d.setMode('统一')} aria-pressed={d.mode === '统一'}>
          统一
        </button>
        <button onClick={() => d.setMode('并排')} aria-pressed={d.mode === '并排'}>
          并排
        </button>
        <button className="primary" onClick={() => d.changePage('history')}>
          <X size={15} />
          退出比较
        </button>
      </div>
      <SourceEditor value={diff.after} original={diff.before} mode={d.mode} editable={false} update={d.editText} />
    </section>
  ) : (
    <div className="configLine">
      <h3>版本与比较</h3>
      <select aria-label="左侧版本" value={left} onChange={(e) => setLeft(e.target.value)}>
        {local && <option value="">本页编辑区</option>}
        {options}
      </select>
      <button
        aria-label="交换比较方向"
        onClick={() => {
          setLeft(right)
          setRight(left)
        }}
      >
        <ArrowLeftRight size={15} />
      </button>
      <select aria-label="右侧版本" value={right} onChange={(e) => setRight(e.target.value)}>
        {local && <option value="">本页编辑区</option>}
        {options}
      </select>
      <button
        className="primary"
        disabled={d.busy || left === right || !known(left) || !known(right)}
        onClick={() => d.runAction(() => d.compareVersions(left, right))}
      >
        比较版本
      </button>
    </div>
  )
}
