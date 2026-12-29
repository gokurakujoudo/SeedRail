import React from 'react'
import { ArrowLeft, ArrowUpRight, History } from 'lucide-react'
import type { ExecutionFact, FeedNode, InputFact, RouteState, TaskKey, TaskRecord, ViewPage } from './desk_client'
import {
  changeView,
  openTask,
  showText,
  describeRequirement,
  describeObservation,
  showExecution,
  executionTitle,
  showTime,
  useSnapshot,
} from './desk_client'
import { isTransient } from './desk_access'
import { usePinnedRun } from './task_definition'
import { VersionComparison } from './version_comparison'
import { ExecutionDetails } from './execution_details'
import { StatusBadge } from './desk_labels'
import { ControlPanel } from './execution_panel'
import { CascadeLauncher } from './recovery/cascade_workspace'
import './execution_history.css'

function DependencyList({
  node,
  evidence,
  follow,
}: {
  node: FeedNode
  evidence: InputFact[]
  follow: (k: TaskKey) => void
}) {
  if (node.target) {
    const key = node.target
    const fact = evidence.find(
      (e) => e.key.task_instance_id === key.task_instance_id && e.key.as_of_date === key.as_of_date,
    )
    return (
      <button className="upstream" onClick={() => follow(key)}>
        <ArrowUpRight size={15} />
        {key.task_instance_id} · {key.as_of_date} · 要求 {describeRequirement(node.required)}{' '}
        {fact ? ' · ' + describeObservation(node.required, fact) : ''}
      </button>
    )
  }
  return (
    <div className="tree">
      {node.rule} {node.n}
      {node.children!.map((n, i) => (
        <DependencyList key={i} node={n} evidence={evidence} follow={follow} />
      ))}
    </div>
  )
}

