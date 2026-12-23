import React, { useState } from 'react'
import { ArrowLeftRight } from 'lucide-react'
import { showVersion } from './config_client'
import type { ConfigDesk } from './use_config_desk'

export function VersionTools({ desk: d }: { desk: ConfigDesk }) {
  const [left, setLeft] = useState(d.opened!.version)
  const [right, setRight] = useState('')
  const [load, setLoad] = useState('')
  const options = d.rows.map((r) => (
    <option key={r.version} value={r.version}>
      {showVersion(r)}
    </option>
  ))
  const known = (id: string) => !id || d.rows.some((r) => r.version === id)
  return (
    <>
      {d.mine && d.mode === '编辑' && (
        <div className="configLine">
          <select aria-label="载入版本" value={load} onChange={(e) => setLoad(e.target.value)}>
            <option value="">选择要载入的版本</option>
            {options}
          </select>
          <button
            disabled={d.busy || !load || !known(load)}
            onClick={() => d.leaveEditor() && d.runAction(() => d.loadVersion(load))}
          >
            载入编辑区
          </button>
        </div>
      )}
      <div className="configLine">
        <select aria-label="左侧版本" value={left} onChange={(e) => setLeft(e.target.value)}>
          <option value="">编辑区</option>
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
          <option value="">编辑区</option>
          {options}
        </select>
        <button
          disabled={d.busy || left === right || !known(left) || !known(right)}
          onClick={() => d.runAction(() => d.compareVersions(left, right))}
        >
          比较版本
        </button>
      </div>
    </>
  )
}
