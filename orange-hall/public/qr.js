// Zero-dependency offline QR Code generator (ISO/IEC 18004, Byte mode, EC Level M, V1-V12).
// Renders crisp inline SVG paths so it works under strict CSP (default-src 'self').

// [version, dataCodewords, ecPerBlock, [[count, dataPerBlock], ...], alignmentCenters]
const SPECS = [
  [1, 16, 10, [[1, 16]], []],
  [2, 28, 16, [[1, 28]], [6, 18]],
  [3, 44, 26, [[1, 44]], [6, 22]],
  [4, 64, 18, [[2, 32]], [6, 26]],
  [5, 86, 24, [[2, 43]], [6, 30]],
  [6, 108, 16, [[4, 27]], [6, 34]],
  [7, 124, 18, [[4, 31]], [6, 22, 38]],
  [8, 154, 22, [[2, 38], [2, 39]], [6, 24, 42]],
  [9, 182, 22, [[3, 36], [2, 37]], [6, 26, 46]],
  [10, 216, 26, [[4, 43], [1, 44]], [6, 28, 50]],
  [11, 254, 30, [[1, 50], [4, 51]], [6, 30, 54]],
  [12, 290, 22, [[6, 36], [2, 37]], [6, 32, 58]],
]

const EXP = new Uint8Array(512)
const LOG = new Uint8Array(256)
for (let i = 0, x = 1; i < 255; i++) {
  EXP[i] = x
  LOG[x] = i
  x = (x << 1) ^ (x & 0x80 ? 0x11d : 0)
}
for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255]

function gfMul(a, b) {
  return a && b ? EXP[LOG[a] + LOG[b]] : 0
}

function rsGenerator(degree) {
  let poly = [1]
  for (let i = 0; i < degree; i++) {
    const next = new Array(poly.length + 1).fill(0)
    const root = EXP[i]
    for (let j = 0; j < poly.length; j++) {
      next[j] ^= poly[j]
      next[j + 1] ^= gfMul(poly[j], root)
    }
    poly = next
  }
  return poly
}

function rsRemainder(data, ecLen) {
  const gen = rsGenerator(ecLen)
  const out = new Uint8Array(ecLen)
  for (let i = 0; i < data.length; i++) {
    const factor = data[i] ^ out[0]
    out.copyWithin(0, 1)
    out[ecLen - 1] = 0
    for (let j = 0; j < ecLen; j++) out[j] ^= gfMul(gen[j + 1], factor)
  }
  return out
}

function bch(data, poly, bits) {
  let r = data << bits
  const top = 1 << (bits + Math.floor(Math.log2(poly)))
  let p = poly
  while ((p << 1) <= top) p <<= 1
  for (let shift = Math.floor(Math.log2(r)) - Math.floor(Math.log2(poly)); shift >= 0; shift--) {
    if (r & (1 << (shift + Math.floor(Math.log2(poly))))) r ^= poly << shift
  }
  return (data << bits) | r
}

function formatBits(mask) {
  // EC Level M = 00
  return bch(mask & 7, 0x537, 10) ^ 0x5412
}

function versionBits(version) {
  return bch(version, 0x1f25, 12)
}

