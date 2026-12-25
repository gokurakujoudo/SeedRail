import React, { useEffect, useMemo, useRef, useState } from 'react'
import { ChevronDown, ChevronRight, ListTree } from 'lucide-react'
import type { SourceToken } from './lcl_scanner'
import './outline_styles.css'

const groups = ['组定义', '参数', '中间变量', 'Seeder', '任务']
const metadata = new Set(['__LCL_VERSION__', 'task_group_template_id', 'task_group_id_template', 'enabled'])

function indexKeys(keys: SourceToken[]) {
  const sections = groups.map(() => new Map<string, SourceToken>())
  const entries = keys.map((key) => {
    const [root, name] = key.text.split('.')
    const index = metadata.has(key.text)
      ? 0
      : root === 'parameters'
        ? 1
        : root === 'seeder'
          ? 3
          : root === 'tasks'
            ? 4
            : 2
    const label = ((index === 1 || index >= 3) && name) || key.text
    const items = sections[index]
    if (!items.has(label)) items.set(label, key)
    return { key, target: items.get(label)! }
  })
  return { sections, entries }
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
  const [folded, setFolded] = useState<number[]>([])
  const active = useRef<HTMLButtonElement>(null)
  const { sections, entries } = useMemo(() => indexKeys(keys), [keys])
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
          {sections.map((items, index) => {
            if (!items.size) return null
            const closed = folded.includes(index)
            return (
              <section key={index}>
                <button
                  className="outlineSection"
                  aria-expanded={!closed}
                  onClick={() => setFolded(closed ? folded.filter((i) => i !== index) : [...folded, index])}
                >
                  {closed ? <ChevronRight size={14} /> : <ChevronDown size={14} />}
                  {groups[index]}
                  <small>{items.size}</small>
                </button>
                {!closed &&
                  Array.from(items, ([label, key]) => (
                    <button
                      key={label}
                      ref={key === current ? active : null}
                      className="outlineItem"
                      aria-current={key === current ? 'location' : undefined}
                      title={key.text + ' · 第 ' + key.line + ' 行'}
                      onClick={() => jump(key)}
                    >
                      <span>{label}</span>
                      <small>{key.line}</small>
                    </button>
                  ))}
              </section>
            )
          })}
        </div>
      )}
    </aside>
  )
}
