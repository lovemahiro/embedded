// Deterministic browser checks against an isolated ticket service. No submissions.
const {chromium}=require('playwright-core')
const assert=require('node:assert/strict')
async function run(){
 const b=await chromium.launch({channel:process.env.CHANNEL||'msedge'})
 try{
  const p=await b.newPage({hasTouch:true,viewport:{width:1024,height:768}})
  p.setDefaultTimeout(6000)
  const errors=[],writes=[]
  p.on('pageerror',e=>errors.push(e.message))
  p.on('request',r=>{if(/\/(create|ask|search)$/.test(r.url()))writes.push(r.url())})
  await p.route('**/tickets/options',async route=>{
   const response=await route.fetch()
   const opts=await response.json()
   opts.today='2026-12-15'
   opts.slots=['2026-12-16 10:00','2026-12-16 14:00','2026-12-16 15:00']
   opts.busy=['B01|2026-12-16 14:00']
   await route.fulfill({json:opts})
  })
  await p.goto(process.argv[2])
  const send=async s=>{await p.fill('#query',s);await p.tap('#send')}
  const field=k=>p.locator('[name="'+k+'"]')
  const next=()=>p.innerText('#next')
  await send('帮我预约校园卡窗口')
  await p.waitForSelector('#create')
  await send('明天')
  assert.match(await next(),/几点/)
  await send('上午十点半')
  assert.equal(await field('预约时间').inputValue(),'')
  await send('上午十点')
  assert.equal(await field('预约时间').inputValue(),'2026-12-16 10:00')
  await send('改到下午两点')
  assert.match(await next(),/不能预约/)
  assert.equal(await field('预约时间').inputValue(),'')
  await send('三点')
  assert.equal(await field('预约时间').inputValue(),'2026-12-16 15:00')
  await send('补办校园卡')
  assert(await p.isEnabled('#create'))
  await send('办理事项改成余额转移')
  assert.equal(await field('办理事项').inputValue(),'余额转移')
  await send('改为周三上午十点')
  assert.equal(await field('预约时间').inputValue(),'2026-12-16 10:00')
  await send('确认提交')
  await p.tap('[data-action=finish]')
  await send('我想报修')
  await p.waitForSelector('#create')
  await send('502式')
  assert.match(await next(),/几号楼/)
  await send('三号楼')
  assert.equal(await field('宿舍位置').inputValue(),'3号楼502室')
  await send('衣橱的合页脱落了')
  assert.equal(await field('故障类型').inputValue(),'家具')
  await send('不是三号楼，是四号楼')
  assert.equal(await field('宿舍位置').inputValue(),'4号楼502室')
  await p.tap('[data-action=finish]')
  let release
  await p.route('**/tickets/interpret',async route=>{
   await new Promise(resolve=>{release=resolve})
   await route.fulfill({json:{mode:'llm',fields:{物品:'帆布袋',地点:'音乐厅'}}}).catch(()=>{})
  })
  for(const reset of [false,true]){
   const pending=p.waitForRequest('**/tickets/interpret')
   await send('我在音乐厅捡到一个帆布袋')
   await pending
   await p.waitForSelector('[aria-busy=true]')
   assert(await p.isDisabled('#create'))
   if(reset)await p.tap('#reset')
   else await field('物品').fill('手提包')
   release()
   await p.waitForTimeout(200)
   if(reset)assert.equal(await p.locator('#turns').count(),0)
   else{
    assert.equal(await field('物品').inputValue(),'手提包')
    await p.tap('#reset')
   }
  }
  await p.unroute('**/tickets/interpret')
  await p.route('**/tickets/interpret',r=>r.abort())
  await send('我想报修')
  await p.waitForSelector('#create')
  await send('三号楼五零二室')
  await send('空调')
  await send('启动两分钟就停机')
  await p.waitForSelector('#create:enabled')
  assert.equal(await field('故障描述').inputValue(),'启动两分钟就停机')
  assert.deepEqual(errors,[])
  assert.deepEqual(writes,[])
  console.log('PASS split values, corrections, time validation, manual edits, reset, offline fallback, no implicit writes')
 }finally{await b.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
