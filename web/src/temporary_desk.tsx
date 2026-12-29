import { DateControl } from './date_control'
import React, { useContext, useEffect, useState } from 'react'
import { ArrowRight, Plus, Trash2, FileCheck2 } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import {
  canAccess,
  changeView,
  DeskReceipt,
  notifyTabs,
  openTask,
  RouteState,
  sendRequest,
  SessionContext,
  showText,
  useSnapshot,
} from './desk_client'
import { RepairWarning, type RepairSource } from './repair_links'
import { ReceiptDetail } from './request_records'

const numbers = ['priority', 'retries']
export function buildTask(data: FormData, argv: string[]) {
  const result: Record<string, unknown> = { argv }
  for (const [name, value] of data) {
    const text = String(value).trim()
    if (!text) continue
    if (numbers.includes(name)) result[name] = Number(text)
    else if (['deadline', 'not_before'].includes(name)) result[name] = new Date(text).toISOString()
    else if (['timeout', 'retry_delay'].includes(name)) result[name] = 'PT' + text + 'S'
    else if (name === 'tags')
      result.tags = text
        .split(',')
        .map((v) => v.trim())
        .filter(Boolean)
    else if (['depends', 'env', 'expected_exit_codes'].includes(name)) {
      try {
        result[name] = JSON.parse(text)
      } catch {
        throw Error(name + ' 的 JSON 格式有误')
      }
    } else result[name] = text
  }
  return result
}

export function TemporaryDesk({ route }: { route: RouteState }) {
  if (route.preview) return <PreviewPanel key={route.preview} id={route.preview} />
  if (route.repair) return <CopyCommand key={route.source + '/' + route.repair} route={route} />
  return <CommandForm />
}

function CopyCommand({ route }: { route: RouteState }) {
  const { data, error } = useSnapshot<RepairSource>('executions/' + encodeURIComponent(route.repair), route.source)
  if (error) return <p role="alert">{error.message}</p>
  if (!data) return <p>正在核对原任务…</p>
  if (!data.repair || !data.definition?.argv || data.repair_blocked || data.repair.source !== route.source)
    return <p role="alert">{showText(data.repair_blocked ? 'repair_in_flight' : 'repair_changed')}</p>
  return <CommandForm original={data} />
}

