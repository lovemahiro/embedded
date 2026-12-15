let track,ctx,proc,src,timer,parts=[],recording=false,busy=false,play,speechToken=0,controller,playBtn
// One live, user-granted stream for a single form. Detached and muted
// between utterances. Automatic turns may never request permission.
let conversation=null,followUp=null,rearm,playLimit
const status=text=>{document.querySelector('#handsFree span').textContent=text}
export function continueVoice(notice,done){
 if(!track||document.hidden)return
 conversation??={notice,done}
 document.querySelector('#handsFree').hidden=false
 status('连续对话 · 正在处理，收音暂停')
}
export function finishVoice(){
 if(conversation)cancelMic()
}
export function stopSpeech(){
 clearTimeout(playLimit)
 clearTimeout(rearm)
 if(followUp){followUp=null;finishVoice()}
 speechToken++
 controller?.abort()
 if(play){play.pause();URL.revokeObjectURL(play.src);play=null}
 if(playBtn){playBtn.textContent='朗读';playBtn=null}
}
export async function speak(index,btn,notice,follow=false){
 const cancel=playBtn===btn
 stopSpeech()
 if(cancel||recording)return
 if(follow&&conversation){
  followUp=conversation
  status('连续对话 · 追问结束后自动收音')
 }
 const token=speechToken
 playBtn=btn
 btn.textContent='停止'
 controller=new AbortController()
 const timeout=setTimeout(()=>controller?.abort(),30000)
 try{
   const r=await fetch('/voice/'+index,{signal:controller.signal})
   if(!r.ok)throw Error()
   const wav=await r.blob()
   if(token!==speechToken)return
   play=new Audio(URL.createObjectURL(wav))
   play.onended=()=>{
     if(token!==speechToken)return
     const next=followUp
     followUp=null
     stopSpeech()
     if(!next||next!==conversation)return
     // Let the loudspeaker tail decay before reconnecting the input.
     followUp=next
     rearm=setTimeout(()=>{
       followUp=null
       if(next!==conversation)return
       if(document.hidden||!btn.isConnected||!document.querySelector('#create:disabled')){
        finishVoice();return
       }
       mic(next.notice,next.done,true)
     },320)
   }
   play.onerror=()=>{
    if(token===speechToken){stopSpeech();notice('朗读中断，请点麦克风继续。')}
   }
   playLimit=setTimeout(()=>{if(token===speechToken)stopSpeech()},45000)
   await play.play()
 }catch(error){
   if(token===speechToken){stopSpeech();notice(error.name==='NotAllowedError'?'浏览器限制了播放，请点「朗读」重试。':'朗读暂不可用，请查看文字说明。')}
 }finally{clearTimeout(timeout)}
}
const secondsLimit=15
let clock, upload, preview, peak=0

function toPCM(chunks,rate,gain){
 const data=new Float32Array(chunks.reduce((n,a)=>n+a.length,0))
 let offset=0
 for(const chunk of chunks){data.set(chunk,offset);offset+=chunk.length}
 const pcm=new Int16Array(Math.min(16000*secondsLimit,Math.floor(data.length/rate)))
 for(let i=0;i<pcm.length;i++){
   let sum=0,count=0
   for(let j=Math.floor(i*rate);j<Math.floor((i+1)*rate);j++){sum+=data[j];count++}
   pcm[i]=Math.round(32767*Math.max(-1,Math.min(1,gain*sum/(count||1))))
 }
 return pcm
}

// Send only new samples. A delayed preview must never replace the final text.
function startPreview(rate){
 const caption=document.querySelector('#caption')
 const key=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('')
 const abort=new AbortController()
 let sent=0,waiting=false,stopped=false
 caption.hidden=false
 caption.textContent='实时字幕 · 等待说话'
 const ticker=setInterval(async()=>{
   if(waiting||parts.length===sent||peak<0.002)return
   waiting=true
   const batch=parts.slice(sent)
   sent=parts.length
   const timeout=setTimeout(()=>abort.abort(),3500)
   try{
     const response=await fetch('/listen/partial',{method:'POST',signal:abort.signal,
       headers:{'Content-Type':'audio/pcm','X-Utterance':key},
       body:toPCM(batch,rate,Math.min(6,Math.max(1,0.04/peak)))})
     if(!response.ok)throw Error()
     const result=await response.json()
     if(!stopped&&result.text){
       caption.textContent='预览 · '+result.text
       caption.scrollTop=caption.scrollHeight
     }
   }catch{
     clearInterval(ticker)
     if(!stopped)caption.textContent='实时字幕暂不可用，录音结束后仍会识别'
   }finally{waiting=false;clearTimeout(timeout)}
 },550)
 return {key,stop(){stopped=true;clearInterval(ticker);abort.abort()}}
}

