import { getId, GridCell } from './grid_order'

export const width = 48,
  height = 36,
  left = 192,
  top = 46,
  square = 24
type CellPosition = { x: number; y: number; t: GridCell }
type GridPoint = [number, number]
type CellLink = { a: string; b: string }

type KeyedTask = Pick<GridCell, 'key'>
export function placeItems<T extends KeyedTask>(cells: T[], days: string[], rows: KeyedTask[], edge = 0) {
  const columns = new Map(days.map((day, i) => [day, i]))
  const lines = new Map(rows.map((row, i) => [row.key.task_instance_id, i]))
  return new Map<string, { x: number; y: number; t: T }>(
    cells.map((t) => [
      getId(t.key),
      {
        x: left + edge + columns.get(t.key.as_of_date)! * width,
        y: top + lines.get(t.key.task_instance_id)! * height,
        t,
      },
    ]),
  )
}
export const placeCells = placeItems<GridCell>

function roundCorners(points: GridPoint[]) {
  let path = `M${points[0].join(' ')}`
  for (let i = 1; i < points.length - 1; i++) {
    const [x, y] = points[i]
    const [ax, ay] = points[i - 1]
    const [bx, by] = points[i + 1]
    const r = Math.min(4, Math.hypot(ax - x, ay - y) / 2, Math.hypot(bx - x, by - y) / 2)
    path += ` L${x + Math.sign(ax - x) * r} ${y + Math.sign(ay - y) * r}`
    path += ` Q${x} ${y} ${x + Math.sign(bx - x) * r} ${y + Math.sign(by - y) * r}`
  }
  return path + ' L' + points.at(-1)!.join(' ')
}

export function connectCells<T extends CellLink>(
  coords: ReadonlyMap<string, CellPosition>,
  focus: string,
  links: readonly T[],
): (T & { path: string })[] {
  const center = coords.get(focus)
  if (!center) return []
  const x = center.x + width / 2
  const y = center.y + height / 2
  const gap = square / 2 + 1
  const focusGap = square / 2 + 3
  const routes = links.flatMap((link) => {
    const incoming = link.b === focus
    const peer = coords.get(incoming ? link.a : link.b)
    if (!peer) return []
    const dx = peer.x - center.x
    const dy = peer.y - center.y
    // Same-day inputs enter from the left. Cross-day links face their actual dates.
    const side = Math.sign(dx) || (incoming ? -1 : 1)
    return [{ link, incoming, dx, dy, side, port: 0, lane: 0, via: dy }]
  })
  for (const side of [-1, 1]) {
    const group = routes.filter((r) => r.side === side)
    const above = group.filter((r) => !r.dx && r.dy < 0).sort((a, b) => b.dy - a.dy)
    const below = group.filter((r) => !r.dx && r.dy >= 0).sort((a, b) => a.dy - b.dy)
    const otherDays = group.filter((r) => r.dx)
    // Long links run between rows. Split references to several dates of the same
    // task across both gutters, reserving a distinct lane for each reference.
    const spans = new Map<number, typeof routes>()
    for (const r of otherDays) {
      if (Math.abs(r.dx) === width) continue
      if (!spans.has(r.dy)) spans.set(r.dy, [])
      spans.get(r.dy)!.push(r)
    }
    for (const stack of spans.values()) {
      const spacing = 1 / Math.max(1, Math.ceil(stack.length / 2) - 1)
      stack
        .sort((a, b) => Math.abs(a.dx) - Math.abs(b.dx))
        .forEach((r, i) => {
          const direction = (Math.sign(r.dy) || 1) * (i % 2 ? -1 : 1)
          r.via -= direction * (height / 2 - 1 - Math.floor(i / 2) * spacing)
        })
    }
    // Route nearby same-day feeds on the inside and cross-day links
    // on the outside. Reuse a lane only on opposite sides of the row.
    for (const sign of [-1, 1]) {
      const local = (sign < 0 ? above : below).filter((r) => Math.abs(r.dy) !== height)
      const remote = otherDays
        .filter((r) => Math.sign(r.via) === sign)
        .sort((a, b) => Math.abs(b.via) - Math.abs(a.via))
      const bends = [...local, ...remote]
      const spacing = Math.min(6, 7 / Math.max(1, bends.length - 1))
      bends.forEach((r, index) => {
        r.lane = width / 2 + (bends.length > 1 ? 1 : 0) + (index - (bends.length - 1) / 2) * spacing
      })
    }
    for (const r of otherDays) if (!r.via) r.lane = width / 2
    const ports = [...above, ...otherDays.sort((a, b) => a.via - b.via), ...below.reverse()].filter((r) => r.lane)
    const step = Math.min(7, (square - 4) / Math.max(1, ports.length - 1))
    ports.forEach((r, i) => {
      r.port = (i - (ports.length - 1) / 2) * step
    })
  }
  return routes.map(({ link, incoming, side, lane, dx, dy, port, via }) => {
    if (!lane) {
      const sign = Math.sign(dy)
      const start = y + sign * focusGap
      const end = y + dy - sign * gap
      return { ...link, path: 'M' + x + ' ' + (incoming ? end : start) + ' L' + x + ' ' + (incoming ? start : end) }
    }
    const turn = x + side * lane
    const points: GridPoint[] = [[x + side * focusGap, y + port]]
    if (via) points.push([turn, y + port], [turn, y + via])
    if (via !== dy) {
      const approach = x + dx - side * (width / 2)
      points.push([approach, y + via], [approach, y + dy])
    }
    points.push([x + dx + side * (dx ? -gap : gap), y + (via ? dy : port)])
    return { ...link, path: roundCorners(incoming ? points.reverse() : points) }
  })
}
