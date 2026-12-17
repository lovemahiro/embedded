/* Guided flow view for the front desk: 补办校园卡 (public/flows.json).
 *
 * The desk must work exactly as before when this layer is unavailable, so
 * every entry point degrades to "do nothing" instead of raising: no flow
 * document -> no entry button, no window.hallMap -> no route button failure.
 * Nothing but the step number is ever stored on the device.
 */
import {icon} from './icons.js'
import {stopSpeech, cancelMic} from './voice.js'

const STORE = 'hall-flow-'      // + flow id; the stored value is a step number
const FLOW_FILE = 'flows.json'

const $ = (q, root = document) => root.querySelector(q)
const content = $('#content')
const composer = $('#composer')
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';')
const narrow = () => matchMedia('(max-width: 800px)').matches

let index = null       // [{id,title,summary,step_count}] as served by /flow
let flow = null        // the open flow document, or null when the desk is shown
let step = 1           // current step number, 1-based
let resume = false     // opened on a remembered step, so offer 从头开始
let saved = null       // the page as it was before the flow opened
let loading = false    // one request at a time, so double clicks do nothing
let places = null      // catalog snapshot, used for the place name only
const checked = new Map()  // "step:index" -> ticked material, memory only

/* ---------- storage: the step number and nothing else ---------- */

function store() {
  try { return window.localStorage } catch { return null }
}

function remembered(id, total) {
  const box = store()
  if (!box) return 0
  try {
    const value = parseInt(box.getItem(STORE + id) || '', 10)
    return Number.isInteger(value) && value > 1 && value <= total ? value : 0
  } catch { return 0 }
}

function remember(id, value) {
  const box = store()
  if (!box) return
  try {
    if (value > 1) box.setItem(STORE + id, String(value))
    else box.removeItem(STORE + id)
  } catch { /* a full or blocked store only costs the resume */ }
}

function forget(id) {
  const box = store()
  if (!box) return
  try { box.removeItem(STORE + id) } catch { /* nothing to clean up */ }
}

/* ---------- talking to the server ---------- */

function flowUrl(id) {
  return 'flow/' + encodeURIComponent(id)
}

/** Fire-and-forget event. A failed write must never disturb the visitor. */
function report(id, value, action) {
  try {
    fetch(flowUrl(id) + '/event', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({step: value, action}),
      keepalive: true
    }).catch(() => {})
  } catch { /* no fetch, no statistics */ }
}

function list(value) {
  const rows = Array.isArray(value?.flows) ? value.flows : []
  return rows.filter(row => row?.id && row?.title && Number(row?.step_count) > 0)
}

/** Short flow list. Falls back to the static file when /flow is missing. */
async function fetchIndex() {
  try {
    const res = await fetch('flow')
    if (res.ok) {
      const rows = list(await res.json())
      if (rows.length) return rows
    }
  } catch { /* offline or old server: try the static file */ }
  try {
    const res = await fetch(FLOW_FILE)
    if (!res.ok) return []
    return list(await res.json())
  } catch { return [] }
}

/** Full flow document. Falls back to the static file when /flow/<id> fails. */
async function fetchFlow(id) {
  try {
    const res = await fetch(flowUrl(id))
    if (res.ok) {
      const body = await res.json()
      if (Array.isArray(body?.steps) && body.steps.length) return body
    }
  } catch { /* fall through to the static file */ }
  try {
    const res = await fetch(FLOW_FILE)
    if (!res.ok) return null
    const body = await res.json()
    const found = (Array.isArray(body?.flows) ? body.flows : []).find(row => row?.id === id)
    return Array.isArray(found?.steps) && found.steps.length ? found : null
  } catch { return null }
}

/* ---------- small helpers ---------- */

function placeName(id) {
  try {
    places = places || JSON.parse($('#catalog').textContent || '{}')
    return places.places?.find(row => row.id === id)?.name || ''
  } catch { return '' }
}

