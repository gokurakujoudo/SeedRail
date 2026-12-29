import React from 'react'
import type { AccessNote } from './config_client'

const checks = {
  feed: '核对业务日和数据源名称',
  mapping: '核对节点标签对应的别名映射',
  release: '核对该节点的部署版本',
}

export function AccessNotes({ tasks, notes }: { tasks: Record<string, unknown>[]; notes?: AccessNote[] }) {
  const ordinary = tasks.filter((task) => typeof task.task_id === 'string' && task.task_id !== 'seeder')
  if (!ordinary.length) return null
  return (
    <details>
      <summary>接入说明</summary>
      <p>只显示本次模拟匹配的手册声明。未探测连接，实际读取情况请另行核实。</p>
      {ordinary.map((task) => {
        const name = String(task.task_id)
        const tags = new Set(Array.isArray(task.tags) ? task.tags : [])
        const note = notes?.find(
          (n) => n.task === name && tags.size > 0 && n.tags.length === tags.size && n.tags.every((t) => tags.has(t)),
        )
        return (
          <section key={name}>
            <h4>{name}</h4>
            {note ? (
              <>
                <p>预期来源 · {note.alias}</p>
                <p>
                  main v{note.official}　节点标签 · {note.tags.join('、')}
                </p>
                <p>负责团队 · {note.team}</p>
                <small>
                  {note.manual} · 修订 {note.revision}　{checks[note.verify]}
                </small>
              </>
            ) : (
              <p>预期来源未知</p>
            )}
          </section>
        )
      })}
    </details>
  )
}
