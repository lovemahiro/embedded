import {stopSpeech} from './voice.js'

let pending
document.addEventListener('hall:leave',()=>pending?.abort())

async function enhance({q,expected,manual}){
 const tools=document.querySelector('.qwen-tools')
 const article=document.querySelector('.reply > p:first-child')
 const read=document.querySelector('#read')
 if(!tools||!article||!read||!expected)return
 const button=tools.querySelector('button'),status=tools.querySelector('span')
 const original=article.textContent, voice=read.dataset.index
 pending?.abort()
 const control=new AbortController()
 pending=control
 const timer=setTimeout(()=>control.abort(),30000)
 button.disabled=read.disabled=true
 status.textContent='正在提炼，原文可直接查看'
 let body
 try{
   // Directory clicks were counted at selection time. Do not count them twice.
   const res=manual?await fetch('ask?q='+encodeURIComponent(q),{signal:control.signal,cache:'no-store'}):
     await fetch('ask',{method:'POST',signal:control.signal,headers:{'Content-Type':'application/json'},
       body:JSON.stringify({q,source:'web'})})
   if(res.ok)body=await res.json()
 }catch{
   // Keep the guide and its audio available on timeout or transport failure.
 }finally{
   clearTimeout(timer)
   if(pending===control){
     pending=null
     read.disabled=button.disabled=false
   }
 }
 if(!tools.isConnected||document.querySelector('#brief')!==button)return
 if(body?.mode!=='llm'||!body.answer?.trim()||!body.voice||body.sources?.[0]?.id!==expected){
   status.textContent=body?.mode==='busy'?'千问忙碌，已保留原文':
     body?.mode==='catalog'?'请按指南原文办理':'未生成匹配的摘要，已保留原文'
   return
 }
 function display(short){
   stopSpeech()
   article.textContent=short?body.answer:original
   read.dataset.index=short?body.voice:voice
   button.textContent=short?'查看指南原文':'查看千问摘要'
   status.textContent=short?'千问摘要 · 办理以原文为准':'办事指南原文'
   button.onclick=()=>display(!short)
 }
 display(true)
}

document.addEventListener('hall:answered',({detail})=>{
 detail.pending=enhance(detail).catch(()=>{})
})
