import { useCallback, useContext, useEffect, useRef, useState } from 'react'
import { SessionContext, notifyTabs, readRoute } from '../desk_client'
import {
  ConfigCatalog,
  VersionRecord,
  VersionSummary,
  getReference,
  requestConfig,
  PreviewReport,
  showVersion,
  splitVersions,
} from './config_client'
import type { EditorMode } from './source_editor'
import { readDocument } from './reference_routes'

export function useConfigDesk() {
  const session = useContext(SessionContext)
  const [catalog, setCatalog] = useState<ConfigCatalog>({ templates: [], versions: [], folders: [], files: [] })
  const pending = useRef(0)
  const previewRequest = useRef(0)
  const [page, setPage] = useState<'files' | 'source' | 'history'>('files')
  const [reviewPage, openReview] = useState<number | 'list' | 'policy' | 'new'>()
  const [reviewRevision, refreshReview] = useState(0)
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
  const [initialLine, setInitialLine] = useState<number>()
  const file = catalog.files.find((f) => f.template === template)
  const graph = file && splitVersions(catalog, file)
  const rows = graph ? [...graph.main, ...graph.branches] : []
  const selected = rows.find((r) => r.version === opened?.version)
  const stale = !!opened && selected?.stamp !== opened.stamp
  useEffect(() => {
    if (page === 'source' && reviewPage === undefined && !stale) return
    previewRequest.current++
    setReport(undefined)
  }, [page, reviewPage, stale])
  const dirty = !!opened && (text !== opened.source || note !== opened.note)
  const permits = (key: string, grant: string) => !!catalog.capabilities?.[key]?.includes('task_group_config_' + grant)
  const target = page === 'files' ? current : (file?.folder_id ?? current)
  const editor = permits(target, 'edit')
  const mine = !!opened?.branch && editor && opened.owner === session.principal
  const callConfig = <T>(action: string, item: object = {}) => requestConfig<T>(session, action, item)
  const readVersion = (row: VersionSummary) => callConfig<VersionRecord>('read', getReference(row))
  const editText = useCallback((value: string) => {
    previewRequest.current++
    setInitialLine(undefined)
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
    previewRequest.current++
    setReport(undefined)
    changePage('files')
  }
  function openVersion(group: string, row?: VersionRecord, line?: number) {
    setTemplate(group)
    setOpened(row)
    editText(row?.source ?? '')
    setInitialLine(line)
    setNote(row?.note ?? '')
    changePage('source')
    setGeneration((n) => n + 1)
  }
  async function refreshList() {
    const serial = ++pending.current
    const result = await callConfig<ConfigCatalog>('status')
    if (serial === pending.current) {
      // Comments and approvals can change while the template catalog stays identical.
      refreshReview((n) => n + 1)
      setCatalog((previous) => (JSON.stringify(previous) === JSON.stringify(result) ? previous : result))
    }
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
    const { head } = splitVersions(
      data,
      data.files.find((f) => f.template === group)!,
    )
    openVersion(group, head ? await readVersion(head) : undefined)
  }
  useEffect(() => {
    const route = readRoute()
    void runAction(async () => {
      const data = await refreshList()
      if (!route.template) return
      const { row, line } = await readDocument(route, data, readVersion)
      openVersion(route.template, row, line)
    })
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
      if ((event.target as Element).closest('.mast a, .profileMenu button:not([data-switch])') && !leaveEditor()) {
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
    const result = await callConfig<{ version: string; stamp: string; template?: string }>(action, {
      template: group,
      request_id,
      ...fields,
    })
    notifyTabs('config')
    await refreshList()
    const row = await callConfig<VersionRecord>('read', { template: group, ...result })
    openVersion(row.template, row)
    setNotice(
      row.branch
        ? '已保存支线 · ' + row.branch
        : (action === 'import' ? '已导入模板' : '已新建模板') + ' · main · v1 未激活',
    )
  }
  const linkedReview = catalog.reviews?.find(
    (r) => r.merged === opened?.version || (r.state === 'open' && r.version === opened?.version),
  )
  async function deleteBranch() {
    await callConfig('delete', {
      ...getReference(opened!),
      pr: linkedReview?.pr,
      revision: linkedReview?.revision,
      request_id: crypto.randomUUID(),
    })
    notifyTabs('config')
    openVersion(template)
    await selectGroup(template, await refreshList())
    setNotice('已删除支线 · ' + opened!.branch)
  }
  async function compareVersions(left: string, right: string) {
    async function readSide(id: string) {
      if (!id) return { label: '编辑区', source: text }
      const row = await readVersion(rows.find((v) => v.version === id)!)
      return { label: showVersion(row), source: row.source }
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
    setNotice('已载入 ' + showVersion(row) + '，保存后才会修改当前支线。')
  }
  async function simulateGroup(
    day?: string,
    parameters?: Record<string, unknown>,
    expressions?: Record<string, string>,
  ) {
    const serial = ++previewRequest.current
    // A failed date evaluation omits the form schema. Keep only the current version's declarations.
    const form = day && report ? { enabled: report.enabled, parameters: report.parameters } : undefined
    setReport(form)
    try {
      const result = await callConfig<PreviewReport>(day ? 'preview' : 'check', {
        ...getReference(opened!),
        day,
        parameters,
        expressions,
      })
      if (serial === previewRequest.current) setReport({ ...form, ...result })
    } catch (error) {
      if (serial === previewRequest.current) throw error
    }
  }
  return {
    catalog,
    reviewPage,
    reviewRevision,
    openReview,
    linkedReview,
    refreshList,
    callConfig,
    session,
    permits,
    policy: permits(target, 'approval'),
    file,
    folder,
    page,
    showFiles,
    changePage,
    organizeFiles,
    template,
    opened,
    rows,
    graph,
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
    initialLine,
    setGeneration,
    text,
    note,
    setNote,
    editText,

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
