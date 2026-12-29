import React, { useLayoutEffect } from 'react'
import { changeView } from './desk_client'
import { type DeskAccess, verifyAccess } from './desk_access'
import './access_notice.css'

export function AccessNotice({ access, page }: { access?: DeskAccess; page: string }) {
  const offline = access?.snapshot().offline
  const refused = access?.snapshot().refused[page]
  useLayoutEffect(() => {
    if (access) access.page = page
  }, [access, page])
  useLayoutEffect(() => {
    if (!offline) return
    // A modal above the banner would trap focus on an obsolete confirmation.
    document.querySelectorAll<HTMLDialogElement>('dialog[open]:not(.switchDialog)').forEach((dialog) => {
      dialog.dispatchEvent(new Event('cancel'))
      dialog.close?.()
    })
  }, [offline])
  if (offline)
    return (
      <aside className="accessNotice" role="alert">
        <span>
          <strong>暂时无法核实连接，已暂停写入。</strong>
          上次收到服务响应 {new Date(offline).toLocaleString('zh-CN', { hour12: false })}。画面可能已过期。
        </span>
        <button type="button" onClick={verifyAccess}>
          重新核对并刷新
        </button>
      </aside>
    )
  if (!refused) {
    if (access?.snapshot().recheck)
      return (
        <aside className="accessNotice" role="alert">
          <strong>权限变化前有请求可能已受理，请先到“我的请求”核对，避免重复提交。</strong>
          {page === 'requests' ? (
            <button type="button" onClick={() => access.acknowledgeCheck()}>
              我已核对
            </button>
          ) : (
            <button type="button" onClick={() => changeView({ page: 'requests' })}>
              查看我的请求
            </button>
          )}
        </aside>
      )
    const pending = access?.snapshot().uncertain
    if (!pending?.length) return null
    return (
      <aside className="accessNotice">
        <strong>原请求的结果尚未核实，请先查回执，避免重复提交。</strong>
        {pending.map(({ id, kind }) => (
          <button type="button" key={id} onClick={() => changeView({ page: 'requests', request: id, kind })}>
            核对原请求 {id.slice(0, 12)}
          </button>
        ))}
      </aside>
    )
  }
  return (
    <aside className="accessNotice" role="alert">
      <span>
        <strong>{refused.message}</strong>
        {refused.changed
          ? '已清除原运行库的选择和确认。'
          : refused.resource
            ? '已停止读取被拒绝的内容。仍可从列表查看其他任务。'
            : '已移除该视图的内容并停止刷新。其他页面仍可使用。'}
      </span>
      <button type="button" onClick={verifyAccess}>
        {refused.changed ? '重新读取列表' : '重新核对权限'}
      </button>
    </aside>
  )
}
