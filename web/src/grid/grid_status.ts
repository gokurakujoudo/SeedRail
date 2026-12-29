import type { GridCell } from './grid_order'

export function showGridState(state: string) {
  return state === 'ManuallySucceeded' ? 'Success' : state
}

export function groupGridCells(items: GridCell[]) {
  // Keep the cached response, frozen dispatch evidence and forecast reasons intact.
  return items.map((item) => {
    const state = showGridState(item.state)
    return state === item.state ? item : { ...item, state }
  })
}

export function groupGridCounts(counts?: Record<string, number>) {
  const result = new Map<string, number>()
  for (const [raw, count] of Object.entries(counts ?? {})) {
    const state = showGridState(raw)
    result.set(state, (result.get(state) ?? 0) + count)
  }
  return result
}
