// Isolate browser lifecycle from recognition quality. tests/tickets.cjs uses real ASR/TTS.
const {chromium}=require('playwright-core')
const assert=require('node:assert/strict')
async function run(){
 const browser=await chromium.launch({channel:process.env.CHANNEL||'msedge'})
 try{
  for(const action of ['stop','background','reset','typing','failure','spoken','silence','plain']){
   const p=await browser.newPage({hasTouch:true,viewport:{width:1024,height:768}})
   p.setDefaultTimeout(5500)
   const errors=[]
   p.on('pageerror',e=>errors.push(e.message))
   await p.addInitScript(()=>{
    window.grants=0
    window.Audio=class{
     play(){window.promptPlayer=this;return Promise.resolve()}
     pause(){}
    }
    navigator.mediaDevices.getUserMedia=async()=>{
     ++grants
     const context=new AudioContext(),output=context.createMediaStreamDestination()
     await context.resume()
     window.tone=()=>{
      const source=context.createOscillator()
      source.connect(output);source.start();source.stop(context.currentTime+.65)
     }
     window.track=output.stream.getAudioTracks()[0]
     tone()
     return output.stream
    }
   })
   let count=0
   await p.route('**/listen/partial',r=>r.fulfill({json:{text:''}}))
   await p.route('**/listen',r=>r.fulfill({json:{text:++count===1?(action==='plain'?'校园卡丢了怎么办':'我想报修'):'结束对话'}}))
   await p.route('**/voice/form-*',r=>r.fulfill({body:'test'}))
   await p.goto(process.argv[2])
   await p.waitForSelector('.services')
   await p.tap('#mic')
   await p.waitForSelector('#listening.capturing')
   await p.waitForTimeout(520)
   await p.tap('#mic') // finish the first sentence early
   if(action==='plain'){
    await p.waitForFunction(()=>document.querySelector('#query').value.length)
   }else{
    await p.waitForFunction(()=>window.promptPlayer)
    assert(await p.evaluate(()=>!track.enabled&&track.readyState==='live'))
    assert(await p.isHidden('#listening'))
    if(action==='stop')await p.tap('#endVoice')
    if(action==='typing')await p.focus('[name=宿舍位置]')
    if(action==='background')await p.evaluate(()=>{
     Object.defineProperty(document,'hidden',{value:true})
     document.dispatchEvent(new Event('visibilitychange'))
    })
    if(action==='failure')await p.evaluate(()=>promptPlayer.onerror())
    await p.evaluate(()=>promptPlayer.onended())
    if(action==='reset')await p.tap('#reset')
    if(action==='spoken'||action==='silence'){
     await p.waitForSelector('#listening.capturing')
     assert(await p.evaluate(()=>track.enabled))
     if(action==='spoken')await p.evaluate(()=>tone())
     await p.waitForFunction(()=>track.readyState==='ended',null,{timeout:18000})
    }
   }
   await p.waitForTimeout(480)
   assert.equal(await p.evaluate(()=>track.readyState),'ended',action)
   assert.equal(await p.evaluate(()=>grants),1)
   assert.equal(count,action==='spoken'?2:1)
   assert(await p.isHidden('#handsFree'))
   assert(await p.isHidden('#listening'))
   assert.deepEqual(errors,[])
   console.log('PASS',action)
   await p.close()
  }
 }finally{await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
