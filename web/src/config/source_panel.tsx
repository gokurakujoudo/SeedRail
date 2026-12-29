import React, { useRef, useState } from 'react'
import { Eye, PencilLine, Trash2 } from 'lucide-react'
import { showVersion, getReference, showAuthor } from './config_client'
import { EditorActions, FormatResult, SourceEditor } from './source_editor'
import { PreviewPanel } from './preview_panel'
import type { ConfigDesk } from './use_config_desk'
import { showTime } from '../desk_client'
import { useReferences } from './use_references'

export function SourcePanel({ desk: d }: { desk: ConfigDesk }) {
  const row = d.opened!
  const references = useReferences(d)
  const disabledGroup = /^enabled\s*:\s*False\s*(?:#.*)?$/m.test(d.text)
  const [load, setLoad] = useState('')
  const actions = useRef<EditorActions>(null)
  const [formatting, setFormatting] = useState(false)
  const [feedback, setFeedback] = useState('')
  async function formatDraft() {
    setFormatting(true)
    try {
      const notice = await actions.current?.formatSource((source) =>
        d.callConfig<FormatResult>('format', { ...getReference(row), source }),
      )
      setFeedback(notice ?? '')
    } catch (error) {
      setFeedback((error as Error).message)
    } finally {
      setFormatting(false)
    }
  }
  const options = d.rows.map((version) => (
    <option key={version.version} value={version.version}>
      {showVersion(version)}
    </option>
  ))
  return (
    <>
      <section className="card configCode">
        <div className="configLine">
          <b className={d.mine ? 'modeLabel writing' : 'modeLabel'}>
            {d.mine ? (
              <>
                <PencilLine size={16} />
                编辑模式
              </>
            ) : (
              <>
                <Eye size={16} />
                只读模式
              </>
            )}
          </b>
          <select
            aria-label="当前版本"
            value={row.version}
            disabled={d.busy}
            onChange={(e) => {
              const version = d.rows.find((v) => v.version === e.target.value)!
              if (d.leaveEditor()) void d.runAction(async () => d.openVersion(d.template, await d.readVersion(version)))
            }}
          >
            {!d.selected && <option value={row.version}>{showVersion(row)}（已删除）</option>}
            {options}
          </select>
          <small>
            {showAuthor(row)} · {showTime(row.updated)}
          </small>
          {row.version === d.file?.head && (
            <span className="badge" data-state={d.file.active ? 'Success' : ''}>
              {d.file.active ? '已激活' : '未激活'}
            </span>
          )}
          {d.mine && (
            <>
              <small className={d.dirty || d.stale ? 'unsaved' : ''}>
                {d.dirty ? '有未保存修改' : d.stale ? '本页副本已过期' : '已保存'}
              </small>
              {feedback && (
                <span className="formatNotice" role="status">
                  {feedback}
                </span>
              )}
              <button
                disabled={d.busy || d.stale || formatting}
                onClick={formatDraft}
                title="由本机解析 LCL，仅调整编辑区内容，按 Ctrl+Z 撤销"
              >
                {formatting ? '格式化中…' : '格式化'}
              </button>
              <button disabled={d.busy || !d.dirty} onClick={() => d.leaveEditor() && d.openVersion(d.template, row)}>
                放弃修改
              </button>
              <button
                className="primary"
                disabled={d.busy || !d.dirty || d.stale}
                onClick={() =>
                  d.runAction(() =>
                    d.saveVersion('save', d.template, { ...getReference(row), source: d.text, note: d.note }),
                  )
                }
              >
                覆盖保存
              </button>
            </>
          )}
          {references.controls}
          <button disabled={d.busy || d.dirty || d.stale} onClick={() => d.runAction(() => d.simulateGroup())}>
            检查并预览
          </button>
        </div>
        <SourceEditor
          key={d.generation}
          actions={actions}
          navigation={references.navigation}
          initialLine={d.initialLine}
          value={d.text}
          original=""
          mode="编辑"
          editable={d.mine && !d.busy}
          update={d.editText}
        />
        {d.mine ? (
          <div className="configLine">
            <input
              aria-label="支线说明"
              value={d.note}
              maxLength={300}
              placeholder="支线说明（可选）"
              disabled={d.busy}
              onChange={(e) => d.setNote(e.target.value)}
            />
            <select aria-label="载入版本" value={load} onChange={(e) => setLoad(e.target.value)}>
              <option value="">选择要载入的版本</option>
              {options}
            </select>
            <button
              disabled={d.busy || !d.rows.some((version) => version.version === load)}
              onClick={() => d.leaveEditor() && d.runAction(() => d.loadVersion(load))}
            >
              载入编辑区
            </button>
            <button
              disabled={d.busy}
              onClick={() => {
                d.editText(
                  /^enabled\s*:/m.test(d.text)
                    ? d.text.replace(/^enabled\s*:.*$/m, disabledGroup ? 'enabled: True' : 'enabled: False')
                    : d.text + '\nenabled: False\n',
                )
                d.setGeneration((n) => n + 1)
              }}
            >
              {disabledGroup ? '启用组' : '停用组'}
            </button>
            <button
              disabled={d.busy || d.stale}
              className="dangerAction"
              onClick={() => {
                if (
                  confirm(
                    '删除「' +
                      d.template +
                      ' / ' +
                      row.branch +
                      '」及未保存内容？' +
                      (d.linkedReview
                        ? '同时关闭 PR #' + d.linkedReview.pr + ' 第 ' + d.linkedReview.revision + ' 轮，保留评审记录。'
                        : '其他支线不会受影响。'),
                  )
                )
                  void d.runAction(d.deleteBranch)
              }}
            >
              <Trash2 size={15} />
              删除支线
            </button>
          </div>
        ) : (
          <p className="readNote">{row.note || '此版本只读。'}</p>
        )}
      </section>
      {d.report && !d.stale && (
        <PreviewPanel
          busy={d.busy}
          report={d.report}
          simulateGroup={(day, parameters, expressions) =>
            void d.runAction(() => d.simulateGroup(day, parameters, expressions))
          }
        />
      )}
      <small>
        Ctrl + 单击 / F12 跳到定义　Alt + ← / → 后退和前进　Shift + F12
        查下游　·　支线保存后配置用户可查看，请只填写非敏感连接名。
      </small>
    </>
  )
}
