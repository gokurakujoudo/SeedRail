import React, { useEffect, useRef, useState } from 'react'
import type { FolderItem } from './config_client'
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

export type FolderOperation = { title: '新建文件夹'; parent: string } | { title: '重命名文件夹'; folder: FolderItem }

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
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    dialog.current!.showModal()
  }, [])
  async function submitAction() {
    if ('folder' in action) {
      const { stamp, folder_id } = action.folder
      await d.organizeFiles('rename_folder', { stamp, folder_id, name }, '文件夹已更名为 ' + name)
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
        <label>
          文件夹名称
          <input required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        {error && <p role="alert">{error}</p>}
        <div className="buttons">
          <button className="primary" disabled={d.busy || !name.trim() || name === initial}>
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
