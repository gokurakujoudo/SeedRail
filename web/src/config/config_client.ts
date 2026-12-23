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
export type ConfigCatalog = { templates: string[]; versions: VersionSummary[] }
export type PreviewReport = {
  enabled: boolean
  parameters: Record<string, { display_title: string; type: string; default: unknown }>
  preview?: { group: string; date: string; tasks: Record<string, unknown>[] }
}

export function showVersion(row: VersionSummary) {
  return row.branch ?? 'main · v' + row.official + '（导入）'
}
export function getReference(row: VersionRef) {
  return { template: row.template, version: row.version, stamp: row.stamp }
}
const messages: Record<string, string> = {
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
