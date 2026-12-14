let track,ctx,proc,src,timer,parts=[],recording=false,busy=false,play,speechToken=0,controller,playBtn
export function stopSpeech(){
 speechToken++
 controller?.abort()
 if(play){play.pause();URL.revokeObjectURL(play.src);play=null}
 if(playBtn){playBtn.textContent='朗读';playBtn=null}
}
export async function speak(index,btn,notice){
 const cancel=playBtn===btn
 stopSpeech()
 if(cancel||recording)return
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
   play.onended=()=>{if(token===speechToken)stopSpeech()}
   await play.play()
 }catch(error){
   if(token===speechToken){stopSpeech();notice(error.name==='NotAllowedError'?'浏览器限制了播放，请点「朗读」重试。':'朗读暂不可用，请查看文字说明。')}
 }finally{clearTimeout(timeout)}
}
function end(){
 clearTimeout(timer)
 proc?.disconnect()
 src?.disconnect()
 track?.getTracks().forEach(t=>t.stop())
 ctx?.close()
 proc=src=track=ctx=null
 recording=false
 document.querySelector('#mic').classList.remove('live')
}
let session=0,remote=null
const boardCall=(action,id,signal)=>fetch('/board-mic/'+action,{
 method:'POST',headers:{'X-Hall-Request':id},signal,keepalive:action!=='start'
})
export function cancelMic(){
 session++
 if(remote){
   const old=remote
   remote=null
   old.abort.abort()
   boardCall('cancel',old.id).catch(()=>{})
 }
 end();parts=[];busy=false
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
   if(result.text){done(result.text);notice('已转成文字，请确认后发送。')}
   else notice('没有听清，请靠近香橙派的麦克风重试。')
 }catch{
   if(remote?.id===id)notice('无法连接香橙派语音服务，请重试。')
 }finally{
   clearTimeout(timeout)
   if(remote?.id===id){remote=null;end()}
 }
}
export async function mic(notice,done){
 if(location.protocol!=='https:'&&!['127.0.0.1','localhost'].includes(location.hostname))return boardMic(notice,done)
 if(busy)return
 if(!window.isSecureContext||!navigator.mediaDevices?.getUserMedia){
   notice('浏览器无法访问麦克风，请检查设备权限。');return
 }
 const here=session
 if(!recording){
   stopSpeech()
   busy=true
   try{
     const stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,noiseSuppression:true,echoCancellation:true}})
     if(session!==here){stream.getTracks().forEach(t=>t.stop());return}
     track=stream
     ctx=new AudioContext()
     await ctx.resume()
     if(session!==here)return
     src=ctx.createMediaStreamSource(stream)
     proc=ctx.createScriptProcessor(4096,1,1)
     parts=[]
     let voiced=0,quiet=0
     proc.onaudioprocess=e=>{
       if(!recording || here!==session)return
       const samples=e.inputBuffer.getChannelData(0).slice()
       parts.push(samples)
       let energy=0
       for(const value of samples)energy+=value*value
       const seconds=samples.length/ctx.sampleRate
       if(energy/samples.length>0.00016){voiced+=seconds;quiet=0}
       else quiet+=seconds
       if(voiced>0.28 && quiet>1.1){
         clearTimeout(timer)
         timer=setTimeout(()=>mic(notice,done),0)
       }
     }
     src.connect(proc);proc.connect(ctx.destination)
     recording=true
     document.querySelector('#mic').classList.add('live')
     notice('正在听，请说普通话。再点麦克风结束，最长 8 秒。',true)
     timer=setTimeout(()=>mic(notice,done),8000)
   }catch{if(session===here){end();notice('无法使用麦克风，请检查授权和设备，或直接打字。')}}
   finally{if(session===here)busy=false}
   return
 }
 busy=true
 const rate=ctx.sampleRate/16000
 end()
 notice('正在本机识别…',true)
 try{
   const data=new Float32Array(parts.length*4096)
   parts.forEach((a,i)=>data.set(a,i*4096))
   parts=[]
   const pcm=new Int16Array(Math.min(128000,Math.floor(data.length/rate)))
   for(let i=0;i<pcm.length;i++){
     let sum=0,count=0
     for(let j=Math.floor(i*rate);j<Math.floor((i+1)*rate);j++){sum+=data[j];count++}
     pcm[i]=Math.round(32767*Math.max(-1,Math.min(1,sum/(count||1))))
   }
   if(pcm.length<5000){notice('录音太短，请再试一次。');return}
   const abort=new AbortController(), limit=setTimeout(()=>abort.abort(),16000)
   let r
   try{r=await fetch('/listen',{method:'POST',body:pcm,headers:{'Content-Type':'audio/pcm'},signal:abort.signal})}
   finally{clearTimeout(limit)}
   if(!r.ok)throw Error()
   const result=await r.json()
   if(here!==session)return
   if(result.text){done(result.text);notice('已转成文字，请确认后发送。')}
   else notice('没有听清，请靠近麦克风重试，或打字咨询。')
 }catch{if(here===session)notice('语音识别暂不可用，请使用文字输入。')}
 finally{if(here===session)busy=false}
}
