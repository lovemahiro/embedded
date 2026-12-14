// Simulate Android's permission dialog hiding the page, using a fake microphone.
const {chromium}=require('playwright-core')
const assert=require('node:assert/strict')
async function test(){
 const browser=await chromium.launch({channel:process.env.CHANNEL||'msedge',
   args:['--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream']})
 try{
  for(const mode of ['grant-hidden','grant-visible','resume','deny','reset']){
   const page=await browser.newPage({hasTouch:true,isMobile:true,viewport:{width:1024,height:768}})
   page.setDefaultTimeout(3500)
   await page.addInitScript(()=>{
    let hidden=false
    Object.defineProperty(document,'hidden',{get:()=>hidden})
    window.hide=value=>{
     hidden=value
     document.dispatchEvent(new Event('visibilitychange'))
    }
    const media=navigator.mediaDevices
    const original=media.getUserMedia.bind(media)
    window.requests=0
    media.getUserMedia=async options=>{
     requests++
     const stream=await original(options)
     window.audioTrack=stream.getAudioTracks()[0]
     return new Promise((resolve,reject)=>{
      window.grant=()=>resolve(stream)
      window.deny=()=>{audioTrack.stop();reject(new DOMException('blocked','NotAllowedError'))}
      hide(true)
     })
    }
   })
   await page.goto(process.argv[2])
   await page.waitForSelector('#questions button')
   if(mode==='resume')await page.evaluate(()=>{
     const real=AudioContext.prototype.resume
     let unlock
     const locked=new Promise(resolve=>{unlock=resolve})
     let calls=0
     Object.defineProperty(AudioContext.prototype,'state',{get:()=>calls<3?'suspended':'running'})
     AudioContext.prototype.resume=function(){
       if(++calls<3)return locked
       unlock()
       return real.call(this)
     }
   })
   await page.tap('#mic')
   await page.waitForFunction(()=>document.hidden)
   if(mode==='reset'){
    await page.evaluate(()=>{hide(false);document.querySelector('#reset').click();grant()})
    await page.waitForFunction(()=>audioTrack.readyState==='ended')
    assert.ok(await page.isHidden('#listening'))
   }else if(mode==='deny'){
    await page.evaluate(()=>{deny();hide(false)})
    await page.waitForSelector('#notice:not([hidden])')
    assert.match(await page.innerText('#notice'),/权限/)
   }else{
    if(mode==='grant-hidden'){
     await page.evaluate(()=>grant())
     await page.waitForTimeout(150)
     assert.ok(await page.evaluate(()=>audioTrack.readyState==='live'&&!audioTrack.enabled),'retain grant with capture disabled')
     await page.evaluate(()=>hide(false))
    }else await page.evaluate(()=>{hide(false);grant()})
    if(mode==='resume'){
     await page.waitForSelector('#listening strong:text("麦克风已授权")')
     await page.tap('#mic')
    }
    await page.waitForSelector('#listening.capturing')
    assert.ok(await page.evaluate(()=>audioTrack.enabled))
    await page.evaluate(()=>{hide(true);hide(false)})
    assert.equal(await page.evaluate(()=>audioTrack.readyState),'ended')
    assert.match(await page.innerText('#notice'),/中断/)
   }
   assert.equal(await page.evaluate(()=>requests),1)
   assert.ok(await page.isEnabled('#mic'))
   console.log('PASS',mode)
   await page.close()
  }
 }finally{await browser.close()}
}
test().catch(e=>{console.error(e);process.exitCode=1})