function CommandForm({ original }: { original?: RepairSource }) {
  const [pinned] = useState(original)
  const definition = pinned?.definition
  const folder = definition?.scope.at(-1)
  const changed = JSON.stringify(pinned?.repair) !== JSON.stringify(original?.repair)
  const session = useContext(SessionContext)
  const folders = useSnapshot<Record<string, string>>('one-off-folders')
  const hasFolder = !!folders.data && Object.keys(folders.data).length > 0
  const [args, setArgs] = useState(definition?.argv ?? ['']),
    [issue, setIssue] = useState(''),
    [busy, setBusy] = useState(false)
  async function createPreview(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    setBusy(true)
    setIssue('')
    try {
      if (!folders.data || folders.error || !hasFolder) throw Error('请先确认运行目录')
      const task = buildTask(new FormData(e.currentTarget), args)
      if (pinned) {
        if (changed || folder === undefined || !(folder in folders.data)) throw Error(showText('repair_changed'))
        task.folder_id = folder
        task.repair = pinned.repair
      }
      const preview = await sendRequest<DeskReceipt>('temporary-tasks/preview', session, task)
      setArgs([''])
      changeView({ page: 'new', preview: preview.preview_id! })
    } catch (error) {
      setIssue((error as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <form className="card taskForm" onSubmit={createPreview}>
      <h2>运行命令</h2>
      {pinned?.repair && (
        <>
          <button type="button" onClick={() => openTask(pinned.key, pinned.repair!.source, {}, pinned.execution_id)}>
            返回原任务 · {pinned.key.task_instance_id} · v{pinned.version}
          </button>
          <small>工作目录和环境未复制。时间窗口、依赖、重试和优先级使用临时任务默认值。</small>
          <RepairWarning repair={pinned.repair} />
          {changed && <p role="alert">{showText('repair_changed')}</p>}
        </>
      )}
      <label>
        运行目录
        <select name="folder_id" disabled={!!pinned || !hasFolder || !!folders.error} value={folder}>
          {Object.entries(folders.data ?? {}).map(([id, name]) => (
            <option key={id} value={id}>
              {name}
            </option>
          ))}
        </select>
      </label>
      {folders.error && <p role="alert">{folders.error.message}</p>}
      {!folders.error && !hasFolder && (
        <small role="status">{folders.data ? '没有可用的运行目录' : '正在核对运行目录…'}</small>
      )}
      <div className="fields">
        <DateControl title="业务日期" name="as_of_date" value={pinned?.key.as_of_date} required />
        <label>
          初始状态
          <select name="initial_state">
            <option>Initialized</option>
            <option>Paused</option>
          </select>
        </label>
      </div>
      {args.map((arg, i) => (
        <div className="arg" key={i}>
          <label>
            {i ? '参数 ' + i : '可执行文件'}
            <input
              placeholder={i ? '一项参数，保留空格' : '程序名称或完整路径'}
              required={!i}
              value={arg}
              onChange={(e) => setArgs(args.map((a, j) => (j === i ? e.target.value : a)))}
            />
          </label>
          {i > 0 && (
            <button type="button" aria-label={'移除参数 ' + i} onClick={() => setArgs(args.filter((_, j) => j !== i))}>
              <Trash2 size={17} />
            </button>
          )}
        </div>
      ))}
      <button type="button" className="textButton" onClick={() => setArgs([...args, ''])}>
        <Plus size={16} />
        添加参数
      </button>
      <div className="fields">
        <label>
          Worker 标签
          <input name="tags" defaultValue={definition?.tags?.join(',')} placeholder="多个标签以英文逗号分隔" />
        </label>
        <label>
          期待退出码
          <input
            name="expected_exit_codes"
            defaultValue={JSON.stringify(definition?.expected_exit_codes ?? undefined)}
            placeholder="[0, 2] 或留空"
          />
        </label>
      </div>
      <small>期待退出码留空时，时限内正常退出均算成功。</small>
      <details>
        <summary>时间、依赖和执行限制</summary>
        <div className="fields">
          {Object.entries({
            not_before: '最早启动（本地）',
            deadline: '启动截止（本地）',
            priority: '优先级',
            timeout: '超时（秒）',
            retries: '自动重试次数',
            retry_delay: '重试间隔（秒）',
            cwd: '工作目录',
          }).map(([k, name], i) =>
            i < 2 ? (
              <DateControl time title={name} name={k} key={k} />
            ) : (
              <label key={k}>
                {name}
                <input
                  name={k}
                  defaultValue={k === 'timeout' ? (pinned?.repair_timeout ?? undefined) : undefined}
                  step={k === 'timeout' ? 'any' : undefined}
                  type={i < 6 ? 'number' : 'text'}
                  min={k === 'priority' ? 1000 : i > 2 && i < 6 ? 0 : undefined}
                  max={k === 'priority' ? 8000 : undefined}
                  placeholder={k === 'priority' ? '默认 2000 · 1000–8000' : undefined}
                />
              </label>
            ),
          )}
        </div>
        <label>
          依赖条件（JSON）
          <textarea name="depends" placeholder='{"task_instance_id":"quotes","as_of_date":"2026-02-06"}' />
        </label>
        <label>
          环境变量（JSON，预览隐藏值）
          <textarea name="env" autoComplete="off" placeholder='{"REGION":"APAC"}' />
        </label>
      </details>
      {issue && <p role="alert">{issue}</p>}
      <button className="primary" disabled={busy || changed || !hasFolder || !!folders.error}>
        预览命令
        <ArrowRight size={16} />
      </button>
    </form>
  )
}

function PreviewPanel({ id }: { id: string }) {
  const path = 'temporary-tasks/previews/' + encodeURIComponent(id)
  const session = useContext(SessionContext),
    client = useQueryClient()
  const view = useSnapshot<DeskReceipt>(path, undefined, 2000)
  const [sending, setSending] = useState(false),
    [blocked, setBlocked] = useState(false),
    [error, setError] = useState('')
  const r = view.data
  useEffect(() => {
    const channel = typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel('seedrail.' + session.channel) : null
    function refreshView() {
      setBlocked(true)
      void client.invalidateQueries({ queryKey: [path] })
    }
    if (channel)
      channel.onmessage = (e) => {
        if (e.data === 'preview') refreshView()
      }
    window.addEventListener('online', refreshView)
    document.addEventListener('visibilitychange', refreshView)
    return () => {
      channel?.close()
      window.removeEventListener('online', refreshView)
      document.removeEventListener('visibilitychange', refreshView)
    }
  }, [client, path, session.channel])
  useEffect(() => {
    if (!view.isFetching && !view.error) setBlocked(false)
  }, [view.dataUpdatedAt, view.isFetching])
  async function confirmPreview() {
    setSending(true)
    setBlocked(true)
    setError('')
    notifyTabs('preview', session.channel)
    try {
      await sendRequest(path + '/confirm', session, {})
    } catch (e) {
      setError((e as Error).message)
    } finally {
      notifyTabs('preview', session.channel)
      await view.refetch()
      setSending(false)
    }
  }
  return (
    <section className="card taskForm">
      <h2>
        <FileCheck2 /> {r && r.status !== 'preview' ? '提交记录' : '核对命令与参数'}
      </h2>
      {(error || view.error) && <p role="alert">{error || view.error?.message}</p>}
      {r?.status === 'preview' && !view.error && (
        <>
          <p>核对原命令后再确认。提交后无法从历史中取回完整命令。</p>
          {r.repair && <RepairWarning repair={r.repair} />}
          <p>派发优先级　{String(r.definition?.priority ?? 2000)}</p>
          <pre>{JSON.stringify(r.definition, null, 2)}</pre>
          <button className="primary" disabled={sending || blocked || view.isFetching} onClick={confirmPreview}>
            确认提交
          </button>
        </>
      )}
      {r && r.status !== 'preview' && (
        <>
          <p role="status">
            {showText(r.status)}　{r.key?.task_instance_id}
          </p>
          {r.key && canAccess(session, 'view') && (
            <button className="primary" onClick={() => openTask(r.key, r.source, {}, r.execution_id)}>
              查看任务实例
            </button>
          )}
          <ReceiptDetail id={r.request_id} />
        </>
      )}
      <button onClick={() => changeView({ page: 'new' })}>{r?.status === 'preview' ? '重新填写' : '另建任务'}</button>
    </section>
  )
}
