import React, { useEffect, useRef, useState } from 'react'
import type { FolderItem, TemplateFile } from './config_client'
import type { ConfigDesk } from './use_config_desk'

export function traceFolders(folders: FolderItem[], id: string) {
  const path = []
  let current = folders.find((folder) => folder.folder_id === id)
  while (current) {
    path.unshift(current)
    const parent = current.parent_id
    current = folders.find((folder) => folder.folder_id === parent)
  }
  return path
}

export type FolderOperation =
  | { title: '新建文件夹'; parent: string }
  | { title: '移动文件夹' | '重命名文件夹'; folder: FolderItem }
  | { title: '移动文件'; file: TemplateFile }

export function FolderTools({
  desk: d,
  action,
  close,
}: {
  desk: ConfigDesk
  action: FolderOperation
  close: () => void
}) {
  const { title } = action
  const initial = 'folder' in action ? action.folder.name : ''
  const [name, setName] = useState(initial)
  const [error, setError] = useState('')
  const [target, setTarget] = useState('')
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    dialog.current!.showModal()
  }, [])
  const choices = [{ id: '', label: '全部模板' }]
  for (const folder of d.catalog.folders) {
    const path = traceFolders(d.catalog.folders, folder.folder_id)
    if ('folder' in action && path.some((part) => part.folder_id === action.folder.folder_id)) continue
    choices.push({ id: folder.folder_id, label: path.map((part) => part.name).join(' / ') })
  }
  const destination =
    'file' in action ? action.file.folder_id : 'folder' in action ? action.folder.parent_id : undefined
  async function submitAction() {
    if ('file' in action) {
      const { template, stamp } = action.file
      await d.organizeFiles('move_file', { template, stamp, folder_id: target }, '已移动 ' + template + '.lclcfg')
    } else if ('folder' in action) {
      const { stamp, folder_id, parent_id } = action.folder
      await d.organizeFiles(
        'update_folder',
        {
          stamp,
          folder_id,
          name,
          parent_id: title === '移动文件夹' ? target : parent_id,
        },
        title === '移动文件夹' ? '已移动文件夹 · ' + name : '文件夹已更名为 ' + name,
      )
    } else {
      await d.organizeFiles('create_folder', { parent_id: action.parent, name }, '已新建文件夹 · ' + name)
    }
    close()
  }
  return (
    <dialog ref={dialog} aria-label={title} onCancel={close}>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          void d.runAction(submitAction, setError)
        }}
      >
        <h2>{title}</h2>
        {title === '移动文件' || title === '移动文件夹' ? (
          <>
            <p>{'file' in action ? action.file.template + '.lclcfg' : name}</p>
            <label>
              目标文件夹
              <select value={target} onChange={(e) => setTarget(e.target.value)}>
                {choices.map((item) => (
                  <option
                    key={item.id}
                    value={item.id}
                    disabled={item.id === destination || !d.permits(item.id, 'approval')}
                  >
                    {item.label}
                  </option>
                ))}
              </select>
            </label>
          </>
        ) : (
          <label>
            文件夹名称
            <input required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
          </label>
        )}
        <small>移动将改变授权范围和审批策略，历史实例保留原目录。</small>
        {title.startsWith('移动') &&
          d.catalog.files
            .filter((file) =>
              'file' in action
                ? file.template === action.file.template
                : 'folder' in action && traceFolders(d.catalog.folders, file.folder_id).includes(action.folder),
            )
            .map((file) => (
              <small key={file.template}>
                {file.template} ·{' '}
                {d.catalog.reviews
                  ?.filter((r) => r.state === 'open' && r.template === file.template)
                  .map((r) => '#' + r.pr)
                  .join('、') || '暂无开放 PR'}
              </small>
            ))}
        {error && <p role="alert">{error}</p>}
        <div className="buttons">
          <button
            className="primary"
            disabled={
              d.busy ||
              ((target === destination || !d.permits(target, 'approval')) && title.startsWith('移动')) ||
              (title === '重命名文件夹' && name === initial)
            }
          >
            确认{title}
          </button>
          <button type="button" disabled={d.busy} onClick={close}>
            取消
          </button>
        </div>
      </form>
    </dialog>
  )
}
