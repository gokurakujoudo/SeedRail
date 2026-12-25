import React, { useState } from 'react'
import {
  ChevronDown,
  ChevronRight,
  ChevronsDownUp,
  ChevronsUpDown,
  FileCode2,
  FileSearch,
  Grid2X2,
  Network,
  Sprout,
} from 'lucide-react'
import { changeView, openTask, RouteState, showTime, TaskKey } from './desk_client'
import { StatusBadge } from './desk_labels'
import { InstanceDag } from './grid/grid_inspector'
import './task_tree.css'

export type InstanceRow = {
  key: TaskKey
  group: string | null
  template: string | null
  latest_id: number | null
  configurable: boolean
  temporary: boolean
  limited: boolean
  version: number
  state: string
  total_attempts: number | null
  state_changed_at: string | null
}

type TaskBranch = { row: InstanceRow; tasks: Map<string, InstanceRow[]> }
type TaskTreeProps = {
  items: InstanceRow[]
  source: string
  selected?: TaskKey
  back: RouteState
}

function groupRows(rows: InstanceRow[], selected?: TaskKey) {
  const groups = new Map<string, TaskBranch>()
  for (const row of rows) {
    const key = JSON.stringify([row.temporary, row.group])
    if (!groups.has(key)) groups.set(key, { row, tasks: new Map() })
    const group = groups.get(key)!
    const id = row.key.task_instance_id
    if (!group.tasks.has(id)) group.tasks.set(id, [])
    group.tasks.get(id)!.push(row)
    if (row.key.as_of_date > group.row.key.as_of_date) group.row = row
  }
  if (selected) {
    const focus = rows.find((r) => isSelected(r, selected))
    if (focus) groups.get(JSON.stringify([focus.temporary, focus.group]))!.row = focus
  }
  return groups
}

function isSelected(row: InstanceRow, selected?: TaskKey) {
  return row.key.task_instance_id === selected?.task_instance_id && row.key.as_of_date === selected.as_of_date
}

function InstanceLine({
  row,
  selected,
  inspect,
  openDag,
  openGrid,
}: {
  row: InstanceRow
  selected: boolean
  inspect: () => void
  openDag: () => void
  openGrid: () => void
}) {
  const { task_instance_id: id, as_of_date: day } = row.key
  const label = id + ' ' + day
  return (
    <div className="taskRow taskColumns" data-selected={selected} onClick={inspect}>
      <time dateTime={day}>{day}</time>
      <StatusBadge state={row.state} />
      <time dateTime={row.state_changed_at ?? undefined}>{showTime(row.state_changed_at ?? '')}</time>
      <span title={row.total_attempts == null ? '无权查看完整执行历史' : '各版本执行次数合计'}>
        {row.total_attempts ?? '—'}
      </span>
      <span>v{row.version}</span>
      <div className="treeActions" onClick={(e) => e.stopPropagation()}>
        <button title="任务详情" aria-label={'任务详情 ' + label} aria-pressed={selected} onClick={inspect}>
          <FileSearch size={15} />
        </button>
        <button title="DAG" aria-label={'DAG ' + label} onClick={openDag}>
          <Network size={15} />
        </button>
        <button title="依赖 Grid" aria-label={'依赖 Grid ' + label} onClick={openGrid}>
          <Grid2X2 size={15} />
        </button>
      </div>
    </div>
  )
}

function GroupLinks({ row, source, openGrid }: { row: InstanceRow; source: string; openGrid: () => void }) {
  if (!row.group || row.temporary) return null
  const { template, group } = row
  return (
    <div className="treeActions">
      {template && row.configurable && (
        <button
          title="模板配置"
          aria-label={'模板配置 ' + group}
          onClick={() => changeView({ page: 'config', template })}
        >
          <FileCode2 size={16} />
        </button>
      )}
      {template && !row.limited && row.latest_id && (
        <button
          title="Seeder 配置"
          aria-label={'Seeder 配置 ' + group}
          onClick={() => changeView({ page: 'seeders', group, template, source, execution: String(row.latest_id) })}
        >
          <Sprout size={16} />
        </button>
      )}
      <button title="任务组 Grid" aria-label={'任务组 Grid ' + group} onClick={openGrid}>
        <Grid2X2 size={15} />
      </button>
    </div>
  )
}

