export type ConnectionIssue = Error & { status?: number; code?: string }

export function isTransient(issue: unknown) {
  const { status, code } = (issue ?? {}) as ConnectionIssue
  return (
    status === 0 ||
    (status !== undefined &&
      status >= 500 &&
      (!code || !['worker_offline', 'stream_unavailable', 'preview_timeout', 'seeder_unavailable'].includes(code)))
  )
}

export function stopsReading(issue: unknown) {
  const { status, code } = (issue ?? {}) as ConnectionIssue
  return status === 401 || status === 403 || code === 'source_changed' || code === 'runtime_changed'
}

const readActions = new Set([
  'config/status',
  'config/explain_release',
  'config/read',
  'config/review',
  'config/reviews',
  'config/folder_policy',
  'config/receipt',
  'config/impact',
  'seeders/graph',
])
const snapshotPaths = /^(grid|instances|executions|overview|workers|seeders)(?:[/?]|$)/
type Refusal = { message: string; changed: boolean; resource?: string }
function resourceKey(path: string) {
  // Changing streams, offsets or log limits does not grant access to an execution.
  return path.match(/^executions\/\d+\/logs\b/)?.[0] ?? path
}
type Outstanding = { id: string; kind: 'operation' | 'seed' | 'cascade'; source?: string }
type AccessState = {
  revision: number
  offline?: number
  refused: Record<string, Refusal>
  uncertain: Outstanding[]
}

export function verifyAccess() {
  window.dispatchEvent(new Event('retry-access'))
}

// One binding owns one controller. A new page generation cannot reuse an old
// request, a pending confirmation or a partially decoded log stream.
export class DeskAccess {
  constructor(readonly binding: number) {}
  private current: AccessState = { revision: 0, refused: {}, uncertain: [] }
  private pending = new Map<string, Outstanding>()
  private subscriptions = new Set<() => void>()
  private lastSeen = Date.now()
  private catalogUnavailable = false
  private source?: string
  private controller = new AbortController()
  page = ''
  requireSelection = false
  get signal() {
    return this.controller.signal
  }
  snapshot = () => this.current
  subscribe = (receive: () => void) => {
    this.subscriptions.add(receive)
    return () => {
      this.subscriptions.delete(receive)
    }
  }
  private update(state: AccessState) {
    this.current = state
    this.subscriptions.forEach((receive) => receive())
  }
  private reset(refused: AccessState['refused']) {
    this.catalogUnavailable = false
    this.controller.abort()
    this.controller = new AbortController()
    this.update({ revision: this.current.revision + 1, refused, uncertain: [...this.pending.values()] })
  }
  suspend() {
    if (!this.current.offline) this.update({ ...this.current, offline: this.lastSeen })
  }
  verified(retry: boolean) {
    this.lastSeen = Date.now()
    // A healthy identity endpoint says nothing about an unavailable catalog.
    // Keep the editor mounted until the user explicitly chooses to reload.
    if (this.catalogUnavailable && !retry) return
    const refused = { ...this.current.refused }
    if (retry && refused[this.page]) delete refused[this.page]
    else if (!this.current.offline) return
    this.reset(refused)
  }
  invalidate(message: string, changed: boolean, page = this.page, path = '') {
    if (!page) return
    const partial = !changed && page === 'tasks' && /^(instances\/detail|executions|grid)\b/.test(path)
    const refusal = { message, changed, resource: partial ? resourceKey(path) : undefined }
    if (page !== this.page && !changed) {
      this.update({ ...this.current, refused: { ...this.current.refused, [page]: refusal } })
      return
    }
    page = this.page
    history.replaceState(history.state, '', location.pathname + '#page=' + encodeURIComponent(page))
    if (changed) {
      this.source = undefined
      this.requireSelection = true
    }
    this.reset({ ...this.current.refused, [page]: refusal })
  }
  checkRequest(path: string, body: unknown) {
    const blocked = this.current.refused[this.page]
    if (blocked?.resource === resourceKey(path)) throw Object.assign(Error(blocked.message), { status: 403 })
    if (this.current.offline && body !== undefined && !readActions.has(path))
      throw Error('连接尚未恢复，请重新核对后再提交。')
  }
  track(path: string, body: unknown) {
    if (!body || typeof body !== 'object' || !('request_id' in body) || typeof body.request_id !== 'string') return
    const id = body.request_id
    const source = this.source
    if (path === 'operations') this.pending.set(id, { id, kind: 'operation', source })
    else if (path === 'seeders/history' && 'confirmation' in body && body.confirmation)
      this.pending.set(id, { id, kind: 'seed', source })
    else if (path === 'cascades/run') this.pending.set(id, { id, kind: 'cascade', source })
    else return
    return id
  }
  finish(id: string, receipt?: { source?: string; kind?: string }) {
    const item = this.pending.get(id)
    if (receipt && (item?.kind !== receipt.kind || (item?.source && item.source !== receipt.source))) return
    this.pending.delete(id)
    if (this.current.uncertain.some((entry) => entry.id === id))
      this.update({ ...this.current, uncertain: this.current.uncertain.filter((entry) => entry.id !== id) })
  }
  observe(path: string, body: unknown, data: unknown) {
    if (body !== undefined || !snapshotPaths.test(path) || !data || typeof data !== 'object') return
    this.lastSeen = Date.now()
    const source = 'source' in data ? data.source : undefined
    if (typeof source !== 'string' || !source) return
    if (this.source && this.source !== source)
      throw Object.assign(Error('运行库已更换，请返回列表重新选择'), { code: 'runtime_changed' })
    this.source = source
  }
  reject(path: string, body: unknown, issue: ConnectionIssue, page?: string, requestId?: string) {
    if (issue.status === 401) {
      window.dispatchEvent(new CustomEvent('session-rejected', { detail: this }))
      return
    }
    const read = body === undefined || readActions.has(path)
    const uncertain = requestId && (issue.status === 0 || (issue.status ?? 0) >= 500)
    if (issue.code === 'runtime_changed' || issue.code === 'source_changed') this.invalidate(issue.message, true)
    else if (issue.status === 403 && (read || issue.code === 'grants_changed'))
      this.invalidate(issue.message, false, page, path)
    else if (uncertain || ((body === undefined || path === 'config/status') && isTransient(issue))) {
      if (path === 'config/status') this.catalogUnavailable = true
      this.suspend()
    }
    if (issue.status === 403 || uncertain || (!read && isTransient(issue)))
      window.dispatchEvent(new Event('verify-session'))
  }
}
