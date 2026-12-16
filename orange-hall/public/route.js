// Road-snapped campus walking route finder built directly from offline OSM paths.
import layers from './campus-data.js'

// Metric scale factors and projection origins from build_campus.py.
const PROJ = {
  jh: {cx: 900, cy: 649, scale: 0.76},
  mf: {cx: 1745, cy: 25, scale: 0.45},
  nh: {cx: -10, cy: 1210, scale: 0.395},
}
const SCALE = {jh: 0.76, mf: 0.45, nh: 0.395}
const WALK_MPM = 75 // ~4.5 km/h comfortable campus walking speed
const BIKE_MPM = 220 // ~13 km/h campus cycling speed
const CELL = 12     // snap radius in SVG pixels to bridge minor OSM road gaps
const STEP = 18     // subdivide long road segments so POIs snap cleanly mid-block

// Approximate campus exit/entry portals for cross-campus 3-stage navigation.
const PORTALS = {
  jh_nh: {area: 'jh', key: '_jh_south', name: '鉴湖雄楚大道侧出口', x: 440, y: 520},
  jh_mf: {area: 'jh', key: '_jh_ne', name: '鉴湖工大路北侧出口', x: 625, y: 190},
  nh_out: {area: 'nh', key: 'north', name: '南湖北门', x: 611, y: 143},
  mf_out: {area: 'mf', key: '_mf_sw', name: '马房山珞狮路入口', x: 330, y: 410},
}

const BRIDGES = {
  'jh>nh': {
    from: PORTALS.jh_nh, to: PORTALS.nh_out, meters: 550,
    hint: '出鉴湖南侧跨雄楚大道前往南湖北门（校门与过街通行以现场公示为准）。'
  },
  'nh>jh': {
    from: PORTALS.nh_out, to: PORTALS.jh_nh, meters: 550,
    hint: '出南湖北门跨雄楚大道进入鉴湖（南湖北院，通行以现场公示为准）。'
  },
  'jh>mf': {
    from: PORTALS.jh_mf, to: PORTALS.mf_out, meters: 650,
    hint: '沿工大路北行转珞狮路前往马房山校区，步行或骑行均可。'
  },
  'mf>jh': {
    from: PORTALS.mf_out, to: PORTALS.jh_mf, meters: 650,
    hint: '沿珞狮路南行转工大路前往鉴湖（南湖北院），步行或骑行均可。'
  },
  'nh>mf': {
    from: PORTALS.nh_out, to: PORTALS.mf_out, meters: 1450,
    hint: '出南湖北门沿雄楚大道转珞狮路前往马房山校区，建议骑行或乘公交。'
  },
  'mf>nh': {
    from: PORTALS.mf_out, to: PORTALS.nh_out, meters: 1450,
    hint: '出马房山沿珞狮路南行转雄楚大道前往南湖北门，建议骑行或乘公交。'
  },
}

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

export function planNavigation(from, to) {
  if (!from || !to) return null
  if (from.area === to.area) {
    const leg = findRoute(from.area, from, to)
    if (!leg) return null
    return {
      cross: false,
      same: leg.same,
      from,
      to,
      leg,
      meters: leg.meters,
      walkMin: leg.minutes,
      bikeMin: leg.same ? 0 : Math.max(1, Math.round(leg.meters / BIKE_MPM)),
    }
  }
  const bridge = BRIDGES[`${from.area}>${to.area}`]
  if (!bridge) return null
  const departLeg = findRoute(from.area, from, bridge.from)
  const arriveLeg = findRoute(to.area, bridge.to, to)
  const departMeters = departLeg?.meters || 0
  const arriveMeters = arriveLeg?.meters || 0
  const meters = departMeters + bridge.meters + arriveMeters
  return {
    cross: true,
    same: false,
    from,
    to,
    depart: {area: from.area, from, to: bridge.from, leg: departLeg, meters: departMeters},
    bridge: {
      meters: bridge.meters,
      walkMin: Math.max(1, Math.round(bridge.meters / WALK_MPM)),
      bikeMin: Math.max(1, Math.round(bridge.meters / BIKE_MPM)),
      hint: bridge.hint,
    },
    arrive: {area: to.area, from: bridge.to, to, leg: arriveLeg, meters: arriveMeters},
    meters,
    walkMin: Math.max(1, Math.round(meters / WALK_MPM)),
    bikeMin: Math.max(1, Math.round(meters / BIKE_MPM)),
  }
}

function wgs84ToGcj02(lon, lat) {
  const a = 6378245.0, ee = 0.00669342162296594323
  const x = lon - 105.0, y = lat - 35.0
  let dLat = -100 + 2 * x + 3 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * Math.sqrt(Math.abs(x))
  dLat += ((20 * Math.sin(6 * x * Math.PI) + 20 * Math.sin(2 * x * Math.PI)) * 2) / 3
  dLat += ((20 * Math.sin(y * Math.PI) + 40 * Math.sin((y / 3) * Math.PI)) * 2) / 3
  dLat += ((160 * Math.sin((y / 12) * Math.PI) + 320 * Math.sin((y * Math.PI) / 30)) * 2) / 3
  let dLon = 300 + x + 2 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * Math.sqrt(Math.abs(x))
  dLon += ((20 * Math.sin(6 * x * Math.PI) + 20 * Math.sin(2 * x * Math.PI)) * 2) / 3
  dLon += ((20 * Math.sin(x * Math.PI) + 40 * Math.sin((x / 3) * Math.PI)) * 2) / 3
  dLon += ((150 * Math.sin((x / 12) * Math.PI) + 300 * Math.sin((x / 30) * Math.PI)) * 2) / 3
  const radLat = (lat / 180) * Math.PI
  let magic = Math.sin(radLat)
  magic = 1 - ee * magic * magic
  const sqrtMagic = Math.sqrt(magic)
  dLat = (dLat * 180) / (((a * (1 - ee)) / (magic * sqrtMagic)) * Math.PI)
  dLon = (dLon * 180) / ((a / sqrtMagic) * Math.cos(radLat) * Math.PI)
  return [+(lon + dLon).toFixed(6), +(lat + dLat).toFixed(6)]
}

export function pointGcj02(p) {
  const proj = PROJ[p?.area]
  if (!proj) return null
  const xm = proj.cx + (p.x - 400) / proj.scale
  const ym = proj.cy + (p.y - 310) / proj.scale
  return wgs84ToGcj02(114.328 + xm / 96000, 30.522 - ym / 111000)
}

export function amapNavUrl(from, to, campuses) {
  if (!to) return campuses[from?.area || 'jh']?.url || 'https://ditu.amap.com/'
  const tc = campuses[to.area]?.name || ''
  const toName = '武汉理工大学' + tc + '校区' + to.name
  if (!from || from.key === to.key) {
    return 'https://uri.amap.com/search?city=wuhan&keyword=' + encodeURIComponent(toName) + '&callnative=0'
  }
  const fll = pointGcj02(from)
  const tll = pointGcj02(to)
  if (!fll || !tll) {
    return 'https://uri.amap.com/search?city=wuhan&keyword=' + encodeURIComponent(toName) + '&callnative=0'
  }
  const mode = from.area !== to.area ? 'ride' : 'walk'
  return `https://uri.amap.com/navigation?from=${fll[0]},${fll[1]},${encodeURIComponent(from.name)}&to=${tll[0]},${tll[1]},${encodeURIComponent(to.name)}&mode=${mode}&coordinate=gaode&callnative=0`
}