function panel(title='',hint='',live=false){
 const box=document.querySelector('#listening'),button=document.querySelector('#mic')
 box.hidden=!title
 box.querySelector('#caption').hidden=true
 box.querySelector('#caption').textContent=''
 box.classList.toggle('capturing',live)
 box.querySelector('strong').textContent=title
 box.querySelector('small').textContent=hint
 box.querySelector('#level').hidden=!live
 box.querySelector('#remaining').textContent=live?'剩余 15 秒':''
 box.querySelector('i').style.transform='scaleX(0)'
 button.classList.toggle('live',live)
 button.setAttribute('aria-pressed',String(live))
 button.setAttribute('aria-label',live?'结束收音':button.title)
 button.disabled=!!title&&!live
 document.querySelector('#audio').disabled=!!title
}
function releaseInput(){
 clearTimeout(rearm)
 conversation=followUp=null
 document.querySelector('#handsFree').hidden=true
 track?.getTracks().forEach(t=>t.stop())
 ctx?.close()
 track=ctx=null
}
function end(keep=false){
 preview?.stop();preview=null
 clearInterval(clock)
 panel()
 clearTimeout(timer)
 if(proc)proc.onaudioprocess=null
 proc?.disconnect()
 src?.disconnect()
 proc=src=null
 if(keep)track?.getAudioTracks().forEach(t=>{t.enabled=false})
 else releaseInput()
 recording=false
 document.querySelector('#mic').classList.remove('live')
}
let session=0,remote=null,opening=null
// Android may hide the document while the native permission sheet is open.
// Never connect the microphone to the processing graph until the page is visible.
function waitForForeground(signal){
 if(!document.hidden||signal.aborted)return Promise.resolve()
 return new Promise(resolve=>{
   function wake(){
     if(document.hidden&&!signal.aborted)return
     document.removeEventListener('visibilitychange',wake)
     signal.removeEventListener('abort',wake)
     resolve()
   }
   document.addEventListener('visibilitychange',wake)
   signal.addEventListener('abort',wake)
 })
}
const boardCall=(action,id,signal)=>fetch('/board-mic/'+action,{
 method:'POST',headers:{'X-Hall-Request':id},signal,keepalive:action!=='start'
})
export function cancelMic(reason){
 if(reason==='hidden'&&opening){
   track?.getAudioTracks().forEach(t=>{t.enabled=false})
   return false
 }
 opening?.abort()
 opening=null
 session++
 upload?.abort()
 if(remote){
   const old=remote
   remote=null
   old.abort.abort()
   boardCall('cancel',old.id).catch(()=>{})
 }
 end();parts=[];busy=false
 return true
}
async function boardMic(notice,done){
 if(remote){
   if(!recording)return
   const current=remote
   recording=false
   clearTimeout(timer)
   document.querySelector('#mic').classList.remove('live')
   notice('香橙派正在识别…',true)
   try{await boardCall('stop',current.id)}catch{}
   return
 }
 stopSpeech()
 const id=Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,'0')).join('')
 const abort=new AbortController()
 remote={id,abort}
 recording=true
 const button=document.querySelector('#mic')
 button.classList.add('live')
 notice('请对着香橙派的麦克风说话。再点一次结束，最长 8 秒。',true)
 timer=setTimeout(()=>{
   if(remote?.id!==id)return
   recording=false
   button.classList.remove('live')
   notice('香橙派正在识别…',true)
 },8000)
 const timeout=setTimeout(()=>abort.abort(),28000)
 try{
   const response=await boardCall('start',id,abort.signal)
   if(remote?.id!==id)return
   if(!response.ok){
     notice(({403:'这台电脑尚未获准使用香橙派麦克风，请核对电脑的局域网 IP。',409:'麦克风正在使用，请稍后再试。',503:'语音模型还没准备好，请稍后再试。'})[response.status]||'录音失败，请检查香橙派上的摄像头麦克风。')
     return
   }
   const result=await response.json()
   if(remote?.id!==id)return
   if(result.text){if(!done(result.text))notice(result.corrected?'已按校园词表校正，请核对后发送。':'已转成文字，请确认后发送。')}
   else notice('没有听清，请靠近香橙派的麦克风重试。')
 }catch{
   if(remote?.id===id)notice('无法连接香橙派语音服务，请重试。')
 }finally{
   clearTimeout(timeout)
   if(remote?.id===id){remote=null;end()}
 }
}
export async function mic(notice,done,automatic=false){
 if(location.protocol!=='https:'&&!['127.0.0.1','localhost'].includes(location.hostname))return boardMic(notice,done)
 if(busy){
   // A second gesture may be required to resume audio, not to request a new stream.
   if(opening&&track&&ctx&&!document.hidden)ctx.resume().catch(()=>{})
   return
 }
 if(!window.isSecureContext||!navigator.mediaDevices?.getUserMedia){
   notice('浏览器无法访问麦克风，请检查设备权限。');return
 }
 const here=session
 if(!recording){
   if(automatic&&(!conversation||!track||document.hidden||ctx?.state!=='running'||track.getAudioTracks()[0]?.readyState!=='live')){
     finishVoice()
     notice('连续对话已暂停，请点麦克风继续。')
     return
   }
   // Tapping the microphone during a prompt intentionally skips its tail.
   followUp=null
   stopSpeech()
   notice()
   panel('正在打开麦克风','首次使用请点「允许」，看到收音提示后再说话。')
   busy=true
   const pending=opening=new AbortController()
   try{
     // Start the audio context during the tap, before the permission prompt.
     const audio=ctx??=new AudioContext()
     audio.resume().catch(()=>{})
     timer=setTimeout(()=>{
       if(session===here){
         cancelMic()
         notice('麦克风启动超时，请确认已授权并使用系统浏览器重试。')
       }
     },60000)
     const stream=track||await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,noiseSuppression:true,echoCancellation:true,autoGainControl:true}})
     if(session!==here){stream.getTracks().forEach(t=>t.stop());return}
     track=stream
     const input=stream.getAudioTracks()[0]
     input.enabled=false
     input.onended=()=>{
       if(track===stream){cancelMic();notice('麦克风已断开，请重新开启。')}
     }
     do{
       await waitForForeground(pending.signal)
       if(session!==here)return
       if(audio.state!=='running'){
         const prompt=setTimeout(()=>{
           if(session!==here||opening!==pending)return
           panel('麦克风已授权','请再点一下麦克风，继续本次收音。')
           document.querySelector('#mic').disabled=false
         },800)
         try{await audio.resume()}finally{clearTimeout(prompt)}
       }
       if(session!==here)return
     }while(document.hidden)
     if(audio.state!=='running'||input.readyState==='ended')throw new Error('Audio unavailable')
     clearTimeout(timer)
     opening=null
     input.enabled=true
     src=ctx.createMediaStreamSource(stream)
     proc=ctx.createScriptProcessor(4096,1,1)
     parts=[]
     peak=0
     let voiced=0,quiet=0,noise=0.002
     const meter=document.querySelector('#level i')
     const hint=document.querySelector('#listening small')
     proc.onaudioprocess=e=>{
       if(!recording || here!==session)return
       const samples=e.inputBuffer.getChannelData(0).slice()
       parts.push(samples)
       let energy=0
       for(const value of samples)energy+=value*value
       const seconds=samples.length/ctx.sampleRate
       const rms=Math.sqrt(energy/samples.length)
       peak=Math.max(peak,rms)
       meter.style.transform='scaleX('+Math.min(1,Math.log10(1+rms*450)/1.8)+')'
       hint.textContent=stream.getAudioTracks()[0].muted?'麦克风已静音，请检查系统设置。':
         peak<0.002?'还没检测到声音，请靠近麦克风说话。':'已检测到声音，停顿后自动结束，或点红色方块。'
       if(rms<noise*2)noise=0.92*noise+0.08*rms
       if(rms>Math.min(0.025,Math.max(0.004,noise*2.8))){voiced+=seconds;quiet=0}
       else quiet+=seconds
       if(voiced>0.28 && quiet>1.65){
         clearTimeout(timer)
         timer=setTimeout(()=>mic(notice,done),0)
       }
     }
     src.connect(proc);proc.connect(ctx.destination)
     recording=true
     if(conversation)status('连续对话 · 正在收音')
     panel('正在收音','请说话，点红色方块结束。',true)
     preview=startPreview(ctx.sampleRate/16000)
     const start=performance.now()
     clock=setInterval(()=>{
       const elapsed=performance.now()-start
       document.querySelector('#remaining').textContent='剩余 '+Math.max(0,secondsLimit-Math.floor(elapsed/1000))+' 秒'
       if(!parts.length&&elapsed>1200)hint.textContent='尚未收到音频，请检查麦克风是否被其他应用占用。'
     },200)
     timer=setTimeout(()=>{
       if(here!==session||!recording)return
       if(conversation&&voiced<0.28){
        cancelMic()
        notice('没有听到回答，已结束收音。点麦克风可以继续。')
       }else mic(notice,done)
     },secondsLimit*1000)
   }catch(error){
     if(session===here){
       end()
       notice(({NotAllowedError:'没有麦克风权限，请在浏览器网站设置和系统权限中允许录音。',NotReadableError:'麦克风被占用，请关闭其他录音应用后重试。',NotFoundError:'未找到麦克风，请检查音频设备。'})[error.name]||'麦克风启动失败，请换用系统浏览器重试。')
     }
   }
   finally{if(session===here){opening=null;busy=false}}
   return
 }
 busy=true
 const rate=ctx.sampleRate/16000,key=preview?.key||''
 end(true)
 if(conversation)status('连续对话 · 正在识别，收音暂停')
 panel('正在复核语音','收音已暂停，正在识别本次回答。')
 let answered=false
 try{
   if(!parts.length){notice('没有收到音频，请等音量条出现后再说话，或检查麦克风权限。');return}
   const pcm=toPCM(parts,rate,Math.min(6,Math.max(1,0.04/peak)))
   parts=[]
   if(pcm.length<5000){notice('录音太短，请等到「正在收音」后说完一句话。');return}
   if(peak<0.0003){notice('麦克风没有收到声音，请检查静音、权限或蓝牙耳机。');return}
   const abort=upload=new AbortController(), limit=setTimeout(()=>abort.abort(),30000)
   let r
   try{r=await fetch('/listen',{method:'POST',body:pcm,headers:{'Content-Type':'audio/pcm','X-Utterance':key},signal:abort.signal})}
   finally{clearTimeout(limit)}
   if(here!==session)return
   if(!r.ok){
     notice(({403:'语音入口未授权，请用平板专用 HTTPS 链接重新打开。',400:'录音格式不兼容，请换用系统浏览器。',503:'香橙派语音服务繁忙，请稍后重试。'})[r.status]||'语音请求失败，请检查网络。')
     return
   }
   const result=await r.json()
   if(here!==session)return
   if(result.text){
    if(conversation&&/^(停止对话|结束对话|停止收音|关闭麦克风|退出语音)[。！]?$/.test(result.text.trim())){
     notice('连续对话已结束，已保留表单。');return
    }
    answered=done(result.text)
    if(!answered)notice(result.corrected?'已按校园词表校正，请核对后发送。':'已转成文字，请确认后发送。')
   }
   else notice(peak<0.006?'收到了音频，但音量偏低，请靠近麦克风。':'收到了声音，但未识别出文字。请用普通话再说一次。')
 }catch(error){if(here===session)notice(error.name==='AbortError'?'识别超时，请检查 Tailscale 连接后重试。':'无法连接语音服务，请检查网络。')}
 finally{
   if(here===session){
     busy=false;upload=null;panel();parts=[]
     if(!answered||!conversation)releaseInput()
   }
 }
}
