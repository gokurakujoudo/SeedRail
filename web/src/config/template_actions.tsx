import React, { useEffect, useRef, useState } from 'react'
import { FilePlus2, GitBranch, Upload, Copy } from 'lucide-react'
import type { ConfigDesk } from './use_config_desk'

export function TemplateActions({ desk: d }: { desk: ConfigDesk }) {
  const [form, setForm] = useState('')
  const [error, setError] = useState('')
  const [name, setName] = useState('')
  const [official, setOfficial] = useState('')
  const [file, setFile] = useState<File>()
  const [branch, setBranch] = useState('')
  const [folder, setFolder] = useState('')
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    if (form) dialog.current!.showModal()
  }, [form])

  const importing = form === '导入正式版本'
  const copying = form === '另存为新支线'
  const existing = d.catalog.templates.includes(name)
  const duplicate = form === '新建模板' && existing

  function openForm(action: string) {
    setError('')
    setName(d.template)
    setForm(action)
    setFile(undefined)
    setBranch('')
    setOfficial('')
    setFolder(d.file?.folder_id ?? d.folder?.folder_id ?? '')
  }
  async function submitForm() {
    const destination = existing ? {} : { folder_id: folder }
    const head = d.rows.find((row) => row.version === d.file?.head)
    if (importing) {
      const source = new TextDecoder('utf-8', { fatal: true }).decode(await file!.arrayBuffer())
      await d.saveVersion('import', name, { ...destination, official: Number(official), source })
    } else if (copying) {
      await d.saveVersion('save_as', name, { branch, source: d.text, note: d.note })
    } else if (head) {
      await d.saveVersion('save_as', name, { branch, version: head.version, stamp: head.stamp })
    } else {
      const source = '__LCL_VERSION__: 1\ntask_group_template_id: ' + JSON.stringify(name) + '\n'
      await d.saveVersion('save_as', name, { ...destination, branch, source })
    }
    setForm('')
  }
  return (
    <>
      {d.admin && (
        <button disabled={d.busy} onClick={() => openForm('导入正式版本')}>
          <Upload size={16} />
          导入正式版本
        </button>
      )}
      {d.editor &&
        (d.page === 'files' ? (
          <button className="primary" disabled={d.busy} onClick={() => openForm('新建模板')}>
            <FilePlus2 size={16} />
            新建模板
          </button>
        ) : (
          <>
            <button disabled={d.busy} onClick={() => openForm('从 main 新建支线')}>
              <GitBranch size={16} />从 main 新建支线
            </button>
            {d.opened && (
              <button disabled={d.busy} className={d.mine ? '' : 'primary'} onClick={() => openForm('另存为新支线')}>
                <Copy size={16} />
                另存为新支线
              </button>
            )}
          </>
        ))}
      {form && (
        <dialog ref={dialog} onCancel={() => setForm('')} aria-label={form}>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              if (copying || d.leaveEditor()) void d.runAction(submitForm, setError)
            }}
          >
            <h2>{form}</h2>
            {form === '新建模板' || importing ? (
              <label>
                模板 ID
                <input required maxLength={128} value={name} onChange={(e) => setName(e.target.value)} />
              </label>
            ) : (
              <p>{name}.lclcfg</p>
            )}
            {importing ? (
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
                <small>仅供查看和比较，不激活导入版本。</small>
              </>
            ) : (
              <label>
                新支线名
                <input required maxLength={100} value={branch} onChange={(e) => setBranch(e.target.value)} />
              </label>
            )}
            {duplicate && <small>模板已存在，请从该模板新建支线。</small>}
            {error && <p role="alert">{error}</p>}
            <div className="buttons">
              <button className="primary" disabled={d.busy || duplicate}>
                确认{form}
              </button>
              <button type="button" disabled={d.busy} onClick={() => setForm('')}>
                取消
              </button>
            </div>
          </form>
        </dialog>
      )}
    </>
  )
}
