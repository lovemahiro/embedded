// Typed business queries get a grounded answer. Leave the rendered local
// answer in place on a timeout, mismatch, reset or navigation.
const TIMEOUT = 30000   // past this the visitor must not keep waiting
const WAITING = '小橙正在想…'

let pending

const esc = value => String(value ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';')

const box = () => document.querySelector('#content .reply')

function sourceLine(sources){
  const ids = (Array.isArray(sources) ? sources : [])
    .map(item => String(item && item.id || '')).filter(Boolean)
  return ids.length ? '参考 ' + ids.join('、') : ''
}

// Replace the prose of the reply with the model's answer, but keep the
// structured parts retrieval already produced: the route button and the
// material list stay, so the map and the checklist remain one tap away.
function decorate(target, body){
  const answer = String(body.answer || '').trim()
  if(!answer) return
  const keep = [...target.children].filter(node => node.matches('[data-action="map"],.material'))
  target.innerHTML = `<p>${esc(answer)}</p>
    <p class="llmsrc"><b>由小橙智能回答</b>${esc(sourceLine(body.sources))}</p>`
  keep.forEach(node => target.appendChild(node))
}

async function request(question, signal){
  const res = await fetch('ask', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({q: question, source: 'web'}),
    signal,
  })
  if(!res.ok) return null
  const body = await res.json()
  return body && typeof body === 'object' ? body : null
}

async function enhance(question, expected){
  pending?.abort()
  const target = box()
  if(!target) return
  const hint = document.createElement('p')
  hint.className = 'thinking'
  hint.setAttribute('role', 'status')
  hint.textContent = WAITING
  target.appendChild(hint)

  const control = new AbortController()
  pending = control
  const timer = setTimeout(() => control.abort(), TIMEOUT)
  let body = null
  try{
    body = await request(question, control.signal)
  }catch{
    body = null   // aborted or unreachable: keep the retrieval answer
  }finally{
    clearTimeout(timer)
  }

  // A new question, a reset or a navigation may have replaced the reply while
  // this request was in flight; dropping the answer is the only safe move.
  if(control !== pending || !target.isConnected || box() !== target) return
  hint.remove()
  if(!body || body.mode !== 'llm' || !body.answer) return
  if(!expected || body.sources?.[0]?.id!==expected || !body.voice)return
  const button=document.querySelector('#read')
  if(!button)return
  button.dataset.index=body.voice
  decorate(target, body)
}

document.addEventListener('hall:answered',({detail})=>{
  detail.pending=enhance(detail.q,detail.expected).catch(()=>{})
})
