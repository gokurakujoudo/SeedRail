import { useCallback, useContext, useEffect, useRef, useState } from 'react'
import { SessionContext, canAccess, notifyTabs } from '../desk_client'
import {
  ConfigCatalog,
  VersionRecord,
  VersionSummary,
  getReference,
  requestConfig,
  PreviewReport,
  showVersion,
} from './config_client'
import type { EditorMode } from './source_editor'

export function useConfigDesk() {
  const session = useContext(SessionContext)
  const [catalog, setCatalog] = useState<ConfigCatalog>({ templates: [], versions: [], folders: [], files: [] })
  const pending = useRef(0)
  const [page, setPage] = useState<'files' | 'source' | 'history'>('files')
  const [current, setCurrent] = useState('')
  const folder = catalog.folders.find((f) => f.folder_id === current)
  const [template, setTemplate] = useState('')
  const [opened, setOpened] = useState<VersionRecord>()
  const [text, setText] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [report, setReport] = useState<PreviewReport>()
  const [mode, setMode] = useState<EditorMode>('编辑')
  const [comparison, setComparison] = useState<{ before: string; after: string; title: string }>()
  const [generation, setGeneration] = useState(0)
  const rows = catalog.versions.filter((r) => r.template === template)
  const file = catalog.files.find((f) => f.template === template)
  const selected = rows.find((r) => r.version === opened?.version)
  const stale = !!opened && selected?.stamp !== opened.stamp
  const dirty = !!opened && (text !== opened.source || note !== opened.note)
  const editor = canAccess(session, 'config_edit')
  const mine = !!opened?.branch && editor && opened.owner === session.principal
  const callConfig = <T>(action: string, item: object = {}) => requestConfig<T>(session, action, item)
  const readVersion = (row: VersionSummary) => callConfig<VersionRecord>('read', getReference(row))
  const editText = useCallback((value: string) => {
    setText(value)
    setReport(undefined)
  }, [])
  async function runAction(action: () => Promise<unknown>, reportError = setError) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      await action()
    } catch (e) {
      reportError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  function leaveEditor() {
    return !dirty || confirm('当前草稿有未保存的修改，确定放弃这些修改吗？')
  }
  function changePage(target: typeof page) {
    setComparison(undefined)
    setMode('编辑')
    setPage(target)
  }
  function showFiles(id: string) {
    if (!leaveEditor()) return
    setCurrent(id)
    setOpened(undefined)
    setTemplate('')
    setNotice('')
    setError('')
    setReport(undefined)
    changePage('files')
  }
  function openVersion(group: string, row?: VersionRecord) {
    setTemplate(group)
    setOpened(row)
    editText(row?.source ?? '')
    setNote(row?.note ?? '')
    changePage('source')
    setGeneration((n) => n + 1)
  }
  async function refreshList() {
    const serial = ++pending.current
    const result = await callConfig<ConfigCatalog>('status')
    if (serial === pending.current) setCatalog(result)
    return result
  }
  async function organizeFiles(action: string, fields: object, message: string) {
    const result = await callConfig<{ folder_id: string }>(action, { ...fields, request_id: crypto.randomUUID() })
    notifyTabs('config')
    await refreshList()
    if (action === 'create_folder') setCurrent(result.folder_id)
    if (action === 'delete_folder') setCurrent(folder!.parent_id)
    setNotice(message)
  }
  async function selectGroup(group: string, data = catalog) {
    const versions = data.versions.filter((r) => r.template === group)
    const head = data.files.find((f) => f.template === group)?.head
    const row =
      versions.find((v) => v.version === head) ??
      versions.find((v) => v.branch && v.owner === session.principal) ??
      versions.find((v) => v.branch) ??
      versions.sort((a, b) => b.official! - a.official!)[0]
    openVersion(group, row ? await readVersion(row) : undefined)
  }
  useEffect(() => {
    void runAction(refreshList)
    const refresh = () => void refreshList().catch((e) => setError(e.message))
    const channel = typeof BroadcastChannel === 'undefined' ? undefined : new BroadcastChannel('seedrail')
    if (channel)
      channel.onmessage = (e) => {
        if (e.data === 'config') refresh()
      }
    const timer = setInterval(refresh, 30000)
    window.addEventListener('refresh-config', refresh)
    return () => {
      channel?.close()
      clearInterval(timer)
      window.removeEventListener('refresh-config', refresh)
    }
  }, [])
  useEffect(() => {
    if (!dirty) return
    function warnUser(event: BeforeUnloadEvent) {
      event.preventDefault()
      event.returnValue = true
    }
    function guardLink(event: MouseEvent) {
      if ((event.target as Element).closest('.mast a, .profileMenu button') && !leaveEditor()) {
        event.preventDefault()
        event.stopPropagation()
      }
    }
    window.addEventListener('beforeunload', warnUser)
    document.addEventListener('click', guardLink, true)
    return () => {
      window.removeEventListener('beforeunload', warnUser)
      document.removeEventListener('click', guardLink, true)
    }
  }, [dirty])
  async function saveVersion(action: string, group: string, fields: object) {
    const request_id = crypto.randomUUID()
    const result = await callConfig<{ version: string; stamp: string }>(action, {
      template: group,
      request_id,
      ...fields,
    })
    notifyTabs('config')
    await refreshList()
    const row = await callConfig<VersionRecord>('read', { template: group, ...result })
    openVersion(group, row)
    setNotice(action === 'import' ? '已导入只读历史版本' : '已保存支线 · ' + row.branch)
  }
  async function deleteBranch() {
    await callConfig('delete', { ...getReference(opened!), request_id: crypto.randomUUID() })
    notifyTabs('config')
    openVersion(template)
    await selectGroup(template, await refreshList())
    setNotice('已删除支线 · ' + opened!.branch)
  }
  async function compareVersions(left: string, right: string) {
    async function readSide(id: string) {
      if (!id) return { label: '编辑区', source: text }
      const row = await readVersion(rows.find((v) => v.version === id)!)
      return { label: showVersion(row, file?.head), source: row.source }
    }
    const [a, b] = await Promise.all([readSide(left), readSide(right)])
    setComparison({ before: a.source, after: b.source, title: a.label + ' → ' + b.label })
    setPage('history')
    setMode('并排')
  }
  async function loadVersion(id: string) {
    const row = await readVersion(rows.find((v) => v.version === id)!)
    editText(row.source)
    setGeneration((n) => n + 1)
    setMode('编辑')
    setNotice('已载入 ' + showVersion(row, file?.head) + '，保存后才会修改当前支线。')
  }
  async function simulateGroup(day?: string, parameters?: Record<string, unknown>) {
    setReport(await callConfig<PreviewReport>(day ? 'preview' : 'check', { ...getReference(opened!), day, parameters }))
  }
  return {
    catalog,
    file,
    folder,
    page,
    showFiles,
    changePage,
    organizeFiles,
    template,
    opened,
    rows,
    selected,
    editor,
    mine,
    stale,
    dirty,
    busy,
    error,
    notice,
    report,
    mode,
    setMode,
    comparison,
    generation,
    setGeneration,
    text,
    note,
    setNote,
    editText,
    admin: canAccess(session, 'admin'),
    runAction,
    leaveEditor,
    openVersion,
    readVersion,
    selectGroup,
    saveVersion,
    deleteBranch,
    compareVersions,
    loadVersion,
    simulateGroup,
  }
}
export type ConfigDesk = ReturnType<typeof useConfigDesk>