export function TaskTree({ items, selected, source, back }: TaskTreeProps) {
  const [mode, setMode] = useState<'auto' | 'open' | 'closed'>('auto')
  const [overrides, setOverrides] = useState<Record<string, boolean>>({})
  const [dag, setDag] = useState<TaskKey>()
  const groups = groupRows(items, selected)
  function changeAll(next: typeof mode) {
    setMode(next)
    setOverrides({})
  }
  function getToggle(key: string, initial = true) {
    const open = overrides[key] ?? (mode === 'auto' ? initial : mode === 'open')
    return { 'aria-expanded': open, onClick: () => setOverrides({ ...overrides, [key]: !open }) }
  }
  function openGrid(row: InstanceRow, grid: 'anchor' | 'group') {
    const { task_instance_id: id, as_of_date: day } = row.key
    changeView({
      page: 'tasks',
      grid,
      target: grid === 'anchor' ? id : row.group!,
      focus: id,
      dayKey: day,
      center: day,
      centerId: id,
      listStart: back.start,
      listEnd: back.end,
      group: back.group,
      state: back.state,
      offset: back.offset,
      source,
    })
  }
  function renderTask(key: string, id: string, history: InstanceRow[]) {
    const toggle = getToggle(
      JSON.stringify([key, id]),
      items.length <= 40 || history.some((row) => isSelected(row, selected)),
    )
    const Chevron = toggle['aria-expanded'] ? ChevronDown : ChevronRight
    return (
      <div key={id} className="taskSeries">
        <button className="taskBranch" aria-label={'任务 ID ' + id} {...toggle}>
          <Chevron size={14} />
          <b title={id}>{id}</b>
        </button>
        {toggle['aria-expanded'] &&
          history.map((row) => (
            <InstanceLine
              key={row.key.as_of_date}
              row={row}
              selected={isSelected(row, selected)}
              inspect={() => openTask(row.key, source, back)}
              openDag={() => setDag(row.key)}
              openGrid={() => openGrid(row, 'anchor')}
            />
          ))}
      </div>
    )
  }
  if (!items.length) return <p className="empty">没有匹配的任务实例</p>
  return (
    <div className="taskRows">
      <div className="taskColumns treeHeading">
        <div>
          <button title="全部展开" aria-label="全部展开" onClick={() => changeAll('open')}>
            <ChevronsUpDown size={14} />
          </button>
          <button title="全部折叠" aria-label="全部折叠" onClick={() => changeAll('closed')}>
            <ChevronsDownUp size={14} />
          </button>
          业务日期
        </div>
        <span>当前状态</span>
        <span>状态更新时间</span>
        <span>运行次数</span>
        <span>当前版本</span>
        <span>操作</span>
      </div>
      {Array.from(groups, ([key, { row, tasks }]) => {
        const title = row.temporary ? '临时任务' : row.group || '未分组'
        const toggle = getToggle(key)
        const Chevron = toggle['aria-expanded'] ? ChevronDown : ChevronRight
        return (
          <div key={key} className="taskFamily">
            <div className="taskGroup">
              <button aria-label={'任务组 ' + title} {...toggle}>
                <Chevron size={15} />
                <b title={title}>{title}</b>
              </button>
              <GroupLinks row={row} source={source} openGrid={() => openGrid(row, 'group')} />
            </div>
            {toggle['aria-expanded'] && Array.from(tasks, ([id, history]) => renderTask(key, id, history))}
          </div>
        )
      })}
      {dag && <InstanceDag selected={{ key: dag }} source={source} onClose={() => setDag(undefined)} />}
    </div>
  )
}
