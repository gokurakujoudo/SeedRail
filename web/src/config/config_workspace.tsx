import React from 'react'
import { GitBranch, FileCode2, Plus, GitCommitHorizontal, History } from 'lucide-react'
import { PreviewReport, HistoryRows } from './config_client'
import { EditorMode, SourceEditor } from './source_editor'
import { PreviewPanel } from './preview_panel'
import { useConfigDesk } from './use_config_desk'
import './config_styles.css'

export function ConfigWorkspace() {
  const {
    draft,
    revision,
    mode,
    editable,
    update: applyText,
    report,
    current,
    selectFile,
    switchVersion,
    callConfig,
    options,
    stale,
    against,
    request,
    openDraft,
    catalog,
    dirty,
    changed,
    filename,
    setFilename,
    compareVersion,
    message,
    setMessage,
    showNotice: notice,
    busy,
    error,
    performAction,
    forkDraft,
    saveDraft,
    editPath,
    confirmCommit,
    files,
    path,
    comparison,
    setMode,
    history,
    setHistory,
    setReport,
    browseVersion,
    content,
  } = useConfigDesk()
  return (
    <section className="configDesk">
      {error && (
        <p role="alert" className="notice">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="notice">
          {notice}
        </p>
      )}
      {stale && <p role="alert">主线或草稿已更新，当前内容仍保留。请核对差异后重新打开。</p>}
      <div className="configLine">
        <GitBranch size={18} />
        <label>生产主线　main · {catalog?.base.slice(0, 8)}</label>
        <select
          aria-label="选择版本"
          disabled={busy}
          value={draft || revision.parent}
          onChange={(e) => {
            const value = e.target.value
            switchVersion(() => (value.length === 32 ? openDraft(value) : browseVersion(value)))
          }}
        >
          {options.map(([name, hash]) => (
            <option key={name} value={hash}>
              {name} · {hash.slice(0, 8)}
            </option>
          ))}
          {catalog?.drafts.map((d) => (
            <option key={d.id} value={d.id}>
              我的草稿 · {d.id.slice(0, 8)} · r{d.revision}
            </option>
          ))}
          {!draft && !options.some(([, hash]) => hash === revision.parent) && (
            <option value={revision.parent}>历史版本 · {revision.parent.slice(0, 8)}</option>
          )}
        </select>
        {editable && (
          <button disabled={busy || !revision.parent} onClick={() => switchVersion(forkDraft)}>
            <Plus size={15} />
            从此提交另开支线
          </button>
        )}
        {draft && (
          <>
            {stale && (
              <button disabled={busy} onClick={() => performAction(() => compareVersion('latest'))}>
                对比最新草稿
              </button>
            )}
            <button disabled={busy} onClick={() => switchVersion(() => openDraft(draft))}>
              重新打开
            </button>
          </>
        )}
      </div>
      <div className="configGrid">
        <aside className="card">
          <h3>配置文件</h3>
          {Object.keys(files)
            .sort()
            .map((name) => (
              <button key={name} aria-pressed={path === name} onClick={() => selectFile(name)}>
                <FileCode2 size={16} />
                {name}
                {changed.includes(name) ? ' ●' : ''}
              </button>
            ))}
          {draft && (
            <>
              <label>
                相对路径
                <input value={filename} onChange={(e) => setFilename(e.target.value)} />
              </label>
              <div className="buttons">
                <button disabled={busy} onClick={() => editPath(true)}>
                  新增
                </button>
                <button disabled={busy || !path} onClick={() => editPath(false)}>
                  重命名
                </button>
              </div>
            </>
          )}
          <p>仅填写非敏感连接名。密码由业务程序在 Worker 本机获取。</p>
        </aside>
        <section className="card configCode">
          <div className="configLine">
            <strong>{path || '暂无模板'}</strong>
            {(['编辑', '统一', '并排'] as EditorMode[]).map((m) => (
              <button key={m} aria-pressed={m === mode} onClick={() => setMode(m)}>
                {m === '编辑' && !draft ? '源码' : m}
              </button>
            ))}
            <button
              disabled={busy || !(path in revision.original)}
              onClick={() =>
                performAction(async () => {
                  setHistory(await callConfig<HistoryRows>('history', { commit: revision.parent, path }))
                  setMode('追溯')
                })
              }
            >
              <History size={15} />
              逐行追溯
            </button>
          </div>
          <div className="configLine">
            <select
              aria-label="对比基线"
              value={against}
              onChange={(e) => void performAction(() => compareVersion(e.target.value))}
            >
              <option value="">对比当前已提交版本</option>
              {against === 'latest' ? (
                <option value="latest">最新草稿</option>
              ) : (
                against &&
                !options.some(([, hash]) => hash === against) && (
                  <option value={against}>历史版本 · {against.slice(0, 8)}</option>
                )
              )}
              {options.map(([name, id]) => (
                <option value={id} key={name}>
                  {name} · {id.slice(0, 8)}
                </option>
              ))}
            </select>
            <small>
              {draft ? '草稿 r' + revision.revision : '只读'} · {dirty ? '有未保存修改' : '已同步'}
            </small>
          </div>
          {mode === '追溯' &&
            history?.history.map((line) => (
              <div className="configLine" key={line}>
                <button onClick={() => switchVersion(() => browseVersion(line.split('\t')[0]))}>{line}</button>
                <button onClick={() => performAction(() => compareVersion(line.split('\t')[0]))}>与此版本对比</button>
              </div>
            ))}
          {path && (
            <SourceEditor
              key={revision.parent + path + revision.revision}
              mode={mode}
              history={history}
              value={content[path]}
              original={comparison[path] || ''}
              editable={!!draft && !busy}
              update={applyText}
            />
          )}
          <div className="configLine">
            {draft && (
              <>
                {path.startsWith('groups/') && (
                  <button
                    disabled={busy}
                    onClick={() => {
                      const text = files[path]
                      applyText(
                        /^enabled\s*:/m.test(text)
                          ? text.replace(/^enabled\s*:.*$/m, 'enabled: False')
                          : text + '\nenabled: False\n',
                      )
                      setMode('统一')
                    }}
                  >
                    停用组
                  </button>
                )}
                <button
                  disabled={busy || !!request}
                  onClick={() => {
                    if (confirm('放弃整份草稿中未提交的修改？')) void performAction(() => saveDraft('discard'))
                  }}
                >
                  放弃修改
                </button>
                <button disabled={!dirty || busy || !!request} onClick={() => performAction(() => saveDraft('save'))}>
                  保存草稿
                </button>
              </>
            )}
            <button
              className="primary"
              disabled={busy || dirty || stale || !path}
              onClick={() => performAction(async () => setReport(await callConfig<PreviewReport>('check', current)))}
            >
              检查并预览
            </button>
          </div>
        </section>
      </div>
      {report && (
        <PreviewPanel
          report={report}
          busy={busy}
          simulateGroup={(path, day, parameters) =>
            void performAction(async () => {
              setReport(await callConfig<PreviewReport>('preview', { ...current, path, day, parameters }))
            })
          }
        />
      )}
      {draft && (
        <div className="card configLine">
          <GitCommitHorizontal size={19} />
          <span>{changed.join('、') || '尚无改动'}</span>
          <input
            aria-label="提交说明"
            placeholder="说明本次业务调整"
            value={message}
            onChange={(e) => setMessage(e.target.value)}
          />
          {request ? (
            <button disabled={busy} onClick={() => performAction(() => confirmCommit(request, true))}>
              核对回执
            </button>
          ) : (
            <button
              className="primary"
              disabled={busy || dirty || stale || !report || !!report.missing.length || !message.trim() || !changed.length}
              onClick={() => performAction(() => confirmCommit(crypto.randomUUID(), false))}
            >
              提交到临时支线
            </button>
          )}
        </div>
      )}
    </section>
  )
}
