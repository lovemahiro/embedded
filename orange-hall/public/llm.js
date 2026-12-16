import {icon} from './icons.js'
import {speak,stopSpeech} from './voice.js'

const esc=s=>String(s??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
let pending
document.addEventListener('hall:leave',()=>pending?.abort())

function attachVoiceButton(voiceKey){
 const who=document.querySelector('.who')
 if(!who||!voiceKey)return
 let btn=document.querySelector('#read')
 if(!btn){
   btn=document.createElement('button')
   btn.id='read'
   btn.innerHTML=`${icon('sound')}<span>朗读</span>`
   who.append(btn)
   btn.onclick=()=>{if(!btn.disabled)speak(btn.dataset.index,btn.querySelector('span'),()=>{})}
 }
 btn.dataset.index=voiceKey
 btn.disabled=false
}

function renderRagMeta(replyEl,body){
 replyEl.querySelector('.rag-meta')?.remove()
 const box=document.createElement('div')
 box.className='rag-meta'
 const badge=body.mode==='guide'
   ?'<span class="rag-badge guide">AI 校园建议 · 本地未收录具体细则，请以校方通知为准</span>'
   :body.mode==='rag'
     ?`<span class="rag-badge">本地知识库 RAG · ${esc(body.model||'AI')}</span>`
     :'<span class="rag-badge">本地楼栋办事处目录</span>'
 const srcs=(body.sources||[]).slice(0,4).map(s=>`<span class="rag-src">${esc(s.title)}</span>`).join('')
 box.innerHTML=badge+(srcs?`<div class="rag-sources">${srcs}</div>`:'')
 replyEl.append(box)
}

async function enhance({q,expected,manual,history,onAnswer}){
 const replyEl=document.querySelector('.reply')
 const article=document.querySelector('.reply > p:first-child')
 if(!replyEl||!article)return
 const tools=document.querySelector('.qwen-tools')
 const read=document.querySelector('#read')
 const button=tools?.querySelector('button'),status=tools?.querySelector('span')
 const original=article.textContent, voice=read?.dataset.index
 pending?.abort()
 const control=new AbortController()
 pending=control
 const timer=setTimeout(()=>control.abort(),32000)
 if(button)button.disabled=true
 if(read)read.disabled=true
 if(status)status.textContent='正在检索并生成回答，原文可直接查看'
 else if(!expected){
   article.dataset.fallback=original
   article.textContent='正在检索校内办事处与知识库…'
 }
 let body
 try{
   const res=manual
     ?await fetch('ask?q='+encodeURIComponent(q),{signal:control.signal,cache:'no-store'})
     :await fetch('ask',{
       method:'POST',signal:control.signal,headers:{'Content-Type':'application/json'},
       body:JSON.stringify({q,source:'web',history:Array.isArray(history)?history:[]})
     })
   if(res.ok)body=await res.json()
 }catch{
   // Keep the guide or fallback text on timeout or transport failure.
 }finally{
   clearTimeout(timer)
   if(pending===control){
     pending=null
     if(read)read.disabled=false
     if(button)button.disabled=false
   }
 }
 if(!article.isConnected)return

 // Branch A: Enhancing an existing catalog FAQ (keeps original toggle behavior)
 if(expected){
   if(!tools?.isConnected||document.querySelector('#brief')!==button)return
   if(body?.mode!=='llm'||!body.answer?.trim()||!body.voice||body.sources?.[0]?.id!==expected){
     status.textContent=body?.mode==='busy'?'千问忙碌，已保留原文':
       body?.mode==='catalog'?'请按指南原文办理':'未生成匹配的摘要，已保留原文'
     return
   }
   if(body.building_key)window.hallMap?.showPoint?.(body.building_key)
   const display=short=>{
     stopSpeech()
     article.textContent=short?body.answer:original
     if(read)read.dataset.index=short?body.voice:voice
     button.textContent=short?'查看指南原文':'查看千问解答'
     status.textContent=short?'千问结合本地资料解答 · 办理以原文为准':'办事指南原文'
     onAnswer?.(article.textContent)
     button.onclick=()=>display(!short)
   }
   display(true)
   return
 }

 // Branch B: Open-ended Hybrid Office/Vector RAG or Campus Soft Guide
 if(body&&['rag','catalog','guide'].includes(body.mode)&&body.answer?.trim()){
   article.textContent=body.answer
   onAnswer?.(body.answer)
   renderRagMeta(replyEl,body)
   if(body.voice)attachVoiceButton(body.voice)
   if(body.building_key)window.hallMap?.showPoint?.(body.building_key)
 }else{
   article.textContent=article.dataset.fallback||original
 }
}

document.addEventListener('hall:answered',({detail})=>{
 detail.pending=enhance(detail).catch(()=>{})
})
