import { DeskSession, sendRequest } from '../desk_client'

export type VersionRef = { template: string; version: string; stamp: string }
export type VersionSummary = VersionRef & {
  branch: string | null
  official: number | null
  owner: string
  note: string
  updated: string
}
export type VersionRecord = VersionSummary & { source: string }
export type FolderItem = { folder_id: string; parent_id: string; name: string; stamp: string }
export type TemplateFile = {
  template: string
  folder_id: string
  stamp: string
  head: string | null
  active: boolean
}
export type ConfigCatalog = {
  templates: string[]
  versions: VersionSummary[]
  folders: FolderItem[]
  files: TemplateFile[]
}
export type PreviewReport = {
  enabled: boolean
  parameters: Record<string, { display_title: string; type: string; default: unknown }>
  preview?: { group: string; date: string; tasks: Record<string, unknown>[] }
}

export function showVersion(row: VersionSummary, head?: string | null) {
  return row.branch ?? 'main · v' + row.official + (row.version === head ? '' : '（导入）')
}
export function showAuthor(row: VersionSummary, head?: string | null) {
  return (row.branch ? '支线创建者 ' : row.version === head ? '提交人 ' : '导入人 ') + row.owner
}
export function splitVersions(catalog: ConfigCatalog, file: TemplateFile) {
  const versions = catalog.versions.filter((row) => row.template === file.template)
  const branches = versions.filter((row) => row.branch)
  const official = versions.filter((row) => row.official).sort((a, b) => b.official! - a.official!)
  const head = official.find((row) => row.version === file.head)
  const latest = head ?? official[0]
  const history = official.filter((row) => row !== latest)
  return { latest, branches, history, head }
}
export function getReference(row: VersionRef) {
  return { template: row.template, version: row.version, stamp: row.stamp }
}
const messages: Record<string, string> = {
  unknown_folder: '文件夹已不存在，请刷新后重新选择。',
  unknown_template: '模板不存在，请刷新列表。',
  folder_exists: '该目录下已有同名文件夹，请换一个名称。',
  folder_changed: '文件夹已变更，请刷新列表后重试。',
  file_changed: '模板位置已变更，请刷新列表后重试。',
  folder_not_empty: '只能删除空文件夹。请先移出其中的文件和子文件夹。',
  folder_cycle: '不能将文件夹移入自身或其子文件夹。',
  template_exists: '模板已存在，请从该模板新建支线。',
  invalid_config_name: '名称需以文字、数字、下划线或短横线开头，不能包含路径或首尾空格。',
  reserved_main: 'main 是保留名称，请为支线另取名字。',
  branch_exists: '此模板已有同名支线，请换一个名字。',
  official_exists: '此正式版本已经导入，不允许覆盖。',
  version_changed: '支线已更新，保留本页内容。请对比最新草稿，或另存为新支线。',
  unknown_version: '版本已删除，请刷新列表。可将本页内容另存为新支线。',
  branch_owner_required: '只有支线创建者可以覆盖或删除，正式版本只读。',
  invalid_group_preview: '请核对组标识、模板语法、参数和内置日历。模板须独立成文，不能导入其他文件。',
  sensitive_configuration: '检测到疑似敏感内容。请只使用非敏感连接名。',
  configuration_too_large: '请求过大，请检查源码和模拟参数。',
  unsupported_config_text: '仅支持 256 KiB 以内的 UTF-8 普通文本。',
  preview_timeout: '模拟已超过 20 秒，请检查表达式。',
  seeder_unavailable: '未安装同版本 Seeder，暂时无法模拟或导入。',
}
export async function requestConfig<T>(session: DeskSession, action: string, body: object): Promise<T> {
  try {
    return await sendRequest<T>('config/' + action, session, body)
  } catch (error) {
    const code = (error as Error).message
    throw Error(messages[code] || code)
  }
}
