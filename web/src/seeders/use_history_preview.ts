import { useContext, useLayoutEffect, useRef, useState } from 'react'
import { SessionContext, sendRequest, showText } from '../desk_client'
import type { ConnectionIssue } from '../desk_access'
import type { HistoryPlan } from './history_comparison'
import type { SeedTemplate, LockedOrigin } from './seed_models'

type Input = { version?: string | null; deadline?: string; request_id: string; [field: string]: unknown }
type Preview = { plan: HistoryPlan; body: Input; stamp: string; rechecked: boolean }

export function useRegistrationRefresh(
  source: string | undefined,
  refetch: () => Promise<{ data?: { source: string }; error: unknown }>,
) {
  const { access } = useContext(SessionContext)
  useLayoutEffect(() => {
    if (!access || !source) return
    access.refreshSeeds = async () => {
      const result = await refetch()
      return !result.error && result.data?.source === source
    }
    return () => {
      access.refreshSeeds = undefined
    }
  }, [source, refetch, access])
}
type Options = {
  source?: string
  current?: SeedTemplate
  publications: SeedTemplate[]
  locked?: LockedOrigin
  busy: boolean
  submit: (body: Record<string, unknown>) => void | Promise<void>
  close: (message?: string) => void
  refresh?: () => void
  refuse?: (message: string, changed: boolean) => void
}

const reasons: Record<string, string> = {
  history_upgrade_required: '待停影响未知。请更新服务后重新预览。',
  main_changed: '主线或激活序号已变化。请核对任务范围后重新预览。',
  history_changed: '核对依据已变化。请重新预览。',
  version_pending: '相关任务正在换版，完成后请重新预览。',
  invalid_selection: '所选任务已失效。请核对任务范围后重新预览。',
}

export function useHistoryPreview({
  source,
  current,
  publications,
  locked,
  busy,
  submit,
  close,
  refresh,
  refuse,
}: Options) {
  const session = useContext(SessionContext)
  const stamp = JSON.stringify([source, current?.template, current?.version, current?.sequence])
  const [warning, warn] = useState('')
  const [preview, show] = useState<Preview>()
  const [checking, check] = useState(false)
  const pending = useRef<AbortController | undefined>(undefined)
  const sending = useRef(false)
  const summary = useRef<{ scope: string; reference?: string } | undefined>(undefined)
  useLayoutEffect(() => {
    check(false)
    show(undefined)
    return () => {
      pending.current?.abort()
      pending.current = undefined
    }
  }, [stamp])

  const calendars = new Map(publications.map((row) => [row.template, row]))
  const calendarChanged = preview?.plan.days.some((day) =>
    day.calendar_sources?.some((ref) => {
      const live = calendars.get(ref.template)
      return (
        !ref.restricted && live && (!live.can_read || live.version !== ref.version || live.sequence !== ref.sequence)
      )
    }),
  )
  useLayoutEffect(() => {
    if (calendarChanged) {
      show(undefined)
      warn('上游日历的激活记录或可见范围已变化，请重新预览。')
    }
  }, [calendarChanged])

  function edit() {
    summary.current = undefined
    warn('')
  }

  function reject(error: unknown) {
    show(undefined)
    const issue = error as ConnectionIssue
    const code = issue.code ?? ''
    if (code === 'series_changed') {
      close('来源记录或原参数已变化，请重新选择来源。需要新参数时请使用手工 Seed。')
      refresh?.()
      return
    }
    const changed = code === 'runtime_changed' || code === 'source_changed'
    if (changed || code === 'folder_conflict' || issue.status === 401 || issue.status === 403) {
      const message = changed ? showText('runtime_changed') : '当前权限无法核对登记范围，请重新选择。'
      if (refuse) refuse(message, changed)
      else close(message)
      return
    }
    warn(Object.hasOwn(reasons, code) ? reasons[code] : issue.message)
    if (code === 'main_changed') refresh?.()
  }

  async function compare(body: Input) {
    if (busy || pending.current || sending.current) return
    const controller = new AbortController()
    pending.current = controller
    const { request_id, version, ...inputs } = body
    const scope = JSON.stringify(inputs)
    const previous = summary.current?.scope === scope ? summary.current : undefined
    summary.current = undefined
    check(true)
    warn('')
    try {
      const proof = previous?.reference ? { historyReference: previous.reference } : undefined
      const plan = await sendRequest<HistoryPlan>('seeders/history', session, body, controller.signal, proof)
      if (controller.signal.aborted) return
      if (!plan?.source || source !== plan.source) return reject({ code: 'runtime_changed' })
      if (!plan.context || !plan.confirmation || !Array.isArray(plan.items) || !Array.isArray(plan.days))
        return reject({ code: 'history_upgrade_required' })
      if (plan.context.official !== current?.published || plan.context.sequence !== current?.sequence)
        return reject({ code: 'main_changed' })
      const { origin_day, origin_official } = plan.context
      if (
        (origin_day != null && origin_day !== locked?.day) ||
        (origin_official != null && origin_official !== locked?.official)
      )
        return reject({ code: 'series_changed' })
      summary.current = { scope, reference: plan.reference }
      show({ plan, body, stamp, rechecked: !!previous })
    } catch (error) {
      if (!controller.signal.aborted) reject(error)
    } finally {
      if (pending.current === controller) {
        pending.current = undefined
        check(false)
      }
    }
  }

  async function confirm(selected: string[]) {
    if (!preview || preview.stamp !== stamp || sending.current || busy) return
    sending.current = true
    try {
      await submit({ ...preview.body, selected, confirmation: preview.plan.confirmation })
    } catch (error) {
      if (!session.lifetime?.aborted) reject(error)
    } finally {
      sending.current = false
    }
  }

  return {
    preview: preview?.stamp === stamp && !calendarChanged ? preview : undefined,
    checking,
    warning,
    warn,
    edit,
    reject,
    compare,
    confirm,
    adjust: () => show(undefined),
  }
}
