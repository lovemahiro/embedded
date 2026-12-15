// Only use an isolated database. Optional synthetic WAVs and ASR relay for board tests.
const {chromium}=require('playwright-core')
const assert=require('node:assert/strict')
const url=process.argv[2],token=process.env.ADMIN_TOKEN
assert(url&&token)
const scenarios=[
 ['repair','3号楼502室空调不制冷，帮我报修','宿舍位置','3号楼502室','维修中','已修复'],
 ['lost','我在图书馆捡到一把蓝色雨伞','物品','雨伞','核验中','已归还'],
 ['book','我要预约明天上午十点去校园卡窗口补办','办理窗口','B01 校园卡','已预约','已办结']
]
async function run([key,text,field,value,accept,end]){
 const args=process.env.WAV_PREFIX?['--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream',
  '--use-file-for-fake-audio-capture='+process.env.WAV_PREFIX+key+'.wav%noloop']:[]
 const b=await chromium.launch({channel:process.env.CHANNEL||'msedge',args})
 try{
  const p=await b.newPage({viewport:{width:1024,height:768},isMobile:true,hasTouch:true})
  const admin=await b.newPage()
  const errors=[]
  for(const page of [p,admin]){
   page.setDefaultTimeout(7000)
   page.on('pageerror',e=>errors.push(e.message))
   page.on('dialog',d=>d.accept())
  }
  if(process.env.ASR_RELAY)await p.route('**/listen**',async route=>{
   const req=route.request()
   const response=await p.request.post(process.env.ASR_RELAY+new URL(req.url()).pathname,{
    headers:{'Content-Type':'audio/pcm','Origin':'http://127.0.0.1:8088','X-Utterance':req.headers()['x-utterance']||''},data:req.postDataBuffer()})
   await route.fulfill({response})
  })
  await p.goto(url)
  await p.waitForSelector('.services')
  if(args.length){
   await p.tap('#mic')
   await p.waitForSelector('#heard',{timeout:30000})
  }else{
   await p.fill('#query',text)
   await p.tap('#send')
  }
  console.log(await p.innerText('#heard'))
  assert.equal(await p.inputValue('[name="'+field+'"]'),value)
  if(key==='book'){
   const when=p.locator('[name="预约时间"]')
   if(!await when.inputValue())await when.selectOption({index:1}) // weekend or occupied
  }
  const submit=async()=>{
   await p.tap('#create')
   await p.waitForSelector('.receipt')
   const code=await p.innerText('.receipt strong')
   const id=(await p.innerText('.casehead h2')).split('#')[1]
   await p.tap('[data-action=finish]')
   return {id,code}
  }
  const original=await submit()
  await admin.goto(url+'/admin.html')
  await admin.fill('#auth-input',token)
  await admin.click('#auth-save')
  const update=async(id,state)=>{
   const row=admin.locator('[data-case="'+id+'"]')
   await row.locator('summary').click()
   await row.locator('input').fill('课程测试 '+state)
   const done=admin.waitForResponse(r=>r.url().endsWith('/tickets/list'))
   await row.locator('[data-state="'+state+'"]').click()
   await done
   await row.locator('summary span').getByText(state,{exact:true}).waitFor()
  }
  await update(original.id,accept)
  let target=original
  if(key==='lost'){
   await p.tap('[data-service=失物招领]')
   await p.tap('summary')
   await p.locator('#found button').filter({hasText:'#'+original.id+' ·'}).tap()
   await p.fill('[name=特征说明]','伞柄有白色贴纸')
   target=await submit()
   await admin.click('#reloadCases')
   await update(target.id,accept)
  }
  await update(target.id,end)
  for(const {code} of new Set([original,target])){
   await p.tap('[data-service=进度查询]')
   await p.fill('#receipt',code)
   await p.tap('#lookup')
   assert.equal(await p.innerText('.receipt b'),end)
   await p.tap('[data-action=finish]')
  }
  assert.deepEqual(errors,[])
  console.log('PASS',key,accept,end)
 }finally{await b.close()}
}
;(async()=>{for(const scenario of scenarios)await run(scenario)})().catch(e=>{console.error(e);process.exitCode=1})
