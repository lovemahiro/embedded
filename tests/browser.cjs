// Run against an isolated test server. Browser questions write test statistics.
const {chromium}=require('playwright-core')
const assert=require('node:assert/strict')
const data=require('../orange-hall/public/hall.json')
async function run(){
 const url=process.argv[2]
 assert.ok(url,'provide isolated server URL')
 const browser=await chromium.launch({channel:process.env.CHANNEL||'msedge',headless:true,args:['--autoplay-policy=no-user-gesture-required']})
 try{
  const page=await browser.newPage()
  page.setDefaultTimeout(10000)
  const errors=[]
  page.on('pageerror',e=>errors.push(String(e)))
  let count=1
  await page.route('**/presence',route=>route.fulfill({json:{available:true,count,updated:Date.now()}}))
  await page.goto(url)
  await page.waitForSelector('#greet.greet-hello')
  count=0
  await page.waitForSelector('#greet',{state:'hidden'})
  console.log('PASS simulated NPU arrival and greeting dismissal')
  const send=async q=>{
   await page.fill('#query',q)
   await page.press('#query','Enter')
   await page.waitForFunction(t=>document.querySelector('.question')?.textContent===t,q)
  }
  for(const {id,name} of data.places){
   await send(name+'窗口怎么走')
   assert.equal(await page.getAttribute('.counter[aria-pressed=true]','data-id'),id)
   assert.ok((await page.innerText('.reply')).includes(id))
   assert.ok(await page.locator('#path polyline.trail').count())
  }
  console.log('PASS all 20 selected counters and drawn routes')
  await page.click('#reset')
  await page.click('#audio')
  const speech=page.waitForResponse(r=>r.url().includes('/voice/'),{timeout:45000})
  const reply=page.waitForResponse(r=>r.url().endsWith('/ask'),{timeout:30000})
  await send('我的饭卡不见了')
  const answer=await (await reply).json()
  assert.equal(answer.mode,'llm')
  const wav=await speech
  assert.ok(wav.url().endsWith('/voice/'+answer.voice))
  assert.equal((await wav.body()).toString('ascii',0,4),'RIFF')
  assert.equal(await page.innerText('.reply p:first-child'),answer.answer)
  assert.ok(answer.answer.includes('挂失'))
  console.log('PASS automatic voice matches generated answer; WAV bytes', (await wav.body()).length)
  await page.click('#audio')
  await send('需要什么材料')
  assert.match(await page.innerText('.material'),/身份证或学生证/)
  await send('怎么走')
  assert.match(await page.innerText('#route'),/B01/)
  await send('校园卡补办多少钱')
  assert.match(await page.innerText('.reply'),/可靠资料/)
  assert.equal(await page.locator('#path polyline').count(),0)
  console.log('PASS material follow-up, route follow-up and unknown fee')
  await page.route('**/ask',r=>r.fulfill({json:{mode:'fallback',answer:null}}))
  await send('学生证丢了如何补办')
  await page.waitForSelector('.thinking',{state:'detached'})
  assert.match(await page.innerText('.reply'),/辅导员/)
  assert.match(await page.innerText('#route'),/B04/)
  console.log('PASS simulated model fallback')
  await page.route('**/search',async r=>{await new Promise(resolve=>setTimeout(resolve,350));await r.continue()})
  await page.fill('#query','怎么打印成绩单')
  await page.press('#query','Enter')
  await page.click('#reset')
  await page.waitForTimeout(900)
  assert.equal(await page.locator('.question').count(),0)
  assert.deepEqual(errors,[])
  console.log('PASS reset while searching; zero JS exceptions')
 }finally{await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
