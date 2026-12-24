import React, { useContext, useState } from 'react'
import { canAccess, SessionContext, sendRequest } from '../desk_client'
export function TemplateSource({ template, version }: { template: string; version: string }) {
  const session = useContext(SessionContext)
  const [source, setSource] = useState('')
  if (!canAccess(session, 'config_view')) return null
  async function toggleSource() {
    if (source) return setSource('')
    try {
      setSource((await sendRequest<{ source: string }>('config/read', session, { template, version })).source)
    } catch (e) {
      setSource((e as Error).message)
    }
  }
  return (
    <div>
      <button onClick={toggleSource}>{source ? '收起组模板' : '查看组模板'}</button>
      {source && (
        <pre tabIndex={0} style={{ overflow: 'auto', maxHeight: '32vh', maxWidth: '42vw' }}>
          {source}
        </pre>
      )}
    </div>
  )
}