export function TaskDetail({
  task,
  route,
  source,
  back,
  stale,
}: {
  task: TaskKey
  route: RouteState
  source: string
  back: RouteState
  stale: boolean
}) {
  const gridRange = {
    listStart: (route.grid ? route.listStart : route.start) || '',
    listEnd: (route.grid ? route.listEnd : route.end) || '',
    start: '',
    end: '',
    center: task.as_of_date,
    centerId: task.task_instance_id,
  }
  const args = new URLSearchParams(task)
  const current = useSnapshot<TaskRecord>('instances/detail?' + args, source)
  const historyView = useSnapshot<ViewPage<ExecutionFact & { key: TaskKey }>>('executions?' + args, source)
  const t = current.error && !isTransient(current.error) ? undefined : current.data
  const overview = !route.grid && route.overviewBack?.startsWith('page=overview&') ? route.overviewBack : ''
  React.useEffect(() => {
    if (overview && route.seenVersion && t && t.version != null && String(t.version) !== route.seenVersion) {
      changeView({ ...Object.fromEntries(new URLSearchParams(overview)), notice: 'changed' })
    }
  }, [t, route.seenVersion, overview])
  // Replacing a task in another folder can leave only its earlier executions visible.
  const hidden = current.error && 'code' in current.error && current.error.code === 'unknown_instance'
  const archiveOnly = !!(route.run || route.runVersion) && (t?.limited || hidden)
  const history = historyView.error && !isTransient(historyView.error) ? undefined : historyView.data?.items
  const runs = archiveOnly
    ? history?.filter(
        ({ key }) => key?.task_instance_id === task.task_instance_id && key.as_of_date === task.as_of_date,
      )
    : history
  const run = usePinnedRun(runs, route)
  const displayRun = (id: number) => {
    const match = runs?.find((item) => item.execution_id === id)
    const version = match && match.version !== t?.version ? 'v' + match.version + ' · ' : ''
    return version + showExecution(match?.execution_number)
  }
  const error = historyView.error || (!archiveOnly && current.error)
  const controlsDisabled = !!error || stale || !run
  const missing = t?.decision?.evidence.filter((fact) => !fact.state) || []
  const follow = (key: TaskKey, evidence?: InputFact) =>
    openTask(
      key,
      source,
      route.grid
        ? {
            ...back,
            focus: key.task_instance_id,
            dayKey: key.as_of_date,
            family: '',
            status: '',
          }
        : back,
      evidence?.execution_id,
      evidence?.task_instance_version,
    )
  return (
    <section className="card detail">
      {route.id && (
        <button
          className="textButton"
          onClick={() => changeView(overview ? Object.fromEntries(new URLSearchParams(overview)) : back)}
        >
          <ArrowLeft size={16} />
          {overview ? '返回总览' : route.grid ? '收起详情' : '返回列表'}
        </button>
      )}
      {error && <p role="alert">数据未更新 · {error.message}</p>}
      {archiveOnly &&
        runs &&
        !stale &&
        (run ? (
          <>
            <div className="line">
              <h2>{task.task_instance_id}</h2>
              <StatusBadge state={run.state} />
            </div>
            <p className="muted">
              {task.as_of_date} · v{run.version} {showExecution(run.execution_number)} · ID {run.execution_id}
            </p>
            <p className="notice">当前版本详情不可见。这里只显示所选执行的历史记录。</p>
            <ExecutionDetails run={run} source={source} follow={follow} stale={false} readOnly />
          </>
        ) : (
          <p role="alert">{route.run ? '找不到指定执行' : '找不到指定版本 v' + route.runVersion}，请核对查看权限。</p>
        ))}
      {!archiveOnly && t && (
        <>
          <div className="line">
            <h2>{task.task_instance_id}</h2>
            <StatusBadge state={t.state} />
          </div>
          <p className="muted">
            {task.as_of_date}　·　v{t.version}　·　{t.owner ? '临时任务 / ' + t.owner : t.group}
          </p>
          <div className="buttons">
            {t.group && !t.owner && (
              <button
                onClick={() =>
                  changeView({
                    ...back,
                    ...gridRange,
                    grid: 'group',
                    expand: '',
                    family: '',
                    status: '',
                    target: t.group,
                    sort: '',
                    focus: task.task_instance_id,
                    dayKey: task.as_of_date,
                    source,
                  })
                }
              >
                任务组 Grid
              </button>
            )}
            <button
              onClick={() =>
                changeView({
                  ...back,
                  ...gridRange,
                  grid: 'anchor',
                  expand: '',
                  family: '',
                  status: '',
                  target: task.task_instance_id,
                  sort: task.as_of_date,
                  focus: task.task_instance_id,
                  dayKey: task.as_of_date,
                  source,
                })
              }
            >
              依赖 Grid
            </button>
          </div>
          {t.restricted && <p>存在受限依赖</p>}
          {!t.limited && (
            <>
              <p className="executionSummary" title={executionTitle(t.latest_id)}>
                当前执行 {displayRun(t.latest_id)}
                {t.state_changed_at && <span>{showTime(t.state_changed_at)}</span>}
                {runs && <span>执行次数 {runs.length}</span>}
                {t.priority != null && <span>派发优先级 {t.priority}</span>}
              </p>
              <div className="notice">
                <b>
                  {t.state === 'WaitDependency' && missing.length ? '等待上游登记' : showText(t.reason)}
                  {t.state === 'WaitDependency' && t.decision && ' · ' + t.decision.verdict}
                </b>
                {t.workers.map((w) => (
                  <p key={w.name}>
                    {w.name} · {showText(w.reason)} · 可用 {w.available}
                  </p>
                ))}
                {(t.not_before || t.retry_at || t.deadline) && (
                  <p>
                    最早 {showTime(t.not_before)}　重试 {showTime(t.retry_at)}　截止 {showTime(t.deadline)}
                  </p>
                )}
                {t.dependencies && (
                  <>
                    <h3>候选上游</h3>
                    <DependencyList node={t.dependencies} evidence={t.decision?.evidence || []} follow={follow} />
                  </>
                )}
              </div>
              {runs && !run && (route.run || route.runVersion) && (
                <p role="alert">
                  {route.run ? '找不到指定执行' : '找不到指定版本 v' + route.runVersion}，请从历史中选择。
                </p>
              )}
              {run && run.version !== t.version && (
                <p className="notice">
                  正在查看历史版本 v{run.version}，人工操作作用于当前版本 v{t.version}。
                </p>
              )}
              <ControlPanel
                key={'control/' + source + String(args)}
                task={t}
                disabled={controlsDisabled}
                stopping={!!runs?.some((e) => e.stop_pending)}
              />
              {t.can_recover && (
                <CascadeLauncher key={source + String(args)} task={task} source={source} disabled={controlsDisabled} />
              )}
              <div className="line">
                <h3>
                  <History size={16} /> 执行历史
                </h3>
                {runs && !stale && <VersionComparison key={source + String(args)} runs={runs} task={task} />}
                {run && run.execution_id !== t.latest_id && (
                  <small title={executionTitle(t.latest_id)}>
                    已有新执行 {displayRun(t.latest_id)}，当前视图保持不变
                  </small>
                )}
              </div>
              <div className="buttons runs">
                {runs
                  ?.slice()
                  .reverse()
                  .map((e) => (
                    <button
                      key={e.execution_id}
                      title={executionTitle(e.execution_id)}
                      aria-pressed={run === e}
                      onClick={() => openTask(task, source, back, e.execution_id)}
                    >
                      <span>
                        {showExecution(e.execution_number)} · v{e.version}　{e.state}
                      </span>
                      {e.execution_id === t.active_id && <small>活动执行</small>}
                      {e.execution_id === t.latest_id && <small>最近执行</small>}
                    </button>
                  ))}
              </div>
              {run && (
                <ExecutionDetails
                  run={run}
                  source={source}
                  follow={follow}
                  stale={stale || (!!error && !isTransient(error))}
                />
              )}
            </>
          )}
        </>
      )}
    </section>
  )
}
