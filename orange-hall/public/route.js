// Road-snapped campus walking route finder built directly from offline OSM paths.
import layers from './campus-data.js'

// Metric scale factors from build_campus.py (SVG px per meter).
const SCALE = {jh: 0.76, mf: 0.45, nh: 0.395}
const WALK_MPM = 75 // ~4.5 km/h comfortable campus walking speed
const CELL = 12     // snap radius in SVG pixels to bridge minor OSM road gaps
const STEP = 18     // subdivide long road segments so POIs snap cleanly mid-block

const cache = new Map()

function parsePolylines(d) {
  if (!d) return []
  const list = []
  const subs = d.match(/M[^M]+/g) || []
  for (const sub of subs) {
    const closed = sub.endsWith('Z')
    const nums = sub.match(/-?\d+(?:\.\d+)?/g)
    if (!nums || nums.length < 4) continue
    const pts = []
    for (let i = 0; i + 1 < nums.length; i += 2) {
      pts.push([Number(nums[i]), Number(nums[i + 1])])
    }
    if (closed && pts.length > 1) pts.push(pts[0])
    list.push(pts)
  }
  return list
}

function buildGraph(area) {
  if (cache.has(area)) return cache.get(area)
  const d = layers[area] || {}
  const nodes = []
  const byKey = new Map()
  const adj = []

  const getId = (x, y) => {
    const rx = Math.round(x), ry = Math.round(y)
    const key = rx + ',' + ry
    let id = byKey.get(key)
    if (id === undefined) {
      id = nodes.length
      nodes.push([rx, ry])
      adj.push([])
      byKey.set(key, id)
    }
    return id
  }

  const addEdge = (u, v, dist, weight) => {
    if (u === v || dist <= 0) return
    const cost = dist * weight
    adj[u].push([v, cost, dist])
    adj[v].push([u, cost, dist])
  }

  for (const [kind, weight] of [['foot', 1.0], ['road', 1.0], ['avenue', 1.25]]) {
    for (const poly of parsePolylines(d[kind])) {
      for (let i = 0; i + 1 < poly.length; i++) {
        const [x1, y1] = poly[i], [x2, y2] = poly[i + 1]
        const segLen = Math.hypot(x2 - x1, y2 - y1)
        if (segLen < 0.5) continue
        const parts = Math.max(1, Math.ceil(segLen / STEP))
        let prev = getId(x1, y1)
        for (let k = 1; k <= parts; k++) {
          const nx = x1 + ((x2 - x1) * k) / parts
          const ny = y1 + ((y2 - y1) * k) / parts
          const cur = getId(nx, ny)
          if (cur !== prev) {
            const [ax, ay] = nodes[prev], [bx, by] = nodes[cur]
            addEdge(prev, cur, Math.hypot(bx - ax, by - ay), weight)
            prev = cur
          }
        }
      }
    }
  }

  // O(N) spatial hash grid to stitch nearby road vertices (crosswalks / T-junctions)
  const grid = new Map()
  for (let i = 0; i < nodes.length; i++) {
    const [x, y] = nodes[i]
    const cx = Math.floor(x / CELL), cy = Math.floor(y / CELL)
    const cellKey = cx + ',' + cy
    let bucket = grid.get(cellKey)
    if (!bucket) {
      bucket = []
      grid.set(cellKey, bucket)
    }
    bucket.push(i)
  }
  for (let i = 0; i < nodes.length; i++) {
    const [x1, y1] = nodes[i]
    const cx = Math.floor(x1 / CELL), cy = Math.floor(y1 / CELL)
    for (let dx = -1; dx <= 1; dx++) {
      for (let dy = -1; dy <= 1; dy++) {
        const bucket = grid.get((cx + dx) + ',' + (cy + dy))
        if (!bucket) continue
        for (const j of bucket) {
          if (j <= i) continue
          const [x2, y2] = nodes[j]
          const dist = Math.hypot(x2 - x1, y2 - y1)
          if (dist > 0 && dist <= CELL) addEdge(i, j, dist, 1.3)
        }
      }
    }
  }

  const graph = {nodes, adj}
  cache.set(area, graph)
  return graph
}

function nearestNode(nodes, x, y) {
  let best = -1, bestD = Infinity
  for (let i = 0; i < nodes.length; i++) {
    const d = Math.hypot(nodes[i][0] - x, nodes[i][1] - y)
    if (d < bestD) {
      bestD = d
      best = i
    }
  }
  return best
}

// Binary min-heap for fast Dijkstra on ~3000 nodes
function dijkstra(adj, start, goal) {
  const n = adj.length
  const dist = new Float64Array(n).fill(Infinity)
  const prev = new Int32Array(n).fill(-1)
  dist[start] = 0
  const heap = [[0, start]]
  const push = (item) => {
    heap.push(item)
    let i = heap.length - 1
    while (i > 0) {
      const p = (i - 1) >> 1
      if (heap[p][0] <= heap[i][0]) break
      ;[heap[p], heap[i]] = [heap[i], heap[p]]
      i = p
    }
  }
  const pop = () => {
    const top = heap[0]
    const last = heap.pop()
    if (heap.length) {
      heap[0] = last
      let i = 0
      while (true) {
        let s = i, l = i * 2 + 1, r = l + 1
        if (l < heap.length && heap[l][0] < heap[s][0]) s = l
        if (r < heap.length && heap[r][0] < heap[s][0]) s = r
        if (s === i) break
        ;[heap[i], heap[s]] = [heap[s], heap[i]]
        i = s
      }
    }
    return top
  }
  while (heap.length) {
    const [cost, u] = pop()
    if (u === goal) break
    if (cost > dist[u]) continue
    for (const [v, w] of adj[u]) {
      const nc = cost + w
      if (nc < dist[v]) {
        dist[v] = nc
        prev[v] = u
        push([nc, v])
      }
    }
  }
  if (!Number.isFinite(dist[goal])) return null
  const out = []
  for (let cur = goal; cur !== -1; cur = prev[cur]) out.push(cur)
  out.reverse()
  return out
}

export function findRoute(area, from, to) {
  if (!from || !to || from.area !== area || to.area !== area) return null
  if (from.key === to.key) return {same: true, meters: 0, minutes: 0, points: [], pathD: ''}
  const {nodes, adj} = buildGraph(area)
  const scale = SCALE[area] || 0.5
  let pts = [[from.x, from.y], [to.x, to.y]]
  if (nodes.length) {
    const s = nearestNode(nodes, from.x, from.y)
    const t = nearestNode(nodes, to.x, to.y)
    const chain = s >= 0 && t >= 0 ? dijkstra(adj, s, t) : null
    if (chain && chain.length) {
      pts = [[from.x, from.y], ...chain.map(i => nodes[i]), [to.x, to.y]]
    }
  }
  let px = 0
  for (let i = 0; i + 1 < pts.length; i++) {
    px += Math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
  }
  const meters = Math.max(10, Math.round(px / scale / 5) * 5)
  const minutes = Math.max(1, Math.round(meters / WALK_MPM))
  const pathD = 'M' + pts.map(([x, y]) => `${x},${y}`).join('L')
  return {same: false, meters, minutes, points: pts, pathD}
}
