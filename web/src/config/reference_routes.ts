import type { RouteState } from '../desk_client'
import { splitVersions, type ConfigCatalog, type VersionRecord, type VersionSummary } from './config_client'
import { locateTask } from './reference_links'

export const blockedTab = '浏览器拦截了新标签页，请允许本站打开新标签页后重试。'

export async function readDocument(
  route: RouteState,
  catalog: ConfigCatalog,
  read: (version: VersionSummary) => Promise<VersionRecord>,
) {
  const { template, version, stamp, definition } = route
  const file = catalog.files.find((f) => f.template === template)
  if (!file) throw Error('找不到可访问的组模板 ' + template)
  const { main, branches, head } = splitVersions(catalog, file)
  if (version !== undefined) {
    const target = [...main, ...branches].find((v) => v.version === version && v.stamp === stamp)
    if (!target) throw Error('引用来源不可用或已变化，请重新核对下游影响。')
    const row = await read(target)
    const line = Number(route.line)
    if (!Number.isSafeInteger(line) || line < 0 || line > row.source.split(/\r?\n/).length)
      throw Error('引用行号无效，请重新核对下游影响。')
    return { row, line: line || undefined }
  }
  const active = main.find((v) => v.version === file.published)
  if (definition !== undefined) {
    if (!active || file.disabled) throw Error('未找到可查看的激活版本，无法定位。')
    const row = await read(active)
    const line = locateTask(row.source, definition)
    if (!line) throw Error('当前激活版无此任务，仍引用原 ID。')
    return { row, line }
  }
  const target = active ?? head
  return { row: target ? await read(target) : undefined, line: undefined }
}
