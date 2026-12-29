import React from 'react'
import { LockKeyhole, Plus } from 'lucide-react'
import type { CaseInput } from '../config/review_models'
import { ScenarioFields } from '../config/review_samples'
import type { LockedOrigin, SeedSchema } from './seed_models'

type Props = {
  data: SeedSchema
  locked?: LockedOrigin
  row: CaseInput
  change: (input: CaseInput) => void
}

export function SeedInputs({ data, locked, row, change }: Props) {
  if (locked)
    return (
      <div className="seedLocked">
        <small>
          <LockKeyhole size={13} />
          沿用 {locked.day} 的登记参数
        </small>
        {Object.entries(locked.parameters).map(([key, value]) => (
          <span key={key}>
            {key} <b>{String(value)}</b>
          </span>
        ))}
      </div>
    )
  const fields = Object.entries(data.parameters)
  if (!fields.length && !row.values.length) return null
  function addInput(key: string) {
    const field = data.parameters[key]
    const mode = field.type === 'str' ? '文本' : '数值或布尔'
    const value = field.default_literal ?? String(field.default ?? '')
    change({ ...row, values: [...row.values, { key, mode, value }] })
  }
  return (
    <div className="seedInputs">
      <div className="seedParameters">
        {fields.map(([key, field]) => {
          const source = field.default_literal ?? String(field.default)
          const assigned = row.values.some((entry) => entry.key.trim() === key)
          const required = field.default == null
          return (
            <button
              key={key}
              type="button"
              disabled={assigned}
              onClick={() => addInput(key)}
              aria-label={'填写参数 ' + key}
              title={(data.identity_parameters.includes(key) ? '身份参数' : '运行参数') + ' · ' + field.type}
            >
              <b>{key}</b>
              <span data-required={required && !assigned}>
                {field.display_title} · {data.identity_parameters.includes(key) ? '身份' : '运行'} · {field.type}
                {' · '}
                {required ? '必填' : '默认 ' + source}
              </span>
              {!assigned && <Plus size={14} />}
            </button>
          )
        })}
      </div>
      <ScenarioFields seed row={row} change={change} names={Object.keys(data.parameters)} />
    </div>
  )
}
