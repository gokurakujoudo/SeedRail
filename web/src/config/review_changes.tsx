import React, { useState } from 'react'
import { Plus, Pencil } from 'lucide-react'
import { showTime } from '../desk_client'
import { type ReviewAction, type ReviewRound, type ReviewEvent } from './review_models'
import { LineComparison, type LineSide } from './line_comparison'

type LineSelection = { side: LineSide; start: number; end: number; edit?: ReviewEvent }
function describeRange(side: LineSide, start: number, end: number) {
  return (
    (side === 'before' ? 'main' : '支线') +
    ' · L' +
    Math.min(start, end) +
    (start === end ? '' : '–L' + Math.max(start, end))
  )
}

export function ReviewChanges({
  round,
  original,
  canWrite,
  principal,
  act,
  latest,
}: {
  round: ReviewRound
  original: string
  canWrite: boolean
  principal: string
  act: ReviewAction
  latest: boolean
}) {
  const [selection, setRange] = useState<LineSelection>()
  const [message, setMessage] = useState('')
  const [dragging, setDragging] = useState(false)
  const notes = new Map<number, ReviewEvent>()
  if (!latest)
    for (const e of round.events) {
      if (e.action === 'comment') notes.set(e.id, e)
      if (e.action === 'edit_comment') notes.set(e.data.comment_id!, e)
    }
  const threads = new Map<string, ReviewEvent[]>()
  for (const note of notes.values()) {
    const key = note.data.side + ':' + (note.data.end_line || note.data.line)
    threads.set(key, [...(threads.get(key) ?? []), note])
  }
  const first = selection && Math.min(selection.start, selection.end)
  const last = selection && Math.max(selection.start, selection.end)
  function chooseLine(side: LineSide, n: number, extend = false) {
    if (extend && selection?.side === side && !selection.edit) setRange({ ...selection, end: n })
    else if (!message.trim() || confirm('放弃正在编辑的评论？')) {
      setMessage('')
      setRange({ side, start: n, end: n })
    }
  }
  function renderGutter(side: LineSide, n: number) {
    const label = (side === 'before' ? 'main' : '支线') + '第 ' + n + ' 行添加评论'
    return canWrite ? (
      <button
        className="commentHandle"
        aria-label={label}
        title="点击添加评论，拖动或按 Shift 选择多行"
        onMouseDown={(e) => {
          if (e.button === 0) {
            setDragging(true)
            chooseLine(side, n, e.shiftKey)
          }
        }}
        onMouseEnter={(e) => {
          if (dragging && e.buttons === 1 && selection?.side === side) chooseLine(side, n, true)
        }}
        onClick={(e) => {
          setDragging(false)
          if (!e.detail) chooseLine(side, n, e.shiftKey)
        }}
      >
        <Plus size={14} />
        {n}
      </button>
    ) : (
      <span className="lineIndex">{n}</span>
    )
  }
  function renderThread(side: LineSide, n: number) {
    const group = threads.get(side + ':' + n)
    const draft = selection?.side === side && last === n && canWrite && !dragging ? selection : undefined
    if (!draft && !group) return null
    const edit = draft?.edit
    function clearDraft() {
      setRange(undefined)
      setMessage('')
    }
    return (
      <div className="threadLane" data-side={side}>
        {group?.map((note) => (
          <article key={note.id}>
            <div className="prBar">
              <b>{note.actor}</b>
              <small>
                {describeRange(side, note.data.line!, n)} · {showTime(note.created)} {note.data.comment_id && '已编辑'}
              </small>
              {canWrite && note.actor === principal && (
                <button
                  className="quiet"
                  aria-label="编辑评论"
                  onClick={() => {
                    setRange({ side, start: note.data.line!, end: n, edit: note })
                    setMessage(note.data.message!)
                  }}
                >
                  <Pencil size={14} />
                </button>
              )}
            </div>
            <div className="noteText">{note.data.message}</div>
          </article>
        ))}
        {draft && (
          <section>
            <div className="prBar">
              <b>{describeRange(side, draft.start, draft.end)}</b>
              <small>Shift 或拖动行号可多选</small>
            </div>
            <textarea
              autoFocus
              aria-label="行评论"
              maxLength={3000}
              placeholder="写下对所选代码的意见…"
              value={message}
              onChange={(e) => setMessage(e.target.value)}
            />
            <div className="prBar">
              <button
                className="primary"
                disabled={!message.trim()}
                onClick={() =>
                  edit
                    ? act(
                        'edit_comment',
                        {
                          comment_id: edit.data.comment_id || edit.id,
                          previous_edit: edit.data.comment_id ? edit.id : 0,
                          message,
                        },
                        clearDraft,
                      )
                    : act('comment', { side, line: first, end_line: last, message }, clearDraft)
                }
              >
                {edit ? '保存修改' : '发表评论'}
              </button>
              <button onClick={clearDraft}>取消</button>
            </div>
          </section>
        )}
      </div>
    )
  }
  return (
    <div
      className="diffScroll"
      onMouseLeave={() => setDragging(false)}
      onMouseUp={() => {
        setDragging(false)
      }}
    >
      <LineComparison
        original={original}
        source={round.source}
        gutter={renderGutter}
        thread={renderThread}
        selected={(side, n) => selection?.side === side && n >= first! && n <= last!}
      />
    </div>
  )
}
