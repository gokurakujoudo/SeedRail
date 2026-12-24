// A point occupies one place in a layer, either a task or a reserved passage
// for a dependency that continues to a later layer.
export type LayerPoint = {
  before: LayerPoint[]
  after: LayerPoint[]
  radius: number
  rank: number
  y: number
}

export function appendPoint(layer: LayerPoint[], radius: number) {
  const point: LayerPoint = { before: [], after: [], radius, rank: layer.length, y: 0 }
  layer.push(point)
  return point
}

function updateRanks(layer: LayerPoint[]) {
  layer.forEach((point, rank) => (point.rank = rank))
}

function countCrossings(layers: LayerPoint[][]) {
  let total = 0
  for (let i = 1; i < layers.length; i++) {
    // Count inversions between adjacent columns. Add siblings together so
    // port ordering at their shared task does not count as a crossing.
    const sums = new Int32Array(layers[i].length + 1)
    let seen = 0
    for (const { after } of layers[i - 1]) {
      for (const { rank } of after) {
        total += seen
        for (let j = rank + 1; j > 0; j -= j & -j) total -= sums[j]
      }
      for (const { rank } of after) {
        seen++
        for (let j = rank + 1; j < sums.length; j += j & -j) sums[j]++
      }
    }
  }
  return total
}

function compareOrder(upper: LayerPoint[], lower: LayerPoint[]) {
  let reduction = 0
  for (const a of upper) {
    for (const b of lower) reduction += Math.sign(a.rank - b.rank)
  }
  return reduction
}

function sortLayer(layer: LayerPoint[], side: 'before' | 'after', neighborCount: number, refine: boolean) {
  for (const point of layer) {
    const links = point[side]
    point.y = links.length
      ? links.reduce((sum, other) => sum + other.rank, 0) / links.length
      : ((point.rank + 0.5) * neighborCount) / layer.length - 0.5
  }
  layer.sort((a, b) => a.y - b.y)
  // Adjacent transpositions change only the crossings between two sets of links.
  for (let i = 1; refine && i < layer.length; i++) {
    const a = layer[i - 1]
    const b = layer[i]
    if (compareOrder(a.before, b.before) + compareOrder(a.after, b.after) > 0) {
      layer[i - 1] = b
      layer[i] = a
    }
  }
  updateRanks(layer)
}

function alignPoints(layer: LayerPoint[], room: number) {
  if (!room) return
  // Fit desired centers to the available space. Pool adjacent points whose
  // desired shifts conflict, keeping both cards and through routes disjoint.
  const groups: { start: number; sum: number; count: number }[] = []
  let offset = 0
  for (const p of layer) {
    const base = offset + p.radius
    offset += p.radius * 2
    const neighbors = [...p.before, ...p.after]
    const next = {
      start: p.rank,
      sum: neighbors.length ? neighbors.reduce((sum, n) => sum + n.y - base, 0) : room / 2,
      count: neighbors.length || 1,
    }
    while (groups.length) {
      const prev = groups.at(-1)!
      if (prev.sum / prev.count <= next.sum / next.count) break
      groups.pop()
      next.start = prev.start
      next.sum += prev.sum
      next.count += prev.count
    }
    groups.push(next)
  }
  offset = 0
  groups.forEach(({ start, sum, count }, i) => {
    const shift = Math.max(0, Math.min(room, sum / count))
    const stop = groups[i + 1]?.start ?? layer.length
    for (let j = start; j < stop; j++) {
      const p = layer[j]
      p.y = offset + p.radius + shift
      offset += p.radius * 2
    }
  })
}

function measureLength(layers: LayerPoint[][], room: number[], gap: number) {
  layers.forEach((layer, i) => {
    let offset = room[i] / 2
    for (const p of layer) {
      p.y = offset + p.radius
      offset += p.radius * 2
    }
  })
  for (let i = 0; i < layers.length; i++) alignPoints(layers[i], room[i])
  let length = 0
  for (let i = layers.length - 1; i >= 0; i--) {
    alignPoints(layers[i], room[i])
    for (const p of layers[i]) {
      for (const n of p.after) length += Math.hypot(gap, p.y - n.y)
    }
  }
  return length
}

type LayerOrder = { points: LayerPoint[]; crossings: number; previous?: LayerOrder }

function permuteLayer(layer: LayerPoint[]): LayerPoint[][] {
  if (layer.length < 2) return [layer]
  return layer.flatMap((point) =>
    permuteLayer(layer.filter((other) => other !== point)).map((rest) => [point, ...rest]),
  )
}

// Moving just one end of a long route can create a crossing in the next
// gap. Choose orders for the whole route together. Keep wider layers fixed
// to bound the search at 24 orders per layer, even on a large diagram.
function refineRoutes(layers: LayerPoint[][]) {
  let choices: LayerOrder[] = [{ points: [], crossings: 0 }]
  for (const layer of layers) {
    const orders = layer.length <= 4 ? permuteLayer(layer) : [layer]
    choices = orders.map((points) => {
      updateRanks(points)
      const best: LayerOrder = { points, crossings: Infinity }
      for (const previous of choices) {
        if (previous.crossings >= best.crossings) continue
        const crossings = previous.crossings + countCrossings([previous.points, points])
        if (crossings < best.crossings) {
          best.previous = previous
          best.crossings = crossings
        }
      }
      return best
    })
  }
  let winner = choices.reduce((a, b) => (a.crossings <= b.crossings ? a : b))
  for (let i = layers.length - 1; i >= 0; i--) {
    layers[i] = winner.points
    updateRanks(winner.points)
    winner = winner.previous!
  }
}

export function arrangeLayers(layers: LayerPoint[][], gap: number) {
  const sizes = layers.map((layer) => layer.reduce((size, p) => size + p.radius * 2, 0))
  const height = Math.max(0, ...sizes)
  const room = sizes.map((size) => height - size)
  let best = Infinity
  let shortest = Infinity
  let positions: { point: LayerPoint; rank: number; y: number }[] = []
  const sweeps = 8
  for (let pass = 0; pass <= sweeps + 1; pass++) {
    if (pass > sweeps) {
      if (!best) break
      for (const { point, rank } of positions) point.rank = rank
      for (const layer of layers) layer.sort((a, b) => a.rank - b.rank)
      refineRoutes(layers)
    } else if (pass % 2) {
      for (let i = 1; i < layers.length; i++) sortLayer(layers[i], 'before', layers[i - 1].length, pass > 2)
    } else if (pass) {
      for (let i = layers.length - 2; i >= 0; i--) sortLayer(layers[i], 'after', layers[i + 1].length, pass > 2)
    }
    const crossings = countCrossings(layers)
    if (crossings > best) continue
    const length = measureLength(layers, room, gap)
    if (crossings === best && length >= shortest) continue
    best = crossings
    shortest = length
    positions = layers.flatMap((layer) => layer.map((point) => ({ point, rank: point.rank, y: point.y })))
  }
  for (const { point, rank, y } of positions) {
    point.rank = rank
    point.y = y
  }
  return height
}
