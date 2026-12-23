import React, { useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { showVersion, getReference } from './config_client'
import { SourceEditor } from './source_editor'
import { PreviewPanel } from './preview_panel'
import { useConfigDesk, ConfigDesk } from './use_config_desk'
import { VersionTools } from './version_tools'
import { VersionShelf } from './version_shelf'
import './config_styles.css'

function EditPanel({ desk: d }: { desk: ConfigDesk }) {
  const row = d.opened!
  const diff = d.mode !== '编辑' ? d.comparison : undefined
  return (
    <section className="card configCode">
      <div className="configLine">
        <strong>{showVersion(row)}</strong>
        <small>
          {row.owner} · {new Date(row.updated).toLocaleString()} · {d.dirty ? '有未保存修改' : d.mine ? '已保存' : '只读'}
        </small>
        {d.mine && (
          <button
            disabled={d.busy}
            className="dangerAction"
            onClick={() => {
              if (confirm('删除「' + row.branch + '」及未保存内容？其他支线不会受影响。')) void d.runAction(d.deleteBranch)
            }}
          >
            <Trash2 size={15} />
            删除支线
          </button>
        )}
      </div>
      <VersionTools desk={d} />
      {diff && (
        <div className="configLine">
          <strong>{diff.title}</strong>
          <button onClick={() => d.setMode('统一')} aria-pressed={d.mode === '统一'}>
            统一
          </button>
          <button onClick={() => d.setMode('并排')} aria-pressed={d.mode === '并排'}>
            并排
          </button>
          <button onClick={() => d.setMode('编辑')}>返回源码</button>
        </div>
      )}
      <SourceEditor
        key={d.generation}
        value={diff?.after ?? d.text}
        original={diff?.before ?? ''}
        mode={d.mode}
        editable={d.mine && !d.busy}
        update={d.editText}
      />
      <div className="configLine">
        {d.mine ? (
          <>
            <input
              aria-label="支线说明"
              value={d.note}
              maxLength={300}
              placeholder="支线说明（可选）"
              disabled={d.busy || !!diff}
              onChange={(e) => d.setNote(e.target.value)}
            />
            <button
              disabled={d.busy || !!diff}
              onClick={() => {
                d.editText(
                  /^enabled\s*:/m.test(d.text)
                    ? d.text.replace(/^enabled\s*:.*$/m, 'enabled: False')
                    : d.text + '\nenabled: False\n',
                )
                d.setGeneration((n) => n + 1)
              }}
            >
              停用组
            </button>
            <button disabled={d.busy || !d.dirty} onClick={() => d.leaveEditor() && d.openVersion(d.template, row)}>
              放弃修改
            </button>
            <button
              className="primary"
              disabled={d.busy || !d.dirty || d.stale || !!diff}
              onClick={() =>
                d.runAction(() => d.saveVersion('save', d.template, { ...getReference(row), source: d.text, note: d.note }))
              }
            >
              覆盖保存
            </button>
          </>
        ) : (
          <span>{row.note}</span>
        )}
        <button disabled={d.busy || d.dirty || d.stale || !!diff} onClick={() => d.runAction(() => d.simulateGroup())}>
          检查并预览
        </button>
      </div>
    </section>
  )
}

export function ConfigWorkspace() {
  const d = useConfigDesk()
  const [name, setName] = useState('')
  const [branch, setBranch] = useState('')
  const [form, setForm] = useState('')
  const [official, setOfficial] = useState('')
  const [file, setFile] = useState<File>()
  function openForm(action: string) {
    setName(action === '新建模板' ? '' : d.template)
    setBranch('')
    setForm(action)
    setFile(undefined)
    setOfficial('')
  }
  async function submitForm() {
    const importing = form === '导入正式版本'
    const copying = form === '另存为新支线'
    const source = importing
      ? new TextDecoder('utf-8', { fatal: true }).decode(await file!.arrayBuffer())
      : copying
        ? d.text
        : '__LCL_VERSION__: 1\ntask_group_template_id: ' + JSON.stringify(name) + '\n'
    await d.saveVersion(
      importing ? 'import' : 'save_as',
      name,
      importing ? { official: Number(official), source } : { branch, source, note: copying ? d.note : '' },
    )
    setForm('')
  }
  return (
    <section className="configDesk">
      {d.error && (
        <p role="alert" className="notice">
          {d.error}
        </p>
      )}
      {d.notice && (
        <p role="status" className="notice">
          {d.notice}
        </p>
      )}
      <div className="configLine">
        <strong>任务组模板</strong>
        <select
          aria-label="任务组模板"
          disabled={d.busy || !!form}
          value={d.template}
          onChange={(e) => {
            const group = e.target.value
            if (d.leaveEditor()) void d.runAction(() => d.selectGroup(group))
          }}
        >
          {!d.template && <option value="">选择模板</option>}
          {d.catalog.templates.map((t) => (
            <option key={t} value={t}>
              {t}.lclcfg
            </option>
          ))}
        </select>
        {d.editor && (
          <>
            <button disabled={d.busy} onClick={() => openForm('新建模板')}>
              <Plus size={16} />
              新建模板
            </button>
            {d.template && (
              <button disabled={d.busy} onClick={() => openForm('从 main 新建支线')}>
                从 main 新建支线
              </button>
            )}
            {d.opened && (
              <button className="primary" disabled={d.busy || d.mode !== '编辑'} onClick={() => openForm('另存为新支线')}>
                另存为新支线
              </button>
            )}
          </>
        )}
        {d.admin && (
          <button disabled={d.busy} onClick={() => openForm('导入正式版本')}>
            导入正式版本
          </button>
        )}
      </div>
      {form && (
        <form
          className="card configLine"
          onSubmit={(e) => {
            e.preventDefault()
            if (form === '另存为新支线' || d.leaveEditor()) void d.runAction(submitForm)
          }}
        >
          <strong>{form}</strong>
          {(form === '新建模板' || form === '导入正式版本') && (
            <label>
              模板 ID
              <input required maxLength={128} value={name} onChange={(e) => setName(e.target.value)} />
            </label>
          )}
          {form === '导入正式版本' ? (
            <>
              <label>
                正式版本号
                <input
                  required
                  type="number"
                  min={1}
                  max={2147483647}
                  value={official}
                  onChange={(e) => setOfficial(e.target.value)}
                />
              </label>
              <label>
                正式版本文件
                <input type="file" accept=".lclcfg" required onChange={(e) => setFile(e.target.files![0])} />
              </label>
              <small>仅供查看和比较，不推进 main。</small>
            </>
          ) : (
            <label>
              新支线名
              <input required maxLength={100} value={branch} onChange={(e) => setBranch(e.target.value)} />
            </label>
          )}
          {form === '新建模板' && d.catalog.templates.includes(name) && <small>模板已存在，请从该模板新建支线。</small>}
          <button className="primary" disabled={d.busy || (form === '新建模板' && d.catalog.templates.includes(name))}>
            确认{form}
          </button>
          <button type="button" onClick={() => setForm('')}>
            取消
          </button>
        </form>
      )}
      {d.stale && (
        <div role="alert" className="configLine">
          支线已更新或已删除，已保留本页内容。
          {d.selected && (
            <button disabled={d.busy} onClick={() => d.runAction(() => d.compareVersions(d.selected!.version, ''))}>
              对比最新草稿
            </button>
          )}
        </div>
      )}
      <fieldset className="configGrid" disabled={!!form}>
        <VersionShelf desk={d} />
        {d.opened ? (
          <EditPanel key={d.opened.version} desk={d} />
        ) : (
          <section className="card blankConfig">
            <h2>暂无可查看的版本</h2>
            <p>{d.editor ? '新建任务组模板并为第一条支线命名，或从空 main 开始编辑。' : '请选择已有版本的任务组模板。'}</p>
          </section>
        )}
      </fieldset>
      {d.report && d.mode === '编辑' && !d.stale && (
        <PreviewPanel
          busy={d.busy}
          report={d.report}
          simulateGroup={(day, parameters) => void d.runAction(() => d.simulateGroup(day, parameters))}
        />
      )}
    </section>
  )
}
