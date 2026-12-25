import React, { useEffect, useMemo, useRef, useState } from 'react'
import { ChevronDown, ChevronRight, ListTree } from 'lucide-react'
import type { SourceToken } from './lcl_scanner'
import './outline_styles.css'

const groups = ['组定义', '参数', '中间变量', 'Seeder']
const metadata = new Set(['__LCL_VERSION__', 'task_group_template_id', 'task_group_id_template', 'enabled'])

function indexKeys(keys: SourceToken[]) {
  const sections = new Map<string, SourceToken>()
  const tasks = new Map<string, SourceToken>()
  const entries = keys.map((key) => {
    const [root, name] = key.text.split('.')
    const task = root === 'tasks'
    const items = task ? tasks : sections
    const label = task
      ? name || key.text
      : metadata.has(key.text)
        ? '组定义'
        : root === 'parameters'
          ? '参数'
          : root === 'seeder'
            ? 'Seeder'
            : '中间变量'
    if (!items.has(label)) items.set(label, key)
    return { key, target: items.get(label)! }
  })
  return { sections, tasks, entries }
}

export function TemplateOutline({
  keys,
  line,
  jump,
}: {
  keys: SourceToken[]
  line: number
  jump: (key: SourceToken) => void
}) {
  const [collapsed, setCollapsed] = useState(false)
  const [folded, setFolded] = useState(false)
  const active = useRef<HTMLButtonElement>(null)
  const { sections, tasks, entries } = useMemo(() => indexKeys(keys), [keys])
  let current = entries[0]?.target
  for (const { key, target } of entries) {
    if (key.line > line) break
    current = target
  }
  useEffect(() => {
    const item = active.current
    const box = item?.closest<HTMLDivElement>('.outlineBody')
    if (!item || !box) return
    const position = item.getBoundingClientRect()
    const panel = box.getBoundingClientRect()
    if (position.top < panel.top) box.scrollTop += position.top - panel.top
    else if (position.bottom > panel.bottom) box.scrollTop += position.bottom - panel.bottom
  }, [current, collapsed, folded])

  function jumpButton(label: string, key: SourceToken, className: string) {
    return (
      <button
        key={label}
        ref={key === current ? active : null}
        className={className}
        aria-current={key === current ? 'location' : undefined}
        title={key.text + ' · 第 ' + key.line + ' 行'}
        onClick={() => jump(key)}
      >
        <span>{label}</span>
        <small>{key.line}</small>
      </button>
    )
  }

  return (
    <aside aria-label="文档大纲" className={'templateOutline' + (collapsed ? ' narrow' : '')}>
      <button
        className="outlineTitle"
        aria-label={collapsed ? '展开大纲' : '收起大纲'}
        title={collapsed ? '展开大纲' : '收起大纲'}
        onClick={() => setCollapsed(!collapsed)}
        aria-expanded={!collapsed}
      >
        <ListTree size={15} />
        {!collapsed && '文档大纲'}
      </button>
      {!collapsed && (
        <div className="outlineBody">
          {groups.map((label) => {
            const key = sections.get(label)
            return key && jumpButton(label, key, 'outlineSection')
          })}
          {tasks.size > 0 && (
            <section>
              <button className="outlineSection" aria-expanded={!folded} onClick={() => setFolded(!folded)}>
                {folded ? <ChevronRight size={14} /> : <ChevronDown size={14} />}
                任务
                <small>{tasks.size}</small>
              </button>
              {!folded && Array.from(tasks, ([label, key]) => jumpButton(label, key, 'outlineItem'))}
            </section>
          )}
        </div>
      )}
    </aside>
  )
}
