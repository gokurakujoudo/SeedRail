import { definitionJSON } from './exit_code_json'
import React, { useRef, useState } from 'react'
import { ArrowLeftRight, GitCompare, X } from 'lucide-react'
import { ExecutionFact, TaskKey, showTime } from './desk_client'
import './version_comparison.css'

type Definition = Record<string, unknown>
type DiffProps = {
  before: Definition
  after: Definition
  leftLabel: string
  rightLabel: string
  added?: boolean
  registered?: boolean
}
type Field = [string, string]
const fields: [string, Field[]][] = [
  [
    '派发',
    [
      ['priority', '生效优先级'],
      ['registered_priority', '登记优先级'],
      ['tags', 'Worker 标签'],
    ],
  ],
  [
    '命令',
    [
      ['argv', '命令与参数'],
      ['expected_exit_codes', '期待退出码'],
    ],
  ],
  [
    '时间和重试',
    [
      ['not_before', '最早启动'],
      ['deadline', '启动截止'],
      ['timeout', '运行时限'],
      ['retries', '自动重试次数'],
      ['retry_delay', '重试间隔'],
    ],
  ],
  [
    '启动条件',
    [
      ['initial_state', '初始状态'],
      ['skip_when', '直接跳过'],
      ['depends', '依赖条件'],
    ],
  ],
  [
    '来源',
    [
      ['task_id', '任务名'],
      ['template', '组模板'],
      ['version', '模板版本'],
      ['group', '任务组'],
      ['scope', '目录标识'],
      ['submission', '登记请求'],
    ],
  ],
]

function showValue(key: string, value: unknown) {
  if (value == null) return '—'
  if (key === 'not_before' || key === 'deadline') return showTime(String(value))
  return typeof value === 'object' ? definitionJSON(value, 2) : String(value)
}

export function DefinitionDiff({ before, after, leftLabel, rightLabel, added, registered }: DiffProps) {
  const [onlyChanged, setOnlyChanged] = useState(!added)
  const restricted = !!(before.restricted || after.restricted)
  const [leftParams, rightParams] = [before, after].map((item) => (item.parameters ?? {}) as Definition)
  const names = [...new Set([...Object.keys(leftParams), ...Object.keys(rightParams)])].sort()
  const groups: [string, Field[], Definition, Definition][] = [
    ['运行参数', names.map((name) => [name, name]), leftParams, rightParams],
    ...fields.map(([title, entries]): [string, Field[], Definition, Definition] => [title, entries, before, after]),
  ]
  const rows = groups.map(([title, entries, left, right]) => {
    const values = entries.flatMap(([key, label]) => {
      if (title !== '运行参数' && key === 'depends' && restricted) return []
      if (registered && title === '来源' && (key === 'version' || key === 'submission')) return []
      if (!Object.hasOwn(left, key) && !Object.hasOwn(right, key)) return []
      const a = Object.hasOwn(left, key) ? left[key] : undefined
      const b = Object.hasOwn(right, key) ? right[key] : undefined
      const changed = !added && definitionJSON(a) !== definitionJSON(b)
      if (!changed && onlyChanged) return []
      const name = title === '运行参数' ? '' : key
      return [{ label, changed, a: showValue(name, a), b: showValue(name, b) }]
    })
    return { title, values }
  })
  return (
    <section className="definitionDiff">
      <div className="diffOptions">
        {!added && (
          <label>
            <input type="checkbox" checked={onlyChanged} onChange={(e) => setOnlyChanged(e.target.checked)} />
            仅看差异
          </label>
        )}
        {restricted && <small>{added ? '依赖受限' : '依赖受限，双方均不比较该项'}</small>}
      </div>
      <div className="diffScroll">
        <table>
          <thead>
            <tr>
              <th>字段</th>
              {!added && <th>{leftLabel}</th>}
              <th>{rightLabel}</th>
            </tr>
          </thead>
          {rows.map(
            ({ title, values }) =>
              values.length > 0 && (
                <tbody key={title}>
                  <tr>
                    <th colSpan={added ? 2 : 3} scope="rowgroup">
                      {title}
                    </th>
                  </tr>
                  {values.map(({ label, changed, a, b }) => (
                    <tr key={label} className={changed ? 'diffChanged' : ''}>
                      <th scope="row">{label}</th>
                      {!added && <td>{a}</td>}
                      <td>{b}</td>
                    </tr>
                  ))}
                </tbody>
              ),
          )}
        </table>
        {!rows.some((row) => row.values.length) && (
          <p>{registered && !restricted ? '版本已更新，登记定义相同' : '无可见差异'}</p>
        )}
      </div>
    </section>
  )
}

const origins: Record<string, string> = {
  priority: '人工调整优先级',
  seed: 'Seed 登记',
  temporary: '临时命令',
  history: '历史补跑',
}
function showVersion(run: ExecutionFact) {
  return [
    'v' + run.version,
    run.definition?.version,
    origins[run.version_origin ?? ''],
    run.version_created_at && showTime(run.version_created_at),
  ]
    .filter(Boolean)
    .join(' · ')
}

export function VersionComparison({ runs, task }: { runs: ExecutionFact[]; task: TaskKey }) {
  const available = new Map<number, ExecutionFact>()
  for (const run of runs) {
    if ((run.definition || run.priority_summary) && !available.has(run.version)) available.set(run.version, run)
  }
  if (available.size < 2) return null
  return <VersionDialog key={[...available.keys()].join(':')} versions={available} task={task} />
}

function VersionDialog({ versions, task }: { versions: Map<number, ExecutionFact>; task: TaskKey }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const keys = [...versions.keys()]
  const [pair, setPair] = useState(keys.slice(-2))
  const [a, b] = pair.map((key) => versions.get(key)!)
  const [before, after] = [a, b].map((run) => ({
    ...(run.definition ?? run.priority_summary),
    restricted: run.restricted,
  }))
  return (
    <>
      <button onClick={() => dialog.current?.showModal()}>
        <GitCompare size={14} />
        比较版本
      </button>
      <dialog ref={dialog} className="versionDialog" aria-label="任务版本比较">
        <header>
          <strong>
            {task.task_instance_id} · {task.as_of_date}
          </strong>
          <button aria-label="关闭比较" onClick={() => dialog.current?.close()}>
            <X size={16} />
          </button>
        </header>
        <div className="diffOptions">
          {pair.map((key, side) => (
            <React.Fragment key={side}>
              {side === 1 && (
                <button aria-label="交换版本" onClick={() => setPair([pair[1], pair[0]])}>
                  <ArrowLeftRight size={16} />
                </button>
              )}
              <select
                aria-label={side === 0 ? '左侧版本' : '右侧版本'}
                value={key}
                onChange={(event) => setPair(pair.map((v, i) => (i === side ? +event.target.value : v)))}
              >
                {keys.map((version) => (
                  <option key={version} value={version} disabled={version === pair[1 - side]}>
                    v{version}
                  </option>
                ))}
              </select>
            </React.Fragment>
          ))}
          {a.priority_summary && <small>仅比较优先级，不展示命令</small>}
        </div>
        <DefinitionDiff before={before} after={after} leftLabel={showVersion(a)} rightLabel={showVersion(b)} />
      </dialog>
    </>
  )
}
