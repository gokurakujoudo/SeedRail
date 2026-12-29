import { useContext, useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import { stopsReading } from '../desk_access'
import { meanings, SessionContext, useSnapshot, type ViewPage } from '../desk_client'
import type { GridJournal } from './grid_batches'
import type { GridForecast } from './grid_forecast'
import { getId, type GridCell } from './grid_order'

type GridResult = ViewPage<GridCell> &
  GridJournal & {
    access_stamp: string
    truncated: boolean
    forecasts?: GridForecast[]
    forecasts_truncated?: boolean
    range_start?: string
    range_end?: string
  }

type Part = ReturnType<typeof useSnapshot<GridResult>>

function mergeParts(current?: GridResult, history?: GridResult, plan?: GridResult) {
  const first = current ?? history ?? plan
  if (!first) return
  // A forecast can reach a new registered neighbor or complete an existing
  // cell's links. It cannot replace an instance with a prediction.
  const cells = new Map<string, GridCell>()
  for (const part of [current, history, plan]) {
    for (const item of part?.items ?? []) cells.set(getId(item.key), item)
  }
  return {
    ...first,
    items: [...cells.values()],
    registered_total: plan?.registered_total ?? first.registered_total,
    batches: history?.batches,
    batches_incomplete: history?.batches_incomplete,
    forecasts: plan?.forecasts,
    forecasts_truncated: plan?.forecasts_truncated,
    truncated: first.truncated || plan?.truncated,
  }
}

export function useGridParts(query: URLSearchParams, source?: string) {
  const session = useContext(SessionContext)
  const path = 'grid?' + query + '&part='
  const scope = JSON.stringify([path, source, session.principal, session.rights, session.folders, session.tab])
  const predict = !query.has('before') && (query.has('center') || query.has('end'))
  const current = useSnapshot<GridResult>(path + 'current', source, 0)
  const history = useSnapshot<GridResult>(path + 'history', source, 0)
  const plan = useSnapshot<GridResult>(path + 'plan', source, 0, predict)
  const refreshCurrent = current.refetch
  const refreshHistory = history.refetch
  const refreshPlan = plan.refetch
  const parts = predict ? [current, history, plan] : [current, history]
  const fetching = parts.some((part) => part.isFetching)
  const interrupted = parts.some((part) => stopsReading(part.error))
  const busy = useRef(true)
  useLayoutEffect(() => {
    busy.current = fetching
  }, [fetching])
  // A slow forecast still needs the matching registered cells when it arrives.
  useEffect(() => {
    if (interrupted) return
    const timer = window.setInterval(() => {
      if (document.hidden || busy.current) return
      const options = { cancelRefetch: false }
      void refreshCurrent(options)
      void refreshHistory(options)
      if (predict) void refreshPlan(options)
    }, 4000)
    return () => window.clearInterval(timer)
  }, [path, predict, refreshCurrent, refreshHistory, refreshPlan, interrupted])

  const loading: string[] = []
  const issues: string[] = []
  let frame: GridResult | undefined
  function read(part: Part, label: string) {
    if (part.error) issues.push(label + '加载失败 · ' + part.error.message)
    else if (!part.data) loading.push(label)
    else {
      frame ??= part.data
      if (part.data.source === frame.source && part.data.revision === frame.revision) return part.data
      if (part.isFetching) loading.push(label)
      else issues.push(label + '与当前数据版本不一致，等待刷新')
    }
  }
  const live = read(current, '当前实例')
  const previous = read(history, '历史')
  const forecast = predict ? read(plan, '计划') : undefined
  const data = useMemo(() => mergeParts(live, previous, forecast), [live, previous, forecast])
  const saved = useRef<{ scope: string; data: NonNullable<typeof data> } | null>(null)
  // Retain a page only across a transient transport failure. A refused read
  // may mean that even a previously visible task is no longer authorized.
  const refused = parts.some(({ error }) => {
    if (!error) return false
    const { code, status } = error as Error & { code?: string; status?: number }
    if (status === 0) return false
    return (
      !status ||
      status < 500 ||
      !code ||
      !['scheduler_unreachable', 'scheduler_unavailable', 'unavailable'].includes(code)
    )
  })
  const received = parts.flatMap(({ data }) => (data ? [data] : []))
  const changed = new Set(received.map((result) => result.source)).size > 1
  const grantsChanged = new Set(received.map((result) => result.access_stamp)).size > 1
  if (changed) issues.push(meanings.runtime_changed)
  if (grantsChanged) issues.push(meanings.grants_changed)
  const blocked = refused || changed || grantsChanged || !!session.lifetime?.aborted
  const savedPage = saved.current
  const prior =
    !blocked &&
    savedPage?.scope === scope &&
    received.every(
      ({ source, access_stamp }) => savedPage.data.source === source && savedPage.data.access_stamp === access_stamp,
    )
      ? savedPage.data
      : undefined
  const complete = !fetching && !!live && !!previous && (!predict || !!forecast)
  useLayoutEffect(() => {
    if (!prior) saved.current = null
    if (complete && data && !blocked) saved.current = { scope, data }
  }, [blocked, complete, data, scope, prior])
  const holding = !!prior && !complete
  if (holding && !fetching) issues.push('显示上次完整结果')
  return {
    data: blocked ? undefined : holding ? prior : data,
    loading: holding && fetching ? '最新数据，暂时显示上次完整结果' : loading.join('、'),
    error: issues.join('。'),
    registeredReady: !blocked && (holding || (!!live && !!previous)),
  }
}
