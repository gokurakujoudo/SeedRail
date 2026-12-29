import React, { type ComponentType, useEffect, useState } from 'react'

// Cache code only. Data, selections and pending requests belong to the active
// session and are discarded with the section on a page or identity change.
export function loadSection(label: string, load: () => Promise<ComponentType>) {
  let ready: ComponentType | undefined
  return function DeskSection() {
    const [section, setSection] = useState(() => ready)
    const [failed, setFailed] = useState(false)
    useEffect(() => {
      if (section || failed) return
      let active = true
      load().then(
        (result) => {
          ready = result
          if (active) setSection(() => result)
        },
        () => {
          if (active) setFailed(true)
        },
      )
      return () => {
        active = false
      }
    }, [section, failed])
    if (section) return React.createElement(section)
    if (!failed) return <p role="status">正在加载{label}…</p>
    return (
      <p role="alert">
        未能加载{label}页面。请核对连接。
        <button type="button" onClick={() => setFailed(false)}>
          重试加载{label}
        </button>
        <button type="button" onClick={() => window.location.reload()}>
          重新加载页面
        </button>
      </p>
    )
  }
}
