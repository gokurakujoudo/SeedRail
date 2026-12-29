import type { RouteState, TaskKey } from './desk_client'

export function openDocument(route: RouteState) {
  // A new same-origin document inherits the opaque tab reference, never a password or URL token.
  // Drop its opener before navigation. The server issues a separate binding on load.
  const page = window.open('about:blank', '_blank')
  if (!page) return false
  page.opener = null
  page.location.replace(location.pathname + '#' + new URLSearchParams(route))
  return true
}

export function openInstance(key: TaskKey, source: string, version?: number, execution?: number) {
  return openDocument({
    page: 'tasks',
    id: key.task_instance_id,
    date: key.as_of_date,
    source,
    ...(execution ? { run: String(execution) } : {}),
    runVersion: version == null ? '' : String(version),
  })
}
