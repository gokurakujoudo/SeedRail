import React, { useEffect, useRef, useState } from 'react'
import type { ConfigDesk } from './use_config_desk'
import { showVersion, type VersionSummary } from './config_client'
import { ImpactPanel } from './impact_panel'
import { SourceEditor } from './source_editor'
import { locateTask, readActive, type TaskLink } from './reference_links'

const ignoreEdits = () => {}
type ReferenceLayer = {
  template: string
  source: string
  line?: number
  title: string
  task?: string
  message?: string
  historical?: boolean
}
function PeekSource({
  item,
  close,
  jump,
  desk,
}: {
  item: ReferenceLayer
  close: () => void
  jump: (target: TaskLink, reverse: boolean) => void
  desk: ConfigDesk
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    dialog.current?.showModal?.()
  }, [])
  return (
    <dialog
      className="impactPanel"
      ref={dialog}
      aria-label="关联源码"
      onCancel={close}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault()
          e.stopPropagation()
          close()
        }
      }}
    >
      <header>
        <h3>
          {item.template} · {item.title}
        </h3>
        <small>只读</small>
        <button onClick={close}>返回 · Esc</button>
      </header>
      {item.message ? (
        <p role="status">{item.message}</p>
      ) : (
        <SourceEditor
          value={item.source}
          original=""
          mode="编辑"
          editable={false}
          update={ignoreEdits}
          initialLine={item.line}
          navigation={{ desk, template: item.template, jump, historical: item.historical }}
        />
      )}
    </dialog>
  )
}

export function useReferences(desk: ConfigDesk) {
  const [layers, setLayers] = useState<ReferenceLayer[]>([])
  const generation = useRef(0)
  const active = layers.at(-1)
  const originalHistorical = !!desk.opened?.official && desk.file?.published !== desk.opened.version
  const historical = active?.historical ?? originalHistorical
  const local = active?.template || desk.template
  const source = active?.source ?? desk.text
  const close = () => {
    generation.current++
    setLayers((list) => list.slice(0, -1))
  }
  useEffect(() => {
    setLayers([])
    return () => {
      generation.current++
    }
  }, [desk.generation])
  function push(item: ReferenceLayer) {
    setLayers((list) => [...list, item])
  }
  async function readFile(row: VersionSummary & { line: number }) {
    const serial = ++generation.current
    try {
      const file = await desk.readVersion(row)
      const historical =
        !!file.official && desk.catalog.files.find((f) => f.template === file.template)?.published !== file.version
      if (serial === generation.current)
        push({ template: file.template, source: file.source, line: row.line, title: showVersion(row), historical })
    } catch {
      if (serial === generation.current)
        push({ template: row.template, source: '', title: '引用位置', message: '来源不可用或已变化，请重新核对。' })
    }
  }
  async function jump(target: TaskLink, reverse: boolean) {
    const { template, task } = target
    const serial = ++generation.current
    try {
      if (!template) throw Error('未能定位静态任务引用。请将光标移到依赖任务名上。')
      const external = template !== local
      if (external && historical) throw Error('该历史版本没有固定的上游来源，请通过已登记的任务或评审情景查看。')
      const file = external ? await readActive(desk, template) : null
      if (serial !== generation.current) return
      const body = file?.source ?? source
      const line = task ? locateTask(body, task) : 1
      if (!line) throw Error('当前激活版无此任务，仍引用原 ID。')
      push({
        template,
        source: body,
        line,
        title: file ? showVersion(file) : '本地定义',
        task: reverse ? task : undefined,
        historical,
      })
    } catch (error) {
      if (serial === generation.current)
        push({ template, source: '', title: '未核实', message: (error as Error).message })
    }
  }
  return {
    navigation: { desk, jump, historical: originalHistorical },
    controls: (
      <>
        <ImpactPanel desk={desk} template={desk.template} source={desk.text} readFile={readFile} />
        {layers.map((item, i) =>
          item.task ? (
            <ImpactPanel
              key={i}
              desk={desk}
              template={item.template}
              source={item.source}
              task={item.task}
              close={close}
              readFile={readFile}
            />
          ) : (
            <PeekSource key={i} item={item} desk={desk} close={close} jump={jump} />
          ),
        )}
      </>
    ),
  }
}
