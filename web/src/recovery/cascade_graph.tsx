import React from 'react'
import { Plus } from 'lucide-react'
import { layoutTasks, nodeHeight, nodeWidth } from '../grid/dag_layout'
import { getId } from '../grid/grid_order'
import { asGridCells, calculateScope, canSelect, labels, type CascadePlan } from './cascade_paths'

type GraphOptions = {
  plan: CascadePlan
  selected: Set<number>
  expanded: Set<number>
  toggle: (id: number) => void
  expand: (id: number) => void
}

export function CascadeGraph({ plan, selected, expanded, toggle, expand }: GraphOptions) {
  const { shown, eligible, expandable } = calculateScope(plan, selected, expanded)
  const { edges, nodes, width, height } = layoutTasks(asGridCells(shown))
  const byKey = new Map(shown.map((row) => [getId(row.key), row]))
  return (
    <div className="cascadeGraph" aria-label="选择重跑路径">
      <div className="dagStage" style={{ width, height }}>
        <svg width={width} height={height} aria-hidden="true">
          <defs>
            <marker
              id="cascadeArrow"
              orient="auto"
              refX="7"
              refY="3.5"
              markerWidth="7"
              markerHeight="7"
              markerUnits="userSpaceOnUse"
            >
              <path d="M0 0L7 3.5L0 7Z" fill="#517c94" />
            </marker>
          </defs>
          {edges.map(({ from, to, used, path }) => (
            <g key={from.id + '/' + to.id} fill="none">
              <path d={path} stroke="#f8fbfa" strokeWidth="5" />
              <path
                d={path}
                stroke={
                  !used
                    ? '#7894a4'
                    : byKey.get(to.id)?.current_actual?.includes(byKey.get(from.id)!.id)
                      ? '#1d63c8'
                      : '#6fa4ce'
                }
                strokeWidth="2"
                strokeDasharray={used ? undefined : '5 4'}
                markerEnd="url(#cascadeArrow)"
              />
            </g>
          ))}
        </svg>
        {nodes.map(({ x, y, id }, i) => {
          const row = shown[i]
          const title = row.key.task_instance_id + ' · ' + row.key.as_of_date
          const editable = eligible.has(row.id) && canSelect(row)
          const role = eligible.has(row.id) ? labels[row.action] : labels.context
          return (
            <React.Fragment key={id}>
              <button
                className="dagNode"
                aria-label={title}
                title={title + ' · ' + role + ' ' + row.reason}
                aria-pressed={selected.has(row.id)}
                disabled={!editable}
                onClick={() => toggle(row.id)}
                style={{ left: x, top: y, width: nodeWidth, height: nodeHeight }}
              >
                <b>{row.key.task_instance_id}</b>
                <small>
                  {row.key.as_of_date} · v{row.version} #{row.execution_number}
                </small>
                <span>
                  <i className="stateSwatch" data-state={row.state} />
                  {row.state}
                  <small>{role}</small>
                </span>
              </button>
              {expandable.has(row.id) && (
                <button
                  className="cascadeExpand"
                  aria-label={'展开 ' + title}
                  onClick={() => expand(row.id)}
                  style={{ left: x + nodeWidth - 4, top: y + nodeHeight / 2 - 10 }}
                >
                  <Plus size={15} />
                </button>
              )}
            </React.Fragment>
          )
        })}
      </div>
    </div>
  )
}
