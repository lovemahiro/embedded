import {extract} from './fill.js'
import {speak,stopSpeech,finishVoice} from './voice.js'

// One instance per open form. Late replies must never affect a new visitor,
// a different claim, a submission in flight, or a manually edited field.
export function attachDialogue({root,kind,options,field,values,slots,notice}){
 const $=selector=>root.querySelector(selector)
 const keys=options.fields[kind],memo={}
 const panel=$('.speechTip'),send=$('#create'),turns=$('#turns')
 let pending,question,serial=0
 const auto=()=>document.querySelector('#audio').getAttribute('aria-pressed')==='true'
 function interrupt(){
  ++serial
  pending?.abort()
  pending=null
  stopSpeech()
  panel.removeAttribute('aria-busy')
 }
 function read(follow=false){
  if(question&&!pending&&root.isConnected&&!document.hidden&&document.querySelector('#listening').hidden)
   speak(question.voice,$('#readPrompt span'),notice,follow)
 }
 function promptKey(key){
  if(key==='宿舍位置'){
   if(memo.block&&!memo.unit)return '房间'
   if(memo.unit&&!memo.block)return '楼栋'
  }
  if(key==='预约时间'){
   if(memo.invalid||memo.date&&memo.time)return '无余位'
   if(memo.date)return '时刻'
   if(memo.time||memo.period)return '日期'
  }
  return key||'核对'
 }
 function show(talk=false,prefix=''){
  const missing=keys.filter(k=>!field(k).value.trim())
  const key=missing[0]
  if(!key)finishVoice()
  question=options.prompts[promptKey(key)]
  $('#next').textContent=prefix+question.text
  $('#filled').textContent=(keys.length-missing.length)+' / '+keys.length+' 项'
  send.disabled=!!key||!!pending
  for(const k of keys)field(k).closest('label').classList.toggle('asking',key===k)
  $('#readPrompt').disabled=!!pending
  if(talk){
   root.parentNode.scrollTop=0
   // The microphone callback clears its recording panel before the next microtask.
   const generation=serial
   if(auto())queueMicrotask(()=>{if(serial===generation&&auto())read(!!key)})
  }
 }
 function reset(){
  finishVoice();interrupt()
  for(const k of Object.keys(memo))delete memo[k]
  turns.replaceChildren()
  $('#conversation').hidden=true
  $('#heard').textContent=''
  show(true)
 }
 function edit(e){
  const k=e.target.name
  if(!keys.includes(k))return
  finishVoice();interrupt()
  if(k==='宿舍位置'){delete memo.block;delete memo.unit}
  if(k==='预约时间'||k==='办理窗口'){
   delete memo.date;delete memo.time;delete memo.period;delete memo.invalid
  }
  show()
 }
 $('.casegrid').oninput=edit
 $('.casegrid').onchange=edit
 $('#readPrompt').onclick=()=>{finishVoice();read()}
 function record(text){
  const li=document.createElement('li')
  li.textContent=text
  turns.append(li)
  while(turns.childElementCount>16)turns.firstElementChild.remove()
 }
 function apply(fields){
  for(const k of keys){
   const f=field(k)
   if(!(k in fields)||f.readOnly||f.disabled)continue
   if(kind==='失物招领'&&field('登记类型').value==='认领'&&k!=='特征说明')continue
   f.value=fields[k].slice(0,f.maxLength>0?f.maxLength:120)
   if(k==='办理窗口')slots()
  }
 }
 root.fill=async text=>{
  if(!text.trim()||!panel.isConnected)return
  interrupt()
  const here=serial,before=values()
  const {fields,need=[],focus,reply,skip}=extract(kind,text,options,before,memo)
  const asks=need.filter(k=>!field(k).readOnly)
  $('#heard').textContent='你说 · '+text
  $('#conversation').hidden=false
  $('#conversation').open=false
  record('你 · '+text)
  apply(fields)
  let source=''
  if(asks.length&&!skip){
   pending=new AbortController()
   panel.setAttribute('aria-busy','true')
   $('#next').textContent='小橙正在理解这句话…'
   send.disabled=$('#readPrompt').disabled=true
   const timer=setTimeout(()=>{if(serial===here)pending?.abort()},18000)
   let result
   try{
    const context=before.故障类型||before.物品||before.登记类型||''
    const r=await fetch('/tickets/interpret',{method:'POST',signal:pending.signal,
     headers:{'Content-Type':'application/json'},body:JSON.stringify({kind,missing:asks,focus,text:reply,context})})
    if(r.ok)result=await r.json()
   }catch{}finally{clearTimeout(timer)}
   if(serial!==here||!panel.isConnected)return
   pending=null
   panel.removeAttribute('aria-busy')
   const extra=result?.fields||{}
   const proposed={}
   for(const k of asks){
    if(extra[k]&&!field(k).value)proposed[k]=extra[k]
   }
   if(Object.keys(proposed).length)source=' · 千问提取了'+Object.keys(proposed).join('、')+'，请核对'
   // Retain a direct answer to an explicit free-text question when offline.
   if(!Object.keys(proposed).length&&!Object.keys(fields).length&&asks.includes(focus)&&
      ['故障描述','特征说明','办理事项','物品','地点'].includes(focus)&&!/[?？]|不知|不记得|不确定/.test(text)){
    proposed[focus]=reply
    source=' · 原话填入，请核对'
   }
   apply(proposed)
   Object.assign(fields,proposed)
  }
  if(!panel.isConnected||serial!==here)return
  $('#heard').textContent+=source
  const changed=Object.keys(fields).filter(k=>field(k).value&&before[k]!==field(k).value)
  const after=values()
  const partial=(!after.宿舍位置&&(memo.unit||memo.block))||(!after.预约时间&&(memo.date||memo.time||memo.invalid))
  let prefix=''
  if(changed.length&&keys.some(k=>!field(k).value))prefix='已填好'+changed.map(k=>k==='办理窗口'?'预约服务':k).join('、')+'。'
  else if(!changed.length&&!partial&&!skip)prefix=turns.childElementCount===1?'好的。':'还没听清。'
  show(true,prefix)
  record('小橙 · '+$('#next').textContent)
 }
 root.stopTurn=()=>{finishVoice();interrupt()}
 root.readPrompt=read
 show()
 return {reset,show,interrupt}
}
