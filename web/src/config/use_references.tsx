import React, { useEffect, useRef, useState } from 'react'
import { openDocument } from '../document_navigation'
import type { ConfigDesk } from './use_config_desk'
import { ImpactPanel } from './impact_panel'
import { blockedTab } from './reference_routes'
import { locateTask, readActive, type TaskLink } from './reference_links'

type ImpactTarget = { template: string; task: string; source: string }

export function useReferences(desk: ConfigDesk) {
  const [impact, setImpact] = useState<ImpactTarget>()
  const [notice, setNotice] = useState('')
  const generation = useRef(0)
  const historical = !!desk.opened?.official && desk.file?.published !== desk.opened.version
  useEffect(() => {
    setImpact(undefined)
    setNotice('')
    return () => {
      generation.current++
    }
  }, [desk.generation, desk.text])
  function cancelPending() {
    generation.current++
    setNotice('')
  }
  async function jump({ template, task }: TaskLink, reverse: boolean) {
    const serial = ++generation.current
    setNotice('')
    try {
      if (!template) throw Error('未能定位静态引用。请将光标移到任务名或组名上。')
      const external = template !== desk.template
      if (external && historical) throw Error('该历史版本没有固定的上游来源，请通过已登记的任务或评审情景查看。')
      if (external && !reverse) {
        if (!openDocument({ page: 'config', template, definition: task })) throw Error(blockedTab)
        return
      }
      const source = external ? (await readActive(desk, template)).source : desk.text
      if (generation.current !== serial) return
      if (!locateTask(source, task)) throw Error('未找到任务定义，依赖仍引用原 ID。')
      if (reverse) setImpact({ template, task, source })
    } catch (error) {
      if (generation.current === serial) setNotice((error as Error).message)
    }
  }
  return {
    navigation: { desk, jump, historical, cancelPending },
    controls: (
      <>
        <ImpactPanel desk={desk} template={desk.template} source={desk.text} />
        {notice && (
          <span role="status" className="formatNotice">
            {notice}
          </span>
        )}
        {impact && <ImpactPanel desk={desk} {...impact} close={() => setImpact(undefined)} />}
      </>
    ),
  }
}
