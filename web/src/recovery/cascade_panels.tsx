import React from 'react'
import { DateControl } from '../date_control'
import { DateRange } from '../date_range'
import { changeView, type TaskKey } from '../desk_client'

type RangeProps = {
  task: TaskKey
  busy: boolean
  preview: boolean
  adjust: () => void
  inspectPaths: React.FormEventHandler<HTMLFormElement>
}

export function CascadeRange({ task, busy, preview, adjust, inspectPaths }: RangeProps) {
  return (
    <>
      <form onSubmit={inspectPaths}>
        <fieldset disabled={busy || preview}>
          起点业务日
          <DateRange start={task.as_of_date} end={task.as_of_date} startLabel="起点开始日" endLabel="起点结束日" />
          <DateControl title="追踪截止日" name="until" />
          {!preview && <button className="primary">预览影响</button>}
        </fieldset>
        {preview && (
          <button type="button" disabled={busy} onClick={adjust}>
            调整范围
          </button>
        )}
      </form>

      {!preview && <p>起点为日期段内已登记的同名任务。追踪截止日留空将检查所有已登记下游，不会生成缺失的任务。</p>}
    </>
  )
}

type ReceiptProps = { id: string; sent: string; ticket: string; close: () => void }
export function CascadeReceipt({ id, sent, ticket, close }: ReceiptProps) {
  return (
    <section className="notice">
      <p>
        {sent === 'applied'
          ? '已生效，请查看本批次的执行进展。'
          : sent === 'waiting'
            ? '等待原执行停止，全部确认后再生效。'
            : sent === 'refresh'
              ? '目标已变化。请检查中断结果，再重新预览。'
              : '未取得确认，请先核对原请求，避免重复操作。'}
      </p>
      <p>请求 ID　{id}</p>
      {ticket && sent !== 'unknown' && (
        <button
          onClick={() => {
            close()
            changeView({ page: 'overview', tab: 'recoveries', recovery: ticket })
          }}
        >
          总览查看批次
        </button>
      )}
      <button
        onClick={() => {
          close()
          changeView({ page: 'requests', request: id, kind: 'cascade' })
        }}
      >
        查看请求
      </button>
    </section>
  )
}
