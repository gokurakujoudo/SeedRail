import { DeskSession, sendRequest } from '../desk_client'

export type FileMap = Record<string, string>
export type DraftSummary = {
  id: string
  parent: string
  tip: string
  revision: number
  base: string
  pending: string | null
}
export type ConfigCatalog = { repo: string; base: string; branches: FileMap; drafts: DraftSummary[] }
export type PreviewSample = { day: string; parameters: Record<string, unknown> }
export type ConfigRevision = {
  files: FileMap
  original: FileMap
  revision: number
  parent: string
  base: string
  evidence: Record<string, PreviewSample>
}
export type PreviewReport = {
  affected: string[]
  missing: string[]
  proof: string
  groups: Record<
    string,
    {
      path: string
      enabled: boolean
      parameters: Record<string, { display_title: string; type: string; default: unknown }>
    }
  >
  evidence: Record<string, PreviewSample>
  preview?: { group: string; date: string; tasks: Record<string, unknown>[] }
}
export type HistoryRows = { history: string[]; blame: string[]; commits: string[] }
export type CommitReceipt = { status: string; target: string; request_id: string; draft: string }
const messages: FileMap = {
  config_not_configured: '尚未配置本机 Git 与独立配置仓，请联系管理员。',
  git_executable_unavailable: '无法启动本机 Git，请检查 git.executable。',
  config_repository_unavailable: '未找到独立的本地 Git 仓库，请检查 git.config_repo。',
  unsafe_config_repository: '请选择独立的业务配置仓库。',
  git_rev_parse_failed: '无法读取 main 分支，请确认仓库已有首次提交。',
  git_update_ref_failed: '分支已变化或不可写，请核对回执。',
  draft_changed: '草稿已更新，已保留本页内容，请先比较最新版本。',
  production_changed: '生产主线已更新。保留本页修改，从最新 main 重新创建草稿并预览。',
  draft_branch_changed: '临时支线已被外部修改，请核对已提交版本。',
  branch_checked_out: '这条支线已在本机检出，不能直接写入。',
  invalid_group_preview: '无法验证组。请检查模板语法、稳定 ID、参数、依赖和内置日历。',
  preview_required: '请先保存改动并验证全部受影响组。',
  sensitive_configuration: '检测到疑似敏感参数，禁止保存或展示。请改用非敏感连接名。',
  invalid_config_path: '请使用 groups/ 或 common/ 下的 .lclcfg 文件。',
  config_path_collision: '已有同名文件或文件夹。',
  receipt_pending: '上次提交尚待确认，请先核对回执。',
  git_hash_object_failed: '无法写入配置仓，请检查 Git 对象目录的写权限和剩余空间。',
  git_commit_tree_failed: '无法创建本地提交，请检查配置仓写权限和剩余空间。',
  repository_changed: '配置仓已切换，请重新加载页面，原草稿仍保留在原仓库下。',
  configuration_too_large: '请将配置文件控制在 256 份、合计 4 MiB 以内。',
  unsupported_config_text: '只支持不超过 256 KiB 的 UTF-8 普通文本文件。',
  preview_timeout: '模拟超过 20 秒。请检查模板中的表达式和引用范围。',
  seeder_unavailable: '未安装同版本 Seeder，暂不能预览或提交。',
}
export async function requestConfig<T>(session: DeskSession, action: string, payload: object): Promise<T> {
  try {
    return await sendRequest<T>('config/' + action, session, payload)
  } catch (error) {
    const code = (error as Error).message
    throw Error(messages[code] || code)
  }
}
