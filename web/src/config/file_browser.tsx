import React, { useState } from 'react'
import {
  ChevronDown,
  ChevronRight,
  FileCode2,
  Folder,
  FolderInput,
  FolderOpen,
  FolderPlus,
  FolderTree,
  PencilLine,
  Trash2,
} from 'lucide-react'
import type { ConfigDesk } from './use_config_desk'
import { splitVersions } from './config_client'
import { FolderOperation, FolderTools, traceFolders } from './folder_tools'
import { TemplateActions } from './template_actions'

function FileTree({ desk: d }: { desk: ConfigDesk }) {
  const [closed, setClosed] = useState<string[]>([])
  const path = traceFolders(d.catalog.folders, d.folder?.folder_id ?? '')
  function renderLevel(parent: string) {
    return (
      <ul>
        {d.catalog.folders
          .filter((f) => f.parent_id === parent)
          .map((folder) => {
            const { folder_id: id, name } = folder
            const open = !closed.includes(id) || path.includes(folder)
            const Icon = open ? FolderOpen : Folder
            return (
              <li key={id}>
                <div>
                  <button
                    aria-label={(open ? '收起 ' : '展开 ') + name}
                    aria-expanded={open}
                    onClick={() => {
                      if (open && path.includes(folder)) d.showFiles(parent)
                      setClosed(open ? [...closed, id] : closed.filter((x) => x !== id))
                    }}
                  >
                    {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                  </button>
                  <button
                    aria-label={'打开文件夹 ' + name}
                    aria-pressed={id === d.folder?.folder_id}
                    onClick={() => d.showFiles(id)}
                  >
                    <Icon size={16} />
                    {name}
                  </button>
                </div>
                {open && renderLevel(id)}
              </li>
            )
          })}
        {d.catalog.files
          .filter((f) => f.folder_id === parent)
          .map(({ template }) => (
            <li key={template}>
              <button
                aria-label={'打开 ' + template + '.lclcfg'}
                onClick={() => d.runAction(() => d.selectGroup(template))}
              >
                <FileCode2 size={16} />
                {template}.lclcfg
              </button>
            </li>
          ))}
      </ul>
    )
  }
  return (
    <aside className="card folderTree" aria-label="模板目录树">
      <button aria-label="全部模板" aria-pressed={!d.folder} onClick={() => d.showFiles('')}>
        <FolderTree size={17} />
        全部模板
        <small>{d.catalog.files.length}</small>
      </button>
      {renderLevel('')}
    </aside>
  )
}

export function FileBrowser({ desk: d }: { desk: ConfigDesk }) {
  const [action, setAction] = useState<FolderOperation>()
  const { folder, catalog } = d
  const current = folder?.folder_id ?? ''
  const children = catalog.folders.filter((item) => item.parent_id === current)
  const files = catalog.files.filter((item) => item.folder_id === current)
  const empty = !files.length && !children.length
  return (
    <>
      <div className="configLine">
        <h2>模板文件</h2>
        <button onClick={() => d.openReview('list')}>配置 PR</button>
        <button disabled={!d.catalog.capabilities?.[current]?.length} onClick={() => d.openReview('policy')}>
          审批策略
        </button>
        {d.editor && (
          <button disabled={d.busy} onClick={() => setAction({ title: '新建文件夹', parent: current })}>
            <FolderPlus size={16} />
            新建文件夹
          </button>
        )}
        <TemplateActions desk={d} />
      </div>
      <fieldset disabled={d.busy} className="configGrid">
        <FileTree desk={d} />
        <section className="card fileListing">
          <div className="configLine">
            <h3>
              <FolderOpen size={18} />
              {folder
                ? traceFolders(catalog.folders, current)
                    .map((f) => f.name)
                    .join(' / ')
                : '根目录'}
            </h3>
            <small>
              {children.length} 个文件夹 · {files.length} 份模板
            </small>
            {(d.editor || d.policy) && folder && (
              <>
                <button
                  disabled={!d.editor}
                  className="textButton"
                  onClick={() => setAction({ title: '重命名文件夹', folder })}
                >
                  <PencilLine size={15} />
                  重命名文件夹
                </button>
                {d.permits(folder.parent_id, 'approval') && (
                  <button className="textButton" onClick={() => setAction({ title: '移动文件夹', folder })}>
                    <FolderInput size={15} />
                    移动文件夹
                  </button>
                )}
                <button
                  className="textButton dangerAction"
                  disabled={!empty || !d.editor}
                  title={empty ? '' : '只能删除空文件夹'}
                  onClick={() => {
                    if (confirm('删除空文件夹「' + folder.name + '」？')) {
                      void d.runAction(() =>
                        d.organizeFiles(
                          'delete_folder',
                          {
                            folder_id: current,
                            stamp: folder.stamp,
                          },
                          '已删除文件夹 · ' + folder.name,
                        ),
                      )
                    }
                  }}
                >
                  <Trash2 size={15} />
                  删除文件夹
                </button>
              </>
            )}
          </div>
          {empty && <p className="empty">此目录中暂无模板</p>}
          {children.map((child) => (
            <div key={child.folder_id} className="fileRow">
              <button onClick={() => d.showFiles(child.folder_id)}>
                <Folder size={19} />
                {child.name}
                <ChevronRight size={15} />
              </button>
            </div>
          ))}
          {files.map((file) => {
            const { template } = file
            const { head, branches } = splitVersions(catalog, file)
            return (
              <div className="fileRow" key={template}>
                <button
                  aria-label={'查看 ' + template + '.lclcfg'}
                  onClick={() => d.runAction(() => d.selectGroup(template))}
                >
                  <FileCode2 size={19} />
                  {template}.lclcfg
                </button>
                <span className="badge" data-state={file.published ? 'Success' : ''}>
                  {head
                    ? 'main · v' +
                      head.official +
                      (file.published
                        ? ' · 生效 v' +
                          catalog.versions.find((v) => v.version === file.published)?.official +
                          (file.disabled ? ' · 已禁用' : '')
                        : ' · 未激活')
                    : '暂无主线版本'}
                </span>
                <small>{branches.length} 条支线</small>
                {d.policy && (
                  <button
                    className="textButton"
                    aria-label={'移动 ' + template + '.lclcfg'}
                    onClick={() => setAction({ title: '移动文件', file })}
                  >
                    <FolderInput size={16} />
                    移动
                  </button>
                )}
              </div>
            )
          })}
        </section>
      </fieldset>
      {action && <FolderTools desk={d} action={action} close={() => setAction(undefined)} />}
    </>
  )
}
