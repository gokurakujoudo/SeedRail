import { it, expect } from 'vitest'
import { connectCells, placeCells, width, left } from '../../src/grid/grid_geometry'
import type { GridCell } from '../../src/grid/grid_order'

it('routes a later-day job and a backward correction between columns without crossing labels', () => {
  const days = ['2026-12-11', '2026-12-14', '2026-12-15']
  const cells = days.map((as_of_date) => ({ key: { task_instance_id: 'market.UK.close', as_of_date } }) as GridCell)
  const [fri, mon, tue] = [...placeCells(cells, days, [cells[0]]).values()]
  expect(mon.x).toBe(left + width)
  expect(connectCells(fri, tue)).toContain(`V${fri.y} H${tue.x}`)
  expect(connectCells(tue, fri)).toContain(`V${tue.y} H${mon.x}`)
  expect(connectCells(fri, mon)).toContain(` H${mon.x} `)
})
