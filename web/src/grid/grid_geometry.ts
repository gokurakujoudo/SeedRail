import { getId, GridCell } from './grid_order'

export const width = 130,
  height = 48,
  left = 216,
  top = 44
type CellPosition = { x: number; y: number; t: GridCell }

export function placeCells(cells: GridCell[], days: string[], rows: GridCell[]) {
  const columns = new Map(days.map((day, i) => [day, i]))
  const lines = new Map(rows.map((row, i) => [row.key.task_instance_id, i]))
  return new Map<string, CellPosition>(
    cells.map((t) => [
      getId(t.key),
      {
        x: left + columns.get(t.key.as_of_date)! * width,
        y: top + lines.get(t.key.task_instance_id)! * height,
        t,
      },
    ]),
  )
}

export function connectCells(p: CellPosition, q: CellPosition) {
  // Route along the gutters so long links never obscure intermediate states.
  const forward = p.x <= q.x
  const lane = p.x + (forward ? width : 0)
  const target = q.x + (p.x < q.x ? 0 : width)
  const y = p.y + height / 2,
    yy = q.y + height / 2
  const via = lane === target ? '' : `V${p.y} H${target}`
  return `M${lane + (forward ? -7 : 7)} ${y - 5} H${lane} ${via} V${yy + 5} h${target === q.x ? 7 : -7}`
}
