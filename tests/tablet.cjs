// Use with an isolated test server, like browser.cjs.
const {chromium}=require('playwright-core')
const assert=require('node:assert/strict')
async function run(){
 const browser=await chromium.launch({channel:process.env.CHANNEL||'msedge',headless:true})
 try{
  for(const [width,height] of [[768,1024],[820,1180],[1024,1366],[1024,768],[1280,800],[960,600],[800,1280],[1180,820]]){
   const p=await browser.newPage({viewport:{width,height},hasTouch:true,isMobile:true})
   p.setDefaultTimeout(3500)
   const errors=[]
   p.on('pageerror',e=>errors.push(e.message))
   await p.goto(process.argv[2])
   await p.waitForSelector('#questions button')
   if(process.env.SNAP)await p.screenshot({path:process.env.SNAP+'/'+width+'-'+height+'.png',animations:'disabled'})
   const info=await p.evaluate(()=>({
    width:document.body.scrollWidth,
    overflow:document.querySelector('#content').scrollHeight-document.querySelector('#content').clientHeight,
    campus:Math.round(document.querySelector('[data-area=jh]').getBoundingClientRect().height),
    send:document.querySelector('#send').getBoundingClientRect().height
   }))
   console.log(width,height,info)
   assert.equal(info.width,width)
   assert.ok(info.campus>=44)
   assert.equal(info.overflow,0)
   assert.ok(info.send>=44)
   await p.tap('#questions button[data-f="6"]')
   await p.tap('.dest')
   await p.waitForSelector('#map.big')
   await p.tap('[data-zoom="1"]')
   await p.tap('[data-zoom="0"]')
   await p.tap('#maptoggle')
   await p.tap('[data-area="jh"]')
   await p.waitForSelector('[data-area="jh"][aria-pressed=true]')
   await p.tap('#query')
   await p.fill('#query','学生证补办材料')
   await p.setViewportSize({width,height:390})
   await p.waitForSelector('body.typing')
   const rect=await p.locator('#send').boundingBox()
   assert.ok(rect.y+rect.height<=390)
   await p.tap('#send')
   await p.setViewportSize({width,height})
   await p.waitForSelector('.poi[data-poi="lide"][aria-pressed=true]')
   await p.tap('[data-tab=book]')
   await p.fill('#filter','退宿')
   await p.tap('.list button')
   await p.waitForSelector('.reply')
   assert.match(await p.innerText('.question'),/退宿/)
   assert.deepEqual(errors,[])
   await p.close()
  }
 }finally{await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
