// Show live detected visitor count in the header pill, trigger a non-blocking
// walk-up greeting banner (and optional welcome TTS when auto-read is enabled),
// and show the attract screen when the hall stays empty.
const POLL_MS=2000
const FRESH_MS=15000          // no new "updated" value for this long = sensor gone
const ATTRACT_EMPTY_MS=45000
const RETREAT_EMPTY_MS=90000  // after a visitor left, wait longer before attracting
const QUIET_MS=45000          // never cover a screen somebody is touching
const CONFIRM_POLLS=2         // one sample never flips a state: Haar flickers
const GREET_COOLDOWN_MS=60000 // avoid repeated welcome banners during normal interaction

const $=q=>document.querySelector(q)
let seen=false, hadVisitor=false
let lastAction=Date.now()
let lastGreetAt=0
let idleSince=Date.now()
let stamp=null, stampAt=Date.now()
let herePolls=0, awayPolls=0
let toastTimer=0

const layer=document.createElement('div')
layer.id='greet'
layer.className='greet greet-attract'
layer.hidden=true
layer.innerHTML='<div class="greetcard"><img src="orange.svg" alt=""><p class="greetline">欢迎使用武理校园助手</p><p class="greethint">摄像头已就绪 · 走近或轻触屏幕唤醒小橙</p></div>'
document.body.append(layer)

const toast=document.createElement('div')
toast.id='welcome-toast'
toast.setAttribute('role','status')
toast.hidden=true
document.body.append(toast)

function updatePill(state){
 const pill=$('#presence-pill')
 if(!pill)return
 if(!state||state.available!==true){
   pill.hidden=true
   return
 }
 const count=Math.max(0,Number(state.count||0))
 pill.hidden=false
 pill.classList.toggle('active',count>0)
 pill.querySelector('span').textContent=count>0?`当前有 ${count} 位访客`:'小橙待命中'
}

function timeSlot(){
 const h=new Date().getHours()
 if(h<11)return ['早上好','greet-morning']
 if(h<14)return ['中午好','greet-noon']
 if(h<18)return ['下午好','greet-afternoon']
 return ['晚上好','greet-evening']
}

let toastAction=null
function showToast(text,duration=6200,action=null){
 toastAction=action
 toast.textContent=text
 toast.classList.toggle('has-action',Boolean(action))
 toast.hidden=false
 clearTimeout(toastTimer)
 toastTimer=setTimeout(()=>{toast.hidden=true;toastAction=null},duration)
}

async function tryFaceGreet(salute){
 try{
  const ctrl=new AbortController(),t=setTimeout(()=>ctrl.abort(),2600)
  const r=await fetch('/face/greet',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}',signal:ctrl.signal})
  clearTimeout(t)
  if(!r.ok)return null
  const data=await r.json()
  if(!data?.matched||!data.student)return null
  document.dispatchEvent(new CustomEvent('hall:face-adopt',{detail:data}))
  const stu=data.student
  const ready=Array.isArray(data.ready_tickets)?data.ready_tickets:[]
  if(ready.length){
   const firstBiz=ready[0].biz||'证件申办'
   showToast(`${salute}，${stu.name}同学！您有 ${ready.length} 笔「${firstBiz}」已可领取，点击查看电子领证凭证 ›`,9500,()=>
    document.dispatchEvent(new CustomEvent('hall:service',{detail:{kind:'进度查询',preset:'__face__'}})))
  }else if(data.active_count>0){
   showToast(`${salute}，${stu.name}同学！已自动刷脸登录，您有 ${data.active_count} 笔办理中工单（点击查看）›`,7800,()=>
    document.dispatchEvent(new CustomEvent('hall:service',{detail:{kind:'进度查询',preset:'__face__'}})))
  }else{
   showToast(`${salute}，${stu.name}同学！已为您刷脸登录，办理校园卡、学生证或宿舍报修将自动填表。`,7200,null)
  }
  return data
 }catch{return null}
}

function welcomeVisitor(state){
 const now=Date.now()
 if(now-lastGreetAt<GREET_COOLDOWN_MS)return
 lastGreetAt=now
 const count=Math.max(1,Number(state.count||1))
 const [salute,voiceKey]=timeSlot()
 showToast(count>1
   ?`${salute}！欢迎各位同学，可直接语音提问或点击屏幕办理。`
   :`${salute}！我是小橙，可直接语音咨询或刷脸填表。`)
 // Speak welcome greeting only when the visitor/kiosk enabled auto-audio.
 if($('#audio')?.getAttribute('aria-pressed')==='true'){
   try{
     const audio=new Audio('/voice/'+voiceKey)
     audio.play().catch(()=>{})
   }catch{}
 }
 // When a single visitor walks up and no modal is open, try silent NPU face greeting!
 if(count===1&&!document.querySelector('dialog[open]')){
   tryFaceGreet(salute)
 }
}

function showAttract(){
 document.body.classList.add('greet-wait')
 layer.hidden=false
 toast.hidden=true
 const prompt=$('#prompt')
 if(prompt&&prompt.open)prompt.close()
}
function clear(){
 layer.hidden=true
 document.body.classList.remove('greet-wait')
}
function forget(){
 seen=false
 herePolls=awayPolls=0
 idleSince=0
 updatePill(null)
 clear()
}
const emptyFor=()=>idleSince?Math.max(0,Date.now()-idleSince):0

function apply(state){
 const now=Date.now()
 if(!state||state.available!==true)return forget()
 if(state.updated!==stamp){
   stamp=state.updated
   stampAt=now
 }
 if(now-stampAt>FRESH_MS)return forget()
 updatePill(state)
 const here=Number(state.count||0)>0||state.state==='present'
 if(here){
   herePolls+=1
   awayPolls=0
 }else{
   awayPolls+=1
   herePolls=0
 }
 if(herePolls>=CONFIRM_POLLS){
   const wasHidden=!layer.hidden
   if(wasHidden)clear()
   if(!seen&&(wasHidden||hadVisitor===false||emptyFor()>10000))welcomeVisitor(state)
   hadVisitor=true
   seen=true
   idleSince=0
   return
 }
 if(awayPolls<CONFIRM_POLLS)return
 if(seen||!idleSince)idleSince=now
 seen=false
 if(!layer.hidden)return
 if(emptyFor()<(hadVisitor?RETREAT_EMPTY_MS:ATTRACT_EMPTY_MS))return
 if(now-lastAction<QUIET_MS)return
 showAttract()
}
async function read(){
 const control=new AbortController(),timer=setTimeout(()=>control.abort(),1500)
 try{
   const res=await fetch('presence',{cache:'no-store',signal:control.signal})
   return res.ok?await res.json():null
 }catch{return null}
 finally{clearTimeout(timer)}
}
async function poll(){
 if(document.hidden)return
 apply(await read())
 const prompt=$('#prompt')
 if(!layer.hidden&&prompt?.open)prompt.close()
}
layer.addEventListener('click',()=>{
 if(layer.hidden)return
 lastAction=Date.now()
 clear()
})
toast.addEventListener('click',()=>{
 const fn=toastAction
 toastAction=null
 toast.hidden=true
 if(fn)fn()
})
for(const type of ['pointerdown','keydown','input','wheel','touchmove'])
 document.addEventListener(type,()=>{lastAction=Date.now()},{passive:true})
document.addEventListener('click',e=>{
 if(e.target?.closest?.('#reset,#leave'))clear()
})
document.addEventListener('visibilitychange',()=>{stampAt=Date.now()})
poll()
setInterval(poll,POLL_MS)
