import React, { useState } from 'react'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import {
  abilities,
  assigned,
  rights,
  sourceLabel,
  toggleRight,
  type Account,
  type Edit,
  type Grants,
  type Preview,
  type Tree,
} from './access_model'

type MatrixProps = {
  account: Account
  user: Grants
  tree: Tree
  active: string
  admin: boolean
  locked: boolean
  select: (id: string) => void
  update: (user: Grants) => void
}

export function GrantMatrix({ account, user, tree, active, admin, locked, select, update }: MatrixProps) {
  const ids = new Set([...tree.paths.keys(), ...Object.keys(account.folders), ...Object.keys(user.folders)])
  return (
    <div className="accountTable" tabIndex={0} role="region" aria-label="目录授权表">
      <table aria-label="直接授权">
        <thead>
          <tr>
            <th>目录</th>
            {Object.values(rights).map((name) => (
              <th key={name}>{name}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {[...ids].map((id) => {
            const live = tree.paths.has(id)
            const path = tree.name(id)
            const direct = assigned(user, id)
            const saved = assigned(account, id)
            return (
              <tr key={id} data-selected={admin && active === id}>
                <td>
                  {admin && live ? (
                    <button
                      className="textButton"
                      aria-label={'查看有效权限 · ' + path}
                      aria-pressed={active === id}
                      disabled={locked}
                      onClick={() => select(id)}
                    >
                      {path}
                    </button>
                  ) : (
                    path
                  )}
                </td>
                {Object.entries(rights).map(([right, label]) => {
                  const checked = direct.includes(right)
                  const original = saved.includes(right)
                  return (
                    <td key={right} data-edited={checked !== original}>
                      {(!id || right !== 'audit') && (
                        <label>
                          <input
                            type="checkbox"
                            aria-label={path + ' ' + label}
                            checked={checked}
                            disabled={locked || !admin || (!live && !original)}
                            onChange={() => update(toggleRight(user, id, right))}
                          />
                          {checked !== original && <small>{checked ? '新增' : '移除'}</small>}
                        </label>
                      )}
                    </td>
                  )
                })}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

export function Edits({ edits, tree }: { edits: Edit[]; tree: Tree }) {
  return (
    <ul className="accountEdits">
      {edits.map(({ id, right, add }) => (
        <li key={id + ':' + right}>
          {tree.name(id)} · {add ? '新增' : '移除'}
          {rights[right]}
        </li>
      ))}
    </ul>
  )
}

export function EffectiveRights({ preview, tree }: { preview: Preview; tree: Tree }) {
  const { folder_id, before, after, enabled } = preview
  function sources(key: string, which: 'before' | 'after') {
    const items = preview[which][key]
    return (
      <div>
        <strong>{which === 'before' ? '现有来源' : '保存后来源'}</strong>
        {items.length ? (
          items.map((source) => (
            <p key={source.folder_id + ':' + source.right}>{sourceLabel(source, folder_id, key, tree)}</p>
          ))
        ) : (
          <p>无</p>
        )}
      </div>
    )
  }
  return (
    <div className="effectivePanel" role="region" aria-label="有效权限" tabIndex={-1}>
      <h3>
        {preview.principal} · {enabled ? '有效权限' : '保留的授权'}
      </h3>
      <p>{tree.name(folder_id)}</p>
      {!enabled && <p>账号已停用。下表只说明启用后可用的权限。</p>}
      <div className="effectiveRow">
        <strong>操作与来源</strong>
        <strong>现有</strong>
        <strong>保存后</strong>
      </div>
      {Object.entries(abilities).map(([key, title]) => {
        const read = key.startsWith('read_')
        const present = before[key].length > 0
        const future = after[key].length > 0
        const yes = read ? '可读' : '可用'
        const no = read ? '不可读' : '不可用'
        return (
          <details key={key}>
            <summary>
              <span className="effectiveRow">
                <span>{title}</span>
                <span>{present ? yes : no}</span>
                <span data-shift={present === future ? '' : future ? 'gain' : 'loss'}>{future ? yes : no}</span>
              </span>
            </summary>
            {sources(key, 'before')}
            {sources(key, 'after')}
          </details>
        )
      })}
      <small>展开每一项查看授权来源。具体任务、审批和私有预览仍需单独核权。</small>
    </div>
  )
}

export function ReviewScope({ preview, tree, edits }: { preview: Preview; tree: Tree; edits: Edit[] }) {
  const [page, setPage] = useState(0)
  const { total, changes } = preview
  const kinds = new Set(changes.flatMap((row) => [...row.gained, ...row.lost]))
  const limit = 10
  const pages = Math.ceil(changes.length / limit)
  return (
    <section className="reviewScope" aria-label="核对范围">
      <h3>
        核对 {total} 个现存目录，{changes.length} 个目录的实际权限改变
      </h3>
      {!!kinds.size && <p>涉及{[...kinds].map((name) => abilities[name]).join('、')}</p>}
      <p>仅统计现存路径。历史任务按登记时的目录重新核权，变更也可能影响已删除目录下的记录。</p>
      {edits.length > 0 && (
        <details>
          <summary>查看直接变更（{edits.length} 项）</summary>
          <Edits tree={tree} edits={edits} />
        </details>
      )}
      {changes.slice(page * limit, (page + 1) * limit).map(({ folder_id, gained, lost }) => (
        <div key={folder_id} className="accountImpact">
          <strong>{tree.name(folder_id)}</strong>
          <div>
            {gained.length > 0 && <p data-shift="gain">获得　{gained.map((name) => abilities[name]).join('、')}</p>}
            {lost.length > 0 && <p data-shift="loss">失去　{lost.map((name) => abilities[name]).join('、')}</p>}
          </div>
        </div>
      ))}
      {pages > 1 && (
        <div className="buttons">
          <button disabled={!page} onClick={() => setPage(page - 1)}>
            <ChevronLeft size={14} />
            上一页
          </button>
          <span>
            第 {page + 1} / {pages} 页
          </span>
          <button disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>
            下一页
            <ChevronRight size={14} />
          </button>
        </div>
      )}
    </section>
  )
}
