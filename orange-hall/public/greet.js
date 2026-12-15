// Show the idle screen only when the hall is empty. On arrival, return
// directly to the active page without covering it with a greeting.
// Everything here is clock-independent on purpose. The board has no RTC and no
// NTP, so a phone or laptop on the LAN may sit minutes away from the sensor's
// clock. Timestamps from the state file are therefore only compared for
// *change*; every duration below is measured with the local clock alone.
const POLL_MS=2000
const FRESH_MS=15000       // no new "updated" value for this long = sensor gone
const ATTRACT_EMPTY_MS=45000
const RETREAT_EMPTY_MS=90000  // after a visitor left, wait longer before attracting
const QUIET_MS=45000       // never cover a screen somebody is touching
const CONFIRM_POLLS=2      // one sample never flips a state: Haar flickers

const $=q=>document.querySelector(q)
let seen=false, hadVisitor=false
let lastAction=Date.now()
let idleSince=Date.now()   // local clock; 0 while somebody stands here
let stamp=null, stampAt=Date.now()   // change detector for the sensor heartbeat
let herePolls=0, awayPolls=0

const layer=document.createElement('div')
layer.id='greet'
layer.className='greet greet-attract'
layer.hidden=true
layer.innerHTML='<div class="greetcard"><img src="orange.svg" alt=""><p class="greetline">欢迎使用武理校园助手</p><p class="greethint">轻触屏幕，小橙在这里帮你查材料、找地点</p></div>'
document.body.append(layer)

function showAttract(){
 document.body.classList.add('greet-wait')
 layer.hidden=false
 const prompt=$('#prompt')
 if(prompt&&prompt.open)prompt.close()
}
function clear(){
 layer.hidden=true
 document.body.classList.remove('greet-wait')
}
// No answer we can trust (no sensor, dead camera, stalled file): show nothing.
function forget(){
 seen=false
 herePolls=awayPolls=0
 idleSince=0                // unknown, not "empty"
 clear()
}
const emptyFor=()=>idleSince?Math.max(0,Date.now()-idleSince):0

function apply(state){
 const now=Date.now()
 if(!state||state.available!==true)return forget()
 // The sensor rewrites "updated" every sample. Comparing the value, never the
 // clock, keeps two machines with different clocks in agreement.
 if(state.updated!==stamp){
   stamp=state.updated
   stampAt=now
 }
 if(now-stampAt>FRESH_MS)return forget()
 const here=Number(state.count||0)>0||state.state==='present'
 if(here){
   herePolls+=1
   awayPolls=0
 }else{
   awayPolls+=1
   herePolls=0
 }
 if(herePolls>=CONFIRM_POLLS){
   if(!layer.hidden)clear()
   hadVisitor=true
   seen=true
   idleSince=0
   return
 }
 if(awayPolls<CONFIRM_POLLS)return   // a single flickering sample changes nothing
 if(seen||!idleSince)idleSince=now   // the empty stretch starts now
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
 // A stale "still need help?" dialog would sit on the attract screen; drop it.
 const prompt=$('#prompt')
 if(!layer.hidden&&prompt?.open)prompt.close()
}
// A tap on the attract layer only wakes the screen; the second tap reaches the
// button underneath. Same event types as app.js so both idle clocks agree.
layer.addEventListener('click',()=>{
 if(layer.hidden)return
 lastAction=Date.now()
 clear()
})
for(const type of ['pointerdown','keydown','input','wheel','touchmove'])
 document.addEventListener(type,()=>{lastAction=Date.now()},{passive:true})
document.addEventListener('click',e=>{
 if(e.target?.closest?.('#reset,#leave'))clear()
})
// Coming back from a hidden tab must not look like a stalled sensor.
document.addEventListener('visibilitychange',()=>{stampAt=Date.now()})
poll()
setInterval(poll,POLL_MS)