/** Short status line in the existing #notice element, then it clears itself. */
function notify(text) {
  const box = $('#notice')
  if (!box) return
  box.textContent = text
  box.hidden = false
  clearTimeout(notify.timer)
  notify.timer = setTimeout(() => {
    if (box.textContent === text) box.hidden = true
  }, 5200)
}

/* ---------- the entry button on the home screen ---------- */

function entry() {
  if (!index?.length) return ''
  const first = index[0]
  return `<button class="flowentry" data-flow="open" data-flow-id="${esc(first.id)}">
   <span class="sym s0">${icon('card')}</span>
   <span class="flowtext"><b>${esc(first.title)}</b><em>${esc(first.summary)}</em></span>
   <span class="flowtag">${Number(first.step_count)} 步</span>${icon('next')}</button>`
}

/** Insert the entry on the home screen only, and only once. */
function keepEntry() {
  if (!index?.length || flow) return
  if (!content.querySelector('.welcome')) return
  if (content.querySelector('[data-flow="open"]')) return
  const anchor = content.querySelector('.popular')
  if (!anchor) return
  anchor.insertAdjacentHTML('afterbegin', entry())
}

/* ---------- the flow view ---------- */

function paint() {
  const total = flow.steps.length
  const item = flow.steps[step - 1]
  const materials = Array.isArray(item.materials) ? item.materials : []
  const ticks = materials.map((name, position) => {
    const on = checked.get(step + ':' + position) ? ' checked' : ''
    return `<label class="flowmat"><input type="checkbox" data-mat="${position}"${on}><span>${esc(name)}</span></label>`
  }).join('')
  const bars = flow.steps.map(row =>
    `<span class="${row.n <= step ? 'on' : ''}"></span>`).join('')
  const place = item.place
    ? `<div class="flowplace"><span>${esc(placeName(item.place))}</span>
      <button class="flowgoto" data-flow="map">${icon('map')}查看办理地点</button></div>`
    : ''
  const selfPreset = flow.id === 'card-replace'
    ? (step === 1 ? '校园卡挂失' : step === 3 ? '校园卡补办' : '')
    : ''
  const selfAct = selfPreset
    ? `<div class="flowself-wrap"><button class="flowself" data-flow="self" data-preset="${esc(selfPreset)}">${icon('face')}刷脸在线提交「${esc(selfPreset)}」工单</button></div>`
    : ''
  content.scrollTop = 0
  content.innerHTML = `<div class="flow" aria-label="${esc(flow.title)}流程">
 <div class="flowhead"><div><h2>${esc(flow.title)}</h2><p class="flowsub">第 ${step} 步 / 共 ${total} 步</p></div>
  <button class="flowquit" data-flow="exit">${icon('close')}退出流程</button></div>
 <div class="flowbar" role="progressbar" aria-valuemin="1" aria-valuemax="${total}" aria-valuenow="${step}" aria-label="流程进度">${bars}</div>
 ${resume ? `<div class="flowresume"><span>已回到上次的第 ${step} 步。</span><button data-flow="restart">从头开始</button></div>` : ''}
 <div class="flowcard">
  <h3><span class="flown">${step}</span>${esc(item.title)}</h3>
  <p class="flowdetail">${esc(item.detail)}</p>
  ${materials.length ? `<div class="flowmats"><b>这一步要带</b>${ticks}</div>` : ''}
  ${place}
  ${selfAct}
  ${item.tip ? `<p class="flowtip">${icon('info')}<span>${esc(item.tip)}</span></p>` : ''}
 </div>
 <div class="flownav"><button class="flowback" data-flow="back"${step <= 1 ? ' disabled' : ''}>${icon('back')}上一步</button>
  <button class="flownext" data-flow="${step >= total ? 'finish' : 'next'}">${step >= total ? '完成' : '下一步'}${step >= total ? '' : icon('next')}</button></div>
 <p class="flownote">${icon('info')}<span>${esc(flow.notice)}</span></p>
</div>`
}

/** Silence dictation and playback before the flow takes over the screen. */
function hush() {
  try {
    stopSpeech()
    cancelMic()
  } catch { /* a silent voice layer must never block the flow */ }
}

