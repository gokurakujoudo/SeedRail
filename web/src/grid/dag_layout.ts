import { appendPoint, arrangeLayers, type LayerPoint } from './dag_layers'
import { getId, type GridCell } from './grid_order'
import type { TaskKey } from '../desk_client'

// One business key can refer to several attempts in the same historical graph.
export function getVertexId(key: TaskKey & { execution_id?: number | null }) {
  return key.execution_id ? 'run/' + key.execution_id : getId(key)
}

export const nodeWidth = 172
export const nodeHeight = 64
const layerGap = 48
const padding = 32

export type GraphVertex = Pick<GridCell, 'key' | 'parents' | 'candidate_parents' | 'evidence_parents'>

type TaskNode = {
  id: string
  cell: GraphVertex
  inputs: TaskEdge[]
  outputs: TaskEdge[]
  column: number
  x: number
  y: number
}
type TaskEdge = {
  from: TaskNode
  to: TaskNode
  used: boolean
  current: boolean
  back: boolean
  path: string
}

function orderTasks(nodes: TaskNode[]) {
  const counts = new Map(nodes.map((n) => [n, n.inputs.length]))
  const ready = nodes.filter((n) => !counts.get(n))
  const ordered: TaskNode[] = []
  while (ordered.length < nodes.length) {
    if (!ready.length) {
      // A former dispatch and a changed definition can point in opposite directions.
      // Break the historical edge for placement only. Keep its actual arrow direction.
      const path: TaskEdge[] = []
      const seen = new Map<TaskNode, number>()
      let next: TaskNode = counts.keys().next().value!
      while (!seen.has(next)) {
        seen.set(next, path.length)
        const edge: TaskEdge = next.inputs.find((e) => !e.back && counts.has(e.from))!
        path.push(edge)
        next = edge.from
      }
      const cycle = path.slice(seen.get(next))
      const history = cycle.find((e) => !e.current) ?? cycle[0]
      history.back = true
      const remaining = counts.get(history.to)! - 1
      counts.set(history.to, remaining)
      if (!remaining) ready.push(history.to)
      continue
    }
    const node = ready.shift()!
    ordered.push(node)
    counts.delete(node)
    for (const edge of node.outputs) {
      if (edge.back) continue
      const remaining = counts.get(edge.to)! - 1
      counts.set(edge.to, remaining)
      if (!remaining) ready.push(edge.to)
    }
  }
  return ordered
}

function assignColumns(nodes: TaskNode[]) {
  const order = orderTasks(nodes)
  for (const node of order) {
    for (const edge of node.outputs) {
      if (!edge.back) edge.to.column = Math.max(edge.to.column, node.column + 1)
    }
  }
  // Move a late input towards its first consumer if this shortens the
  // dependency spans without breaking the topological order.
  for (const node of order.reverse()) {
    const children = node.outputs.filter((e) => !e.back)
    if (children.length > node.inputs.filter((e) => !e.back).length) {
      node.column = Math.min(...children.map((e) => e.to.column)) - 1
    }
  }
}

