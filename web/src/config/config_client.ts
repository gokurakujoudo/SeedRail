import { DeskSession, sendRequest } from '../desk_client'
import type { ReviewSide } from './review_models'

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
  head: string
  active: boolean
  disabled?: boolean
  published?: string | null
  sequence?: number
}
export type ConfigCatalog = {
  capabilities?: Record<string, string[]>
  reviews?: import('./review_models').ReviewSummary[]
  templates: string[]
  versions: VersionSummary[]
  folders: FolderItem[]
  files: TemplateFile[]
}
export type AccessNote = {
  task: string
  tags: string[]
  alias: string
  team: string
  manual: string
  revision: number
  verify: 'feed' | 'mapping' | 'release'
  official: number
}
export type PreviewReport = Pick<ReviewSide, 'enabled' | 'error' | 'parameter' | 'calendar_sources' | 'unavailable'> & {
  parameters?: Record<string, { display_title: string; type: string; default: unknown; default_literal?: string }>
  parameter_json?: string
  access_notes?: AccessNote[]
  rule_effects?: import('../release/rule_model').Side
  preview?: { group: string; date: string; tasks: Record<string, unknown>[] }
}

export function showVersion(row: VersionSummary) {
  return row.branch ?? 'main · v' + row.official
}
export function showAuthor(row: VersionSummary) {
  return (row.branch ? '支线创建者 ' : '提交人 ') + row.owner
}
export function splitVersions(catalog: ConfigCatalog, file: TemplateFile) {
  const versions = catalog.versions.filter((row) => row.template === file.template)
  const main = versions.filter((row) => row.official).sort((a, b) => a.official! - b.official!)
  const head = main.find((row) => row.version === file.head)
  const branches = versions.filter((row) => row.branch)
  return { branches, main, head }
}
export function getReference(row: VersionRef) {
  return { template: row.template, version: row.version, stamp: row.stamp }
}
const messages: Record<string, string> = {
  comment_changed: '评论已被修改，请刷新后重新编辑。',
  unknown_trial: '试跑结果已失效，请重新运行后保存。',
  review_changed: '评审已更新或已关闭，请重新核对最新轮次。',
  confirm_review_close: '关联 PR 已变化，请刷新并重新确认删除。',
  review_exists: '该支线已有开放 PR，请刷新后查看。',
  policy_changed: '审批策略已更新，请重新打开。',
  merge_blocked: '尚未满足合并条件，请检查当前票数和正式检查。',
  invalid_position: '请核对评论侧和行号。',
  failure_reason_required: '请说明为何接受失败样例。',
  unknown_folder: '文件夹已不存在，请刷新后重新选择。',
  unknown_template: '模板不存在，请刷新列表。',
  folder_exists: '该目录下已有同名文件夹，请换一个名称。',
  folder_changed: '文件夹已变更，请刷新列表后重试。',
  folder_not_empty: '只能删除空文件夹。',
  template_exists: '模板已存在，请从该模板新建支线。',
  invalid_config_name: '名称需以文字、数字、下划线或短横线开头，不能包含路径或首尾空格。',
  reserved_main: 'main 是保留名称，请为支线另取名字。',
  branch_exists: '此模板已有同名支线，请换一个名字。',
  invalid_main_import: '导入模板时由系统创建 main · v1，不能指定版本号或支线。',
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
