import React from 'react'
import { changeView, type RouteState, type TaskKey } from '../desk_client'
import type { buildAxes } from './grid_forecast'
import { getId, showStart } from './grid_order'

type Labels = Pick<ReturnType<typeof buildAxes>, 'days' | 'rows'> & {
  selected?: { key: TaskKey }
  reference: string
  back: RouteState
}

export function GridLabels({ days, rows, selected, reference, back }: Labels) {
  const dynamic = back.grid === 'anchor'
  return (
    <>
      <header>
        <strong>
          任务 <small>· 最早启动</small>
        </strong>
        {days.map((day) => (
          <button
            key={day}
            aria-label={day.slice(2) + ' (' + '日一二三四五六'[new Date(day).getUTCDay()] + ')'}
            title={'按 ' + day + ' 的依赖与最早启动时间排序'}
            aria-pressed={day === reference}
            data-selected={selected?.key.as_of_date === day}
            onClick={() => changeView({ ...back, sort: day })}
          >
            <span>{day.slice(2, 4)}</span>
            <b>{day.slice(5)}</b>
            <span>({'日一二三四五六'[new Date(day).getUTCDay()]})</span>
          </button>
        ))}
      </header>
      <div className="matrixAxis">
        {rows.map((t) => (
          <div
            key={getId(t.key)}
            data-anchor={dynamic && t.key.task_instance_id === back.target}
            data-selected={selected?.key.task_instance_id === t.key.task_instance_id}
            title={t.key.task_instance_id}
          >
            <b>
              {t.key.task_instance_id.startsWith(t.group + '.')
                ? t.key.task_instance_id.slice(t.group.length + 1)
                : t.key.task_instance_id}
            </b>
            {(!('masked' in t) || !t.masked) && (
              <small>
                {dynamic && t.group && t.group + ' · '}
                {'seeder' in t ? '未登记' : showStart(t)}
              </small>
            )}
          </div>
        ))}
      </div>
    </>
  )
}
