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
const turns={
 repair:[['我想报修','哪栋'],['三号楼','房间号'],['五零二室','水电'],['空调不制冷','核对'],['改成五零三室','核对']],
 lost:[['我捡到一把雨伞','在哪里'],['在图书馆门口','特征'],['蓝色的，伞柄有贴纸','核对']],
 book:[['我想预约校园卡窗口','哪一天'],['明天上午','几点'],['十点','窗口办理|不能预约'],['我想补办校园卡','核对|不能预约']]
}
const modelTurns={
 repair:[['帮我报修','哪栋'],['三号楼五零二室','水电'],['空调','具体'],['运转一会儿就自动停机','核对']],
 lost:[['我在音乐厅捡到一个帆布袋','特征'],['绿色的，上面有白色图案','核对']],
 book:[['我想预约校园卡窗口','哪一天'],['明天上午十一点','窗口办理|不能预约'],['想把之前的余额转到新卡上','核对|不能预约']]
}
async function converse(page,key){
 const model=process.env.MODEL_TURNS
 const sequence=model?modelTurns[key]:turns[key]
 const replies=[]
 page.on('response',r=>{if(r.url().endsWith('/tickets/interpret'))replies.push(r.json())})

 const voice=process.env.TURN_WAV
 if(voice)await page.evaluate(()=>{
  window.grants=0
  navigator.mediaDevices.getUserMedia=async()=>{
   window.grants++
   const audio=new AudioContext()
   await audio.resume()
   const output=audio.createMediaStreamDestination()
   window.track=output.stream.getAudioTracks()[0]
   window.say=async wav=>{
    const source=audio.createBufferSource()
    source.buffer=await audio.decodeAudioData(Uint8Array.from(atob(wav),c=>c.charCodeAt(0)).buffer)
    source.connect(output)
    source.start(audio.currentTime+.15)
   }
   return output.stream
  }
 })
 let starts=0
 for(const [i,[s,question]] of sequence.entries()){
  if(voice){
   const wav=require('fs').readFileSync(voice+'/'+key+i+'.wav').toString('base64')
   // A correction after review is a new session, all other turns are hands-free.
   const start=i===0||await page.isEnabled('#create')
   const spoken=page.waitForResponse(r=>r.url().includes('/voice/form-'),{timeout:35000})
   const transcript=page.waitForResponse(r=>r.url().endsWith('/listen'),{timeout:25000})
   if(start){starts++;await page.tap('#mic')}
   await page.waitForSelector('#listening.capturing',{timeout:18000})
   assert.equal(await page.evaluate(()=>window.grants),starts)
   await page.evaluate(w=>window.say(w),wav)
   console.log('ASR',await (await transcript).json())
   const audio=await spoken
   assert.equal(await page.evaluate(()=>track.readyState==='live'&&track.enabled),false)
   assert.equal((await audio.body()).toString('ascii',0,4),'RIFF')
  }else{
   await page.fill('#query',s)
   await page.tap('#send')
  }
  await page.waitForSelector('.speechTip:not([aria-busy])',{timeout:22000})
  const prompt=await page.innerText('#next')
  console.log(key,i,prompt)
  assert.match(prompt,new RegExp(question))
  assert.equal(await page.locator('.receipt').count(),0)
 }
 if(voice&&await page.isEnabled('#create')){
  assert.equal(await page.evaluate(()=>track.readyState),'ended')
  assert(await page.isHidden('#handsFree'))
  console.log('PASS automatic follow-up',key,'microphone grants',starts)
 }
 if(model){
  const results=await Promise.all(replies)
  const expected={repair:'故障描述',lost:'物品',book:'办理事项'}[key]
  assert(results.some(r=>r.mode==='llm'&&r.fields[expected]),JSON.stringify(results))
  assert(await page.inputValue('[name="'+expected+'"]'))
  console.log('PASS model',results)

 }
}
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
  if(process.env.TURNS||process.env.TURN_WAV||process.env.MODEL_TURNS){
   await converse(p,key)
   if(key==='repair'&&!process.env.MODEL_TURNS)value='3号楼503室'
   if(key==='lost'&&process.env.MODEL_TURNS)value='帆布袋'
  }else if(args.length){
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
   await p.tap('#lostList summary')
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
;(async()=>{for(const scenario of scenarios)if(!process.env.SCENARIO||scenario[0]===process.env.SCENARIO)await run(scenario)})().catch(e=>{console.error(e);process.exitCode=1})