function placeRoutes(nodes: TaskNode[], edges: TaskEdge[], nodeWidth: number, nodeHeight: number) {
  assignColumns(nodes)
  const density = nodes.reduce((max, n) => Math.max(max, n.inputs.length, n.outputs.length), 0)
  const columnStep = nodeWidth + Math.max(layerGap, Math.min(88, density * 8))
  const layers: LayerPoint[][] = []
  const anchors = new Map<TaskNode, LayerPoint>()
  const paths = new Map<TaskEdge, LayerPoint[]>()
  const history = edges.filter((e) => e.back)
  const top = padding + history.length * 9
  for (const node of nodes) {
    node.x = padding + node.column * columnStep
    anchors.set(node, appendPoint((layers[node.column] ??= []), nodeHeight / 2 + 12))
  }
  for (const edge of edges) {
    if (edge.back) continue
    const { from, to } = edge
    const points = [anchors.get(from)!]
    for (let col = from.column + 1; col <= to.column; col++) {
      const p = col === to.column ? anchors.get(to)! : appendPoint(layers[col], 6)
      const prev = points.at(-1)!
      prev.after.push(p)
      p.before.push(prev)
      points.push(p)
    }
    paths.set(edge, points)
  }
  const height = arrangeLayers(layers, columnStep - nodeWidth)
  const start = new Map<TaskEdge, number>()
  const end = new Map<TaskEdge, number>()
  function spacePorts(node: TaskNode, links: TaskEdge[], index: number, ports: Map<TaskEdge, number>) {
    // A long edge must leave in the direction of its first passage, even
    // when its final target lies on the opposite side of another branch.
    const rank = (edge: TaskEdge) => paths.get(edge)?.at(index)?.rank ?? -1
    links.sort((a, b) => rank(a) - rank(b))
    const step = Math.min(16, (nodeHeight - 16) / Math.max(1, links.length - 1))
    links.forEach((edge, i) => ports.set(edge, node.y + nodeHeight / 2 + (i - (links.length - 1) / 2) * step))
  }
  for (const node of nodes) {
    node.y = top + anchors.get(node)!.y - nodeHeight / 2
    spacePorts(node, node.inputs, -2, end)
    spacePorts(node, node.outputs, 1, start)
  }
  for (const [edge, points] of paths) {
    let x = edge.from.x + nodeWidth + 2
    let y = start.get(edge)!
    let path = `M${x} ${y}`
    for (let i = 1; i < points.length; i++) {
      const next = edge.from.x + i * columnStep - 3
      const last = i === points.length - 1
      const level = last ? end.get(edge)! : top + points[i].y
      path += bendSpan(x, y, next, level)
      if (!last) {
        x = next + nodeWidth + 5
        y = level
        path += bendSpan(next, level, x, level)
      }
    }
    edge.path = path
  }
  history.forEach((edge, i) => {
    const x = edge.from.x + nodeWidth + 2
    const y = start.get(edge)!
    const xx = edge.to.x - 3
    const yy = end.get(edge)!
    const lane = top - 12 - i * 9
    const reach = 14 + (10 * i) / history.length
    edge.path =
      `M${x} ${y}` +
      ` C${x + reach} ${y} ${x + reach} ${lane} ${x} ${lane}` +
      bendSpan(x, lane, xx, lane) +
      ` C${xx - reach} ${lane} ${xx - reach} ${yy} ${xx} ${yy}`
  })
  return {
    width: padding * 2 + Math.max(0, layers.length - 1) * columnStep + nodeWidth,
    height: top + height + padding,
  }
}

function bendSpan(x: number, y: number, xx: number, yy: number) {
  const reach = (xx - x) * 0.45
  return ` C${x + reach} ${y} ${xx - reach} ${yy} ${xx} ${yy}`
}

export function layoutTasks(cells: GraphVertex[], width = nodeWidth, height = nodeHeight) {
  const nodes: TaskNode[] = cells.map((cell) => ({
    id: getVertexId(cell.key),
    cell,
    inputs: [],
    outputs: [],
    column: 0,
    x: 0,
    y: 0,
  }))
  const lookup = new Map(nodes.map((n) => [n.id, n]))
  const edges: TaskEdge[] = []
  for (const to of nodes) {
    const evidence = new Set(to.cell.evidence_parents.map(getVertexId))
    const current = new Set(to.cell.candidate_parents.map(getVertexId))
    for (const key of to.cell.parents) {
      const from = lookup.get(getVertexId(key))
      if (!from) continue
      const edge = { from, to, used: evidence.has(from.id), current: current.has(from.id), back: false, path: '' }
      from.outputs.push(edge)
      to.inputs.push(edge)
      edges.push(edge)
    }
  }
  const size = placeRoutes(nodes, edges, width, height)
  return { nodes, edges, lookup, ...size, cardWidth: width, cardHeight: height }
}
