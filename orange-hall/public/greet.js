// Presence-driven greeting for the hall tablet. Reads /presence (written by
// presence.py) and layers three states over the existing page: an attract
// screen while the hall stays empty, a short hello when a visitor arrives, and
// the normal interface otherwise. Visual only: the board has no audio output.
//
// Everything here is clock-independent on purpose. The board has no RTC and no
// NTP, so a phone or laptop on the LAN may sit minutes away from the sensor's
// clock. Timestamps from the state file are therefore only compared for
// *change*; every duration below is measured with the local clock alone.
const POLL_MS=2000
const FRESH_MS=15000       // no new "updated" value for this long = sensor gone
const ATTRACT_EMPTY_MS=45000
const RETREAT_EMPTY_MS=90000  // after a visitor left, wait longer before attracting
const QUIET_MS=45000       // never cover a screen somebody is touching
const GREET_MS=4200
const CONFIRM_POLLS=2      // one sample never flips a state: Haar flickers
const IDLE_HINT='轻触屏幕，小橙在这里帮你查材料、找窗口'
const SOLO_HINT='我是小橙，可以帮你查材料、找窗口'
const MANY_HINT='请依次上前，小橙一个一个帮你们办'

const $=q=>document.querySelector(q)
let mode='normal', seen=false, everGreeted=false
let lastAction=Date.now(), hideTimer=0
let idleSince=Date.now()   // local clock; 0 while somebody stands here
let stamp=null, stampAt=Date.now()   // change detector for the sensor heartbeat
let herePolls=0, awayPolls=0

const layer=document.createElement('div')
layer.id='greet'
layer.className='greet'
layer.hidden=true
layer.innerHTML='<div class="greetcard"><img src="orange.svg" alt=""><p class="greetline"></p><p class="greethint"></p></div>'
document.body.append(layer)
const line=layer.querySelector('.greetline'),hint=layer.querySelector('.greethint')

function partOfDay(hour=new Date().getHours()){
 if(hour<11)return '早上好'
 if(hour<18)return '下午好'
 return '晚上好'
}
function paint(text,tip){
 line.textContent=text
 hint.textContent=tip
 hint.hidden=!tip
}
// The attract layer is the only one that takes input; the hello floats above a
// page that stays usable, so a tap during those four seconds is never lost.
function showAttract(){
 clearTimeout(hideTimer)
 mode='attract'
 document.body.classList.add('greet-wait')
 layer.className='greet greet-attract'
 layer.hidden=false
 paint('欢迎来到校园服务大厅',IDLE_HINT)
 const prompt=$('#prompt')
 if(prompt&&prompt.open)prompt.close()
}
function showGreeting(count){
 clearTimeout(hideTimer)
 mode='greet'
 everGreeted=true
 document.body.classList.remove('greet-wait')
 layer.className='greet greet-hello'
 layer.hidden=false
 paint(`${partOfDay()}${count>1?'，欢迎各位':'，欢迎'}！`,count>1?MANY_HINT:SOLO_HINT)
 hideTimer=setTimeout(()=>{
   if(mode!=='greet')return
   mode='normal'
   layer.hidden=true
 },GREET_MS)
}
function clear(){
 clearTimeout(hideTimer)
 mode='normal'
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
   if(mode==='attract')clear()
   if(!seen)showGreeting(Math.max(1,Number(state.count||0)))
   seen=true
   idleSince=0
   return
 }
 if(awayPolls<CONFIRM_POLLS)return   // a single flickering sample changes nothing
 if(seen||!idleSince)idleSince=now   // the empty stretch starts now
 seen=false
 if(mode!=='normal')return
 if(emptyFor()<(everGreeted?RETREAT_EMPTY_MS:ATTRACT_EMPTY_MS))return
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
 if(mode==='attract'&&prompt?.open)prompt.close()
}
// A tap on the attract layer only wakes the screen; the second tap reaches the
// button underneath. Same event types as app.js so both idle clocks agree.
layer.addEventListener('click',()=>{
 if(mode!=='attract')return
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
