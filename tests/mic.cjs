// Use only synthetic speech and a test instance with a working /listen.
const {chromium}=require('playwright-core')
const assert=require('node:assert/strict')
const path=require('node:path')
async function test(){
 const [url,wav,expected]=process.argv.slice(2)
 assert.ok(url&&wav&&expected,'Supply URL, synthetic WAV file and expected transcript')
 const browser=await chromium.launch({channel:process.env.CHANNEL||'msedge',args:[
   '--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream',
   '--use-file-for-fake-audio-capture='+path.resolve(wav)+'%noloop'
 ]})
 try{
   const page=await browser.newPage({hasTouch:true,isMobile:true,viewport:{width:1024,height:768}})
   await page.goto(url)
   await page.waitForSelector('#questions button')
   const captions=[]
   page.on('response', async r=>{
     if(r.url().endsWith('/listen/partial')&&r.ok()){
       const data=await r.json().catch(()=>null)
       if(data?.text)captions.push(data.text)
     }
   })
   await page.tap('#mic')
   await page.waitForSelector('#listening.capturing')
   await page.waitForFunction(()=>document.querySelector('#level i').style.transform!=='scaleX(0)')
   await page.waitForSelector('#notice:not([hidden])',{timeout:45000})
   assert.equal(await page.inputValue('#query'),expected,await page.innerText('#notice'))
   assert.ok(await page.isHidden('#listening'))
   assert.ok(await page.isEnabled('#mic'))
   if(process.env.CHECK_CAPTIONS)assert.ok(captions.length,'expected non-empty interim captions')
   console.log('partial responses:',captions.length)
   console.log('PASS recording, level display, automatic stop and transcript')
 }finally{await browser.close()}
}
test().catch(e=>{console.error(e);process.exitCode=1})