async function open(id) {
  if (flow || loading) return
  loading = true
  const body = await fetchFlow(id)
  loading = false
  if (!body) return    // no document: the desk stays exactly as it was
  hush()
  flow = body
  saved = {html: content.innerHTML, top: content.scrollTop, composer: composer.hidden}
  document.body?.classList.add('flow-open')
  composer.hidden = true
  const stored = remembered(flow.id, flow.steps.length)
  step = stored || 1
  resume = Boolean(stored)
  paint()
  report(flow.id, step, 'enter')
}

/** Leave the flow and put the previous screen back, as it was. */
function close(reason) {
  if (!flow) return
  const id = flow.id
  if (reason !== 'finish') report(id, step, 'exit')
  forget(id)
  flow = null
  step = 1
  resume = false
  checked.clear()
  document.body?.classList.remove('flow-open')
  try { window.hallMap?.openMap(false) } catch { /* no map layer */ }
  if (saved) {
    content.innerHTML = saved.html
    content.scrollTop = saved.top
    composer.hidden = saved.composer
    saved = null
  }
}

function finish() {
  report(flow.id, step, 'finish')
  close('finish')
  notify('流程已走完。领卡后记得按提示激活。')
}

/** Hand the destination to the existing map, without touching the chat state. */
function showRoute() {
  const id = flow?.steps?.[step - 1]?.place
  if (!id) return
  try {
    const api = window.hallMap
    if (!api || typeof api.setRoute !== 'function') {
      notify('地图暂不可用，请参考本步骤的地点说明。')
      return
    }
    api.setRoute(id)
    if (narrow() && typeof api.openMap === 'function') api.openMap(true)
  } catch { /* a broken map must never break the flow view */ }
}

function advance() {
  if (step >= flow.steps.length) return
  step += 1
  resume = false
  remember(flow.id, step)
  paint()
  report(flow.id, step, 'advance')
}

function back() {
  if (step <= 1) return
  step -= 1
  resume = false
  remember(flow.id, step)
  paint()
  report(flow.id, step, 'back')
}

function restart() {
  resume = false
  step = 1
  remember(flow.id, 1)
  paint()
  report(flow.id, step, 'enter')
}

/* ---------- wiring ---------- */

function act(name, button) {
  if (name === 'open') return open(button.dataset.flowId || index?.[0]?.id)
  if (!flow) return
  if (name === 'map') return showRoute()
  if (name === 'self') {
    const preset = button.dataset.preset || '校园卡补办'
    close('exit')
    document.dispatchEvent(new CustomEvent('hall:service', {detail: {kind: '证件申办', preset}}))
    return
  }
  if (name === 'exit') return close('exit')
  if (name === 'restart') return restart()
  if (name === 'back') return back()
  if (name === 'next') return advance()
  if (name === 'finish') return finish()
  return undefined
}

content.addEventListener('click', event => {
  const button = event.target.closest('[data-flow]')
  if (!button || !content.contains(button)) return
  act(button.dataset.flow, button)
})

content.addEventListener('change', event => {
  const box = event.target.closest('[data-mat]')
  if (!box || !flow) return
  checked.set(step + ':' + box.dataset.mat, box.checked)
})

/** The desk re-renders #content on its own (home, answer, idle reset). */
function recheck() {
  if (!flow) return
  if (content.querySelector('.flow')) return
  // The page reset itself underneath us: drop the view quietly, keep no state.
  report(flow.id, step, 'exit')
  forget(flow.id)
  flow = null
  step = 1
  resume = false
  saved = null
  checked.clear()
  document.body?.classList.remove('flow-open')
  composer.hidden = false
}

function observe() {
  new MutationObserver(() => { recheck(); keepEntry() })
    .observe(content, {childList: true})
}

async function boot() {
  index = await fetchIndex()
  if (!index?.length) return    // no flow data: the desk is untouched
  observe()
  keepEntry()
}

boot().catch(() => { /* no guided flow, no error for the visitor */ })
