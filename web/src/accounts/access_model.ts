export type Grants = { principal: string; rights: string[]; folders: Record<string, string[]> }
export type Account = Grants & { enabled: boolean; revision?: string; has_token?: boolean; has_password?: boolean }
type Folder = { folder_id: string; name: string; parent_id: string }
export type Listing = { accounts: Account[]; folders: Folder[] }
type Source = { right: string; folder_id: string }
type Effective = Record<string, Source[]>
type Impact = { folder_id: string; gained: string[]; lost: string[] }
export type Preview = {
  principal: string
  enabled: boolean
  folder_id: string
  revision: string
  confirmation: string
  complete: boolean
  total: number
  before: Effective
  after: Effective
  changes: Impact[]
}
export type Tree = ReturnType<typeof folderPaths>
export type Edit = { id: string; right: string; add: boolean }

export const rights: Record<string, string> = {
  task_group_config_view: '查看配置',
  task_group_config_edit: '编辑配置',
  task_group_config_approval: '审批与激活',
  task_view: '查看任务',
  task_execute: '执行任务',
  one_off_task_execute: '临时任务',
  audit: '全局审计',
}
export const abilities: Record<string, string> = {
  ...rights,
  read_formal: '正式命令和日志',
  read_temporary: '临时任务记录',
}

export function folderPaths(folders: Folder[]) {
  const all = new Map(folders.map((row) => [row.folder_id, row]))
  const paths = new Map([['', 'Task Group Root']])
  let complete = all.size === folders.length && !all.has('')
  for (const folder of all.keys()) {
    const lineage = new Set<string>()
    let id = folder
    while (!paths.has(id)) {
      const node = all.get(id)
      if (!node || lineage.has(id)) {
        complete = false
        break
      }
      lineage.add(id)
      id = node.parent_id
    }
    let prefix = paths.get(id)
    if (prefix) {
      for (const key of [...lineage].reverse()) {
        prefix += ' / ' + all.get(key)!.name
        paths.set(key, prefix)
      }
    }
  }
  return {
    complete,
    paths,
    name: (id: string) => paths.get(id) ?? '已移除 · ' + id,
  }
}

export function grantsOf({ principal, rights, folders }: Grants): Grants {
  return { principal, rights, folders }
}
export function assigned(user: Grants, id: string) {
  return id ? (user.folders[id] ?? []) : user.rights
}
export function toggleRight(user: Grants, id: string, right: string): Grants {
  const existing = assigned(user, id)
  const next = existing.includes(right) ? existing.filter((r) => r !== right) : [...existing, right]
  if (!id) return { ...user, rights: next }
  const folders = { ...user.folders }
  if (next.length) folders[id] = next
  else delete folders[id]
  return { ...user, folders }
}
export function directChanges(before: Grants, after: Grants): Edit[] {
  const edits: Edit[] = []
  const ids = new Set(['', ...Object.keys(before.folders), ...Object.keys(after.folders)])
  for (const id of ids) {
    const old = assigned(before, id)
    const next = assigned(after, id)
    for (const right of new Set([...old, ...next])) {
      const add = next.includes(right)
      if (old.includes(right) !== add) edits.push({ id, right, add })
    }
  }
  return edits
}

export function checkPreview(p: Preview, account: Account, id: string, tree: Tree) {
  const valid = (side: Effective) =>
    Object.keys(abilities).every(
      (key) =>
        Array.isArray(side[key]) &&
        side[key].every((source) => tree.paths.has(source.folder_id) && Object.hasOwn(rights, source.right)),
    )
  return (
    p.complete === true &&
    p.total === tree.paths.size &&
    p.principal === account.principal &&
    p.enabled === account.enabled &&
    p.revision === account.revision &&
    p.folder_id === id &&
    !!p.confirmation &&
    valid(p.before) &&
    valid(p.after) &&
    new Set(p.changes.map((row) => row.folder_id)).size === p.changes.length &&
    p.changes.every(
      (row) =>
        tree.paths.has(row.folder_id) && [...row.gained, ...row.lost].every((right) => Object.hasOwn(abilities, right)),
    )
  )
}
export function sourceLabel(source: Source, target: string, ability: string, tree: Tree) {
  const origin = source.folder_id
  const kind = origin === target ? '直接' : origin ? '继承' : '继承 · 根目录'
  const label = rights[source.right] + (source.right === ability ? '' : '隐含')
  return [kind, tree.name(origin), label].join(' · ')
}
export const issueText: Record<string, string> = {
  account_exists: '该账号已存在，请选择其他用户名',
  account_changed: '账号或目录已变化，请核对最新信息。',
  protected_account: '无法修改受保护的账号',
  preview_required: '原核对已失效，请重新核对变更。',
  unknown_folder: '目录已移除，请重新选择。',
  incomplete_scope: '目录结构不完整，暂时无法核对授权。',
  unknown_account: '未找到此账号，请刷新视图。',
}