function encodeData(bytes) {
  const spec = SPECS.find(([v, cap]) => {
    const headerBits = 4 + (v >= 10 ? 16 : 8)
    return Math.ceil((headerBits + bytes.length * 8) / 8) <= cap
  })
  if (!spec) throw new Error('QR payload too long')
  const [version, dataCap, ecLen, groups] = spec
  const bits = []
  const push = (val, len) => {
    for (let i = len - 1; i >= 0; i--) bits.push((val >> i) & 1)
  }
  push(0b0100, 4) // Byte mode
  push(bytes.length, version >= 10 ? 16 : 8)
  for (const b of bytes) push(b, 8)
  const capBits = dataCap * 8
  push(0, Math.min(4, capBits - bits.length))
  while (bits.length % 8) bits.push(0)
  const codewords = []
  for (let i = 0; i < bits.length; i += 8) {
    let v = 0
    for (let j = 0; j < 8; j++) v = (v << 1) | bits[i + j]
    codewords.push(v)
  }
  for (let pad = 0; codewords.length < dataCap; pad++) {
    codewords.push(pad & 1 ? 0x11 : 0xec)
  }
  const dataBlocks = []
  const ecBlocks = []
  let offset = 0
  for (const [count, size] of groups) {
    for (let i = 0; i < count; i++) {
      const slice = codewords.slice(offset, offset + size)
      offset += size
      dataBlocks.push(slice)
      ecBlocks.push(rsRemainder(slice, ecLen))
    }
  }
  const stream = []
  const maxData = Math.max(...dataBlocks.map(b => b.length))
  for (let i = 0; i < maxData; i++) {
    for (const block of dataBlocks) if (i < block.length) stream.push(block[i])
  }
  for (let i = 0; i < ecLen; i++) {
    for (const block of ecBlocks) stream.push(block[i])
  }
  return {spec, stream}
}

