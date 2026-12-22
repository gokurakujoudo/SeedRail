import React from 'react'
import { showText } from './desk_client'

const logoUrl = new URL('./seed-rail-logo.png', import.meta.url).href

export function BrandMark() {
  return <img className="brand" src={logoUrl} alt="SeedRail" width={144} height={48} />
}

export function StatusBadge({ state }: { state: string }) {
  return (
    <span className="badge" data-state={state}>
      {showText(state)}
    </span>
  )
}
