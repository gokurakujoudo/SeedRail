import React from 'react'
import { Sprout } from 'lucide-react'
import { showText } from './desk_client'

export function BrandMark() {
  return (
    <div className="brand">
      <span>
        <Sprout size={24} strokeWidth={2.4} />
      </span>
      SeedRail
    </div>
  )
}

export function StatusBadge({ state }: { state: string }) {
  return (
    <span className="badge" data-state={state}>
      {showText(state)}
    </span>
  )
}