const MASKS = [
  (r, c) => (r + c) % 2 === 0,
  (r) => r % 2 === 0,
  (_, c) => c % 3 === 0,
  (r, c) => (r + c) % 3 === 0,
  (r, c) => (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0,
  (r, c) => ((r * c) % 2) + ((r * c) % 3) === 0,
  (r, c) => (((r * c) % 2) + ((r * c) % 3)) % 2 === 0,
  (r, c) => (((r + c) % 2) + ((r * c) % 3)) % 2 === 0,
]

function buildMatrix(spec, stream) {
  const [version, , , , align] = spec
  const n = 17 + version * 4
  const mod = Array.from({length: n}, () => new Uint8Array(n))
  const fn = Array.from({length: n}, () => new Uint8Array(n))
  const setFn = (r, c, v) => {
    if (r >= 0 && r < n && c >= 0 && c < n) {
      mod[r][c] = v ? 1 : 0
      fn[r][c] = 1
    }
  }
  // Finder patterns + separators
  for (const [fr, fc] of [[0, 0], [0, n - 7], [n - 7, 0]]) {
    for (let dr = -1; dr <= 7; dr++) {
      for (let dc = -1; dc <= 7; dc++) {
        const inside = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6
        const dark = inside && (Math.max(Math.abs(dr - 3), Math.abs(dc - 3)) !== 2)
        setFn(fr + dr, fc + dc, dark)
      }
    }
  }
  // Timing patterns
  for (let i = 8; i < n - 8; i++) {
    setFn(6, i, i % 2 === 0)
    setFn(i, 6, i % 2 === 0)
  }
  // Alignment patterns (skip only the 3 corners overlapping finder patterns)
  for (let ri = 0; ri < align.length; ri++) {
    for (let ci = 0; ci < align.length; ci++) {
      if ((ri === 0 && ci === 0) || (ri === 0 && ci === align.length - 1) || (ri === align.length - 1 && ci === 0)) continue
      const r = align[ri], c = align[ci]
      for (let dr = -2; dr <= 2; dr++) {
        for (let dc = -2; dc <= 2; dc++) {
          setFn(r + dr, c + dc, Math.max(Math.abs(dr), Math.abs(dc)) !== 1)
        }
      }
    }
  }
  // Reserve format info + dark module
  for (let i = 0; i <= 8; i++) {
    if (!fn[8][i]) setFn(8, i, 0)
    if (!fn[i][8]) setFn(i, 8, 0)
  }
  for (let i = 0; i < 8; i++) {
    setFn(8, n - 1 - i, 0)
    setFn(n - 1 - i, 8, 0)
  }
  setFn(n - 8, 8, 1)
  // Version info for V7+
  if (version >= 7) {
    const vb = versionBits(version)
    for (let i = 0; i < 18; i++) {
      const bit = (vb >> i) & 1
      const a = Math.floor(i / 3)
      const b = n - 11 + (i % 3)
      setFn(a, b, bit)
      setFn(b, a, bit)
    }
  }
  // Place data bits zigzag
  let bitIdx = 0
  const totalBits = stream.length * 8
  for (let right = n - 1; right >= 1; right -= 2) {
    if (right === 6) right = 5
    const upward = ((n - 1 - right) >> 1) % 2 === 0
    for (let step = 0; step < n; step++) {
      const r = upward ? n - 1 - step : step
      for (let k = 0; k < 2; k++) {
        const c = right - k
        if (fn[r][c]) continue
        const dark = bitIdx < totalBits ? (stream[bitIdx >> 3] >> (7 - (bitIdx & 7))) & 1 : 0
        mod[r][c] = dark
        bitIdx++
      }
    }
  }
  const writeFormat = (grid, mask) => {
    const fb = formatBits(mask)
    for (let i = 0; i < 6; i++) grid[8][i] = (fb >> (14 - i)) & 1
    grid[8][7] = (fb >> 8) & 1
    grid[8][8] = (fb >> 7) & 1
    grid[7][8] = (fb >> 6) & 1
    for (let i = 0; i < 6; i++) grid[5 - i][8] = (fb >> (5 - i)) & 1
    for (let i = 0; i < 8; i++) grid[8][n - 1 - i] = (fb >> i) & 1
    for (let i = 0; i < 7; i++) grid[n - 1 - i][8] = (fb >> (14 - i)) & 1
    grid[n - 8][8] = 1
  }
  const penalty = (grid) => {
    let score = 0
    // Rule 1: runs of 5+
    for (let r = 0; r < n; r++) {
      let runR = 1, runC = 1
      for (let c = 1; c < n; c++) {
        if (grid[r][c] === grid[r][c - 1]) {
          runR++
          if (runR === 5) score += 3
          else if (runR > 5) score += 1
        } else runR = 1
        if (grid[c][r] === grid[c - 1][r]) {
          runC++
          if (runC === 5) score += 3
          else if (runC > 5) score += 1
        } else runC = 1
      }
    }
    // Rule 2: 2x2 blocks
    for (let r = 0; r < n - 1; r++) {
      for (let c = 0; c < n - 1; c++) {
        const v = grid[r][c]
        if (v === grid[r][c + 1] && v === grid[r + 1][c] && v === grid[r + 1][c + 1]) score += 3
      }
    }
    // Rule 4: balance
    let dark = 0
    for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) dark += grid[r][c]
    score += Math.floor(Math.abs((dark * 100) / (n * n) - 50) / 5) * 10
    return score
  }
  let best = null, bestScore = Infinity
  for (let m = 0; m < 8; m++) {
    const grid = mod.map((row, r) => {
      const out = new Uint8Array(n)
      for (let c = 0; c < n; c++) out[c] = fn[r][c] ? row[c] : (row[c] ^ (MASKS[m](r, c) ? 1 : 0))
      return out
    })
    writeFormat(grid, m)
    const s = penalty(grid)
    if (s < bestScore) {
      bestScore = s
      best = grid
    }
  }
  return best
}

export function qrMatrix(text) {
  const bytes = new TextEncoder().encode(String(text || ''))
  const {spec, stream} = encodeData(bytes)
  return buildMatrix(spec, stream)
}

export function qrSvg(text, label = '二维码') {
  const grid = qrMatrix(text)
  const n = grid.length
  const pad = 4
  const size = n + pad * 2
  const parts = []
  for (let r = 0; r < n; r++) {
    for (let c = 0; c < n; c++) {
      if (grid[r][c]) parts.push(`M${c + pad},${r + pad}h1v1h-1z`)
    }
  }
  const safe = String(label).replace(/[&<>"']/g, ch => '&#' + ch.charCodeAt(0) + ';')
  return `<svg class="qrcode" viewBox="0 0 ${size} ${size}" role="img" aria-label="${safe}" shape-rendering="crispEdges"><rect width="${size}" height="${size}" fill="#fff"/><path fill="#132238" d="${parts.join('')}"/></svg>`
}
